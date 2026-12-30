"""由代码从查询结果生成结论要点，并独立校验要点与数据是否一致。

模型只挑选要点和顺序，不撰写文字，因此不会出现配错对象或写反趋势的说法。
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from app.modules.report.answer import CheckError, format_value, period_text, scope_text
from app.modules.semantic.catalog import TIME, Catalog
from app.modules.semantic.service import QueryResult

Kind = Literal["value", "max", "min", "rise", "drop", "up", "down", "flat", "mixed"]

MAX_FACTS = 24
MAX_PICKS = 6
DEFAULT_PICKS = 4
# 行数不多时逐行列出。
LIST_ROWS = 5
# 趋势要求前后两半均值之差既达到均值的一定比例，也达到全距的一定比例。
MIN_SHIFT = Decimal("0.05")
MIN_SHARE = Decimal("0.3")

WORDS: dict[str, str] = {
    "max": "最高",
    "min": "最低",
    "rise": "环比增幅最大",
    "drop": "环比降幅最大",
    "up": "整体上升",
    "down": "整体下降",
    "flat": "首尾持平",
    "mixed": "无明显趋势",
}
TRENDS = ("up", "down", "flat", "mixed")


@dataclass(frozen=True)
class Fact:
    """一条要点。row 是所描述的行，subject 是该行的对象名称。"""

    id: str
    kind: Kind
    metric: str
    row: int
    subject: str
    text: str
    # 趋势要点的起点行。
    start: int | None = None


def _num(value: Any) -> Decimal | None:
    return None if value is None else Decimal(value)


def _subject(catalog: Catalog, result: QueryResult, row: int) -> str:
    data = result.rows[row]
    return " ".join(format_value(catalog, result, d, data[d]) for d in result.plan.spec.dimensions)


def _show(catalog: Catalog, result: QueryResult, row: int, column: str) -> str:
    return format_value(catalog, result, column, result.rows[row][column])


def _change_text(catalog: Catalog, result: QueryResult, row: int, metric: str) -> str:
    if not result.plan.previous:
        return ""
    previous = _show(catalog, result, row, f"{metric}__previous")
    if result.rows[row][f"{metric}__change"] is None:
        return f"（上期 {previous}，无法计算环比）"
    change = _show(catalog, result, row, f"{metric}__change")
    return f"，环比{change}（上期 {previous}）"


def _ranked(result: QueryResult, column: str, rows: Sequence[int]) -> list[tuple[int, Decimal]]:
    found = [(i, _num(result.rows[i][column])) for i in rows]
    return [(i, v) for i, v in found if v is not None]


def _bucket_end(start: date, grain: str) -> date:
    match grain:
        case "week":
            return start + timedelta(days=6)
        case "month":
            return (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return start


def _comparable(
    catalog: Catalog, result: QueryResult, metric: str, data_start: date | None
) -> list[int]:
    """可以互相比较的行。排除早于数据起点的周期，累加类指标还排除不完整的周期。"""

    spec, period = result.plan.spec, result.plan.period
    rows = list(range(len(result.rows)))
    if TIME not in spec.dimensions:
        return rows
    additive = not catalog.metrics[metric].parts
    kept = []
    for i in rows:
        begin = result.rows[i][TIME]
        end = _bucket_end(begin, spec.time_grain)
        if data_start is not None and begin < data_start:
            continue
        if additive and (begin < period.start or end > period.end):
            continue
        kept.append(i)
    return kept


def _comparable_changes(
    result: QueryResult, rows: Sequence[int], data_start: date | None
) -> list[int]:
    """可以比较环比的行。对比周期早于数据起点的行不参与。"""

    plan = result.plan
    if data_start is None or TIME not in plan.spec.dimensions:
        return list(rows)
    shift = timedelta(days=plan.period.days)
    return [i for i in rows if max(result.rows[i][TIME], plan.period.start) - shift >= data_start]


def _sorting(result: QueryResult) -> tuple[str, str]:
    """结果实际使用的首个排序字段和方向，与编译器一致。"""

    spec = result.plan.spec
    if spec.order_by:
        return spec.order_by[0].field, spec.order_by[0].direction
    return (TIME, "asc") if TIME in spec.dimensions else (spec.metrics[0], "desc")


def _has_timeline(result: QueryResult) -> bool:
    # 按数值截断的时间序列不连续，不能谈趋势。
    return result.plan.spec.dimensions == [TIME] and (
        not result.truncated or _sorting(result)[0] == TIME
    )


def _timeline(result: QueryResult, metric: str, rows: Sequence[int]) -> list[tuple[int, Decimal]]:
    return sorted(_ranked(result, metric, rows), key=lambda item: result.rows[item[0]][TIME])


def _clear_shift(line: Sequence[tuple[int, Decimal]]) -> Decimal:
    """前后两半均值之差。幅度太小或被波动淹没时返回 0。"""

    values = [v for _, v in line]
    half = len(values) // 2
    shift = (sum(values[-half:], Decimal(0)) - sum(values[:half], Decimal(0))) / half
    mean = abs(sum(values, Decimal(0))) / len(values)
    if abs(shift) < mean * MIN_SHIFT or abs(shift) < (max(values) - min(values)) * MIN_SHARE:
        return Decimal(0)
    return shift


def _direction(
    catalog: Catalog, result: QueryResult, line: Sequence[tuple[int, Decimal]], metric: str
) -> Kind:
    """首尾方向与前后两半的均值方向一致且幅度明显时才给出趋势。"""

    (a, first), (b, last) = line[0], line[-1]
    if _show(catalog, result, a, metric) == _show(catalog, result, b, metric):
        return "flat"
    shift = _clear_shift(line)
    if last > first and shift > 0:
        return "up"
    if last < first and shift < 0:
        return "down"
    return "mixed"


def _column(kind: str, metric: str) -> str:
    return f"{metric}__change" if kind in ("rise", "drop") else metric


def _extreme(kind: str, ranked: Sequence[tuple[int, Decimal]]) -> tuple[int, Decimal, int]:
    """返回极值所在行、极值和并列个数。"""

    chooser = max if kind in ("max", "rise") else min
    row, value = chooser(ranked, key=lambda item: item[1])
    return row, value, sum(1 for _, v in ranked if v == value)


def _top(result: QueryResult, metric: str) -> Kind | None:
    """按该指标截取前几名时，排在首位的一端。"""

    field, direction = _sorting(result)
    if not result.truncated or field != metric:
        return None
    return "max" if direction == "desc" else "min"


def _where(result: QueryResult, kind: str, metric: str, rows: Sequence[int]) -> str:
    partial = len(rows) < len(result.rows)
    parts = []
    if result.truncated and (partial or kind != _top(result, metric)):
        parts.append("在返回的结果中")
    if partial:
        parts.append("仅看完整周期")
    return "，".join(parts) + "，" if parts else ""


def _sentence(
    catalog: Catalog,
    result: QueryResult,
    kind: Kind,
    metric: str,
    row: int,
    rows: Sequence[int],
    start: int | None = None,
) -> str:
    name = catalog.metrics[metric].name
    subject = _subject(catalog, result, row)
    value = _show(catalog, result, row, metric)
    change = _change_text(catalog, result, row, metric)
    if kind == "value":
        owner = f"{subject} 的{name}" if subject else name
        note = "" if row in rows else "（该周期数据不完整）"
        if result.rows[row][metric] is None:
            return f"{owner}无法计算{change}{note}"
        return f"{owner}为 {value}{change}{note}"
    where = _where(result, kind, metric, rows)
    if kind in TRENDS:
        assert start is not None
        begin = f"{_subject(catalog, result, start)} 的 {_show(catalog, result, start, metric)}"
        if kind == "mixed":
            return f"{where}{name}{WORDS[kind]}（期初 {begin}，期末 {subject} 的 {value}）"
        return f"{where}{name}{WORDS[kind]}，从 {begin} 到 {subject} 的 {value}"
    _, _, ties = _extreme(kind, _ranked(result, _column(kind, metric), rows))
    if ties > 1:
        return (
            f"{where}{name}并列{WORDS[kind]}的有 {subject} 等 {ties} 项，"
            f"其中 {subject} 为 {value}{change}"
        )
    return f"{where}{name}{WORDS[kind]}的是 {subject}，为 {value}{change}"


def _hidden_tie(result: QueryResult, ranked: Sequence[tuple[int, Decimal]], top: str) -> bool:
    """被截掉的行里还有与极值相同的值，无法说清谁是极值。"""

    return result.tied_at_cut and _extreme(top, ranked)[2] == len(result.rows)


def _claims(
    catalog: Catalog,
    result: QueryResult,
    metric: str,
    rows: Sequence[int],
    data_start: date | None,
) -> list[tuple[Kind, int, int | None]]:
    """一个指标上成立的比较和趋势说法。"""

    claims: list[tuple[Kind, int, int | None]] = []
    ranked = _ranked(result, metric, rows)
    if _has_timeline(result) and len(ranked) >= 2:
        line = _timeline(result, metric, rows)
        claims.append((_direction(catalog, result, line, metric), line[-1][0], line[0][0]))

    top = _top(result, metric)
    if top:
        if ranked:
            row, _, ties = _extreme(top, ranked)
            if not _hidden_tie(result, ranked, top) and (ties == 1 or ties < len(result.rows)):
                claims.append((top, row, None))
    elif len(ranked) >= 2:
        high, low = _extreme("max", ranked)[0], _extreme("min", ranked)[0]
        if _show(catalog, result, high, metric) != _show(catalog, result, low, metric):
            extremes: list[tuple[Kind, int, int | None]] = [("max", high, None), ("min", low, None)]
            claims += reversed(extremes) if _sorting(result)[1] == "asc" else extremes

    if result.plan.previous:
        column = f"{metric}__change"
        changes = _ranked(result, column, _comparable_changes(result, rows, data_start))
        if len(changes) >= 2:
            moves: list[tuple[Kind, str]] = [("rise", "上升"), ("drop", "下降")]
            for kind, word in moves:
                row = _extreme(kind, changes)[0]
                if _show(catalog, result, row, column).startswith(word):
                    claims.append((kind, row, None))
    return claims


def _interleave(groups: Sequence[Sequence[Any]]) -> list[Any]:
    longest = max((len(g) for g in groups), default=0)
    return [g[i] for i in range(longest) for g in groups if i < len(g)]


def build_facts(
    catalog: Catalog, result: QueryResult, data_start: date | None = None
) -> list[Fact]:
    """按默认的重要程度排列要点，多个指标轮流出现。"""

    spec = result.plan.spec
    rows = {m: _comparable(catalog, result, m, data_start) for m in spec.metrics}
    groups: list[list[tuple[Kind, str, int, int | None]]] = []
    for metric in spec.metrics:
        claims = (
            _claims(catalog, result, metric, rows[metric], data_start) if spec.dimensions else []
        )
        groups.append([(kind, metric, row, start) for kind, row, start in claims])
    picked = _interleave(groups)

    covered = {(m, r) for _, m, r, _ in picked}
    claimed = {m for _, m, _, _ in picked}
    # 行数较多且已有比较说法时，不再罗列开头几行。
    filler = [m for m in spec.metrics if len(result.rows) <= LIST_ROWS or m not in claimed]
    listed = range(min(len(result.rows), LIST_ROWS))
    picked += [("value", m, r, None) for r in listed for m in filler if (m, r) not in covered]
    return [
        Fact(
            f"f{i}",
            kind,
            metric,
            row,
            _subject(catalog, result, row),
            _sentence(catalog, result, kind, metric, row, rows[metric], start),
            start,
        )
        for i, (kind, metric, row, start) in enumerate(picked[:MAX_FACTS], 1)
    ]


def default_picks(facts: Sequence[Fact], result: QueryResult) -> list[Fact]:
    spec = result.plan.spec
    if not spec.dimensions:
        return list(facts)
    return list(facts[: max(DEFAULT_PICKS, len(spec.metrics))])


def needs_choice(facts: Sequence[Fact], result: QueryResult) -> bool:
    """要点都能放下时不必请模型挑选。"""

    return len(default_picks(facts, result)) < len(facts)


def pick(facts: Sequence[Fact], ids: Any) -> list[Fact] | None:
    """按模型给的编号挑选。编号无效时返回 None。"""

    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        return None
    index = {f.id: f for f in facts}
    if any(i not in index for i in ids):
        return None
    return [index[i] for i in list(dict.fromkeys(ids))[:MAX_PICKS]]


def _expect(ok: bool, message: str) -> None:
    if not ok:
        raise CheckError(message)


def check_fact(
    catalog: Catalog, result: QueryResult, fact: Fact, data_start: date | None = None
) -> None:
    """独立核对要点：对象、指标、数值的对应关系，以及极值和趋势说法。"""

    spec = result.plan.spec
    mismatch = "结论中的数值与对象或指标不对应"
    wrong = "结论中的比较或趋势说法与数据不符"
    _expect(fact.metric in spec.metrics and 0 <= fact.row < len(result.rows), mismatch)
    data = result.rows[fact.row]
    name = re.escape(catalog.metrics[fact.metric].name)
    subject = " ".join(format_value(catalog, result, d, data[d]) for d in spec.dimensions)
    _expect(fact.subject == subject, mismatch)
    who = re.escape(subject)
    value = re.escape(format_value(catalog, result, fact.metric, data[fact.metric]))
    current = _num(data[fact.metric])

    change = ""
    if result.plan.previous:
        previous = re.escape(_show(catalog, result, fact.row, f"{fact.metric}__previous"))
        if data[f"{fact.metric}__change"] is None:
            change = f"（上期 {previous}，无法计算环比）"
        else:
            moved = re.escape(_show(catalog, result, fact.row, f"{fact.metric}__change"))
            change = f"，环比{moved}（上期 {previous}）"

    def matches(pattern: str) -> bool:
        return re.fullmatch(pattern, fact.text) is not None

    rows = _comparable(catalog, result, fact.metric, data_start)
    if fact.kind == "value":
        owner = f"{who} 的{name}" if subject else name
        body = "无法计算" if current is None else f"为 {value}"
        note = "" if fact.row in rows else "（该周期数据不完整）"
        _expect(matches(owner + body + change + note), mismatch)
        return

    _expect(bool(spec.dimensions) and current is not None, wrong)
    assert current is not None
    _expect(fact.row in rows, wrong)
    where = re.escape(_where(result, fact.kind, fact.metric, rows))
    word = WORDS[fact.kind]
    _expect(word in fact.text, wrong)

    if fact.kind in TRENDS:
        _expect(_has_timeline(result) and fact.start is not None, wrong)
        line = _timeline(result, fact.metric, rows)
        _expect(len(line) >= 2 and (line[0][0], line[-1][0]) == (fact.start, fact.row), wrong)
        (a, first), (_, last) = line[0], line[-1]
        opening = _show(catalog, result, a, fact.metric)
        same = opening == _show(catalog, result, fact.row, fact.metric)
        shift = _clear_shift(line)
        holds = {
            "flat": same,
            "up": not same and last > first and shift > 0,
            "down": not same and last < first and shift < 0,
        }
        holds["mixed"] = not any(holds.values())
        _expect(holds[fact.kind], wrong)
        begin = f"{re.escape(_subject(catalog, result, a))} 的 {re.escape(opening)}"
        span = f"，从 {begin} 到 {who} 的 {value}"
        if fact.kind == "mixed":
            span = f"（期初 {begin}，期末 {who} 的 {value}）"
        _expect(matches(where + name + word + span), mismatch)
        return

    top = _top(result, fact.metric)
    pool = rows
    if fact.kind in ("rise", "drop"):
        _expect(result.plan.previous is not None, wrong)
        pool = _comparable_changes(result, rows, data_start)
        _expect(fact.row in pool, wrong)
    elif top:
        _expect(fact.kind == top, wrong)
    column = _column(fact.kind, fact.metric)
    values = [v for _, v in _ranked(result, column, pool)]
    mine = _num(data[column])
    _expect(mine is not None, wrong)
    assert mine is not None
    target = max(values) if fact.kind in ("max", "rise") else min(values)
    _expect(mine == target, wrong)
    if fact.kind == "rise":
        _expect(mine > 0, wrong)
    elif fact.kind == "drop":
        _expect(mine < 0, wrong)
    _expect(fact.kind == top or len(values) >= 2, wrong)

    ties = values.count(mine)
    if fact.kind == top and result.tied_at_cut:
        _expect(ties < len(result.rows), wrong)
    if ties > 1:
        claim = f"并列{word}的有 {who} 等 {ties} 项，其中 {who} 为 {value}"
    else:
        claim = f"{word}的是 {who}，为 {value}"
    _expect(matches(where + name + claim + change), mismatch)


def compose(
    catalog: Catalog,
    result: QueryResult,
    facts: Sequence[Fact],
    caution: bool = False,
    data_start: date | None = None,
) -> str:
    """校验后拼成结论。"""

    _expect(bool(facts), "结论为空")
    for fact in facts:
        check_fact(catalog, result, fact, data_start)
    head = f"{period_text(result.plan.period)}，{scope_text(catalog, result)}："
    body = "；".join(f.text for f in facts) + "。"
    if caution:
        body += "部分日期早于数据起点，请谨慎看待。"
    return head + body
