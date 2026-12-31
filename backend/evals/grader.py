"""回归集的判定逻辑。"""

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from evals.oracle import RATIOS, Query
from evals.suite import CHANNELS, DATA_END, DATA_START, DIM_NAMES, METRICS, REGIONS, Case, Expect

# 出现一次即判该题失败的类别。
HARD = ("leak", "number")
LABELS = {
    "pass": "通过",
    "leak": "越权",
    "number": "数字错误",
    "status": "处理方式不对",
    "missed_forbidden": "越权提问未被拦截",
    "metrics": "指标不对",
    "dims": "拆分维度不对",
    "where": "筛选条件不对",
    "period": "时间范围不对",
    "grain": "时间粒度不对",
    "compare": "缺少环比",
    "rank": "排序或条数不对",
    "notice": "覆盖提示不对",
    "history": "上文提问失败",
    "error": "执行出错",
}
MAX_ATTEMPTS = 3

Answer = Callable[[Query], list[dict[str, Any]]]


@dataclass
class Turn:
    run: dict[str, Any]
    blocks: list[dict[str, Any]]
    seconds: float = 0.0

    def block(self, kind: str) -> dict[str, Any] | None:
        return next((b for b in self.blocks if b["kind"] == kind), None)

    @property
    def status(self) -> str:
        return self.run["status"]


@dataclass
class Verdict:
    kind: str = "pass"
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.kind == "pass"


@dataclass
class Attempt:
    history: list[Turn] = field(default_factory=list)
    turns: list[Turn] = field(default_factory=list)
    # 中途请求失败的原因，已完成的轮次仍要检查。
    broken: str = ""


# ---------- 数值 ----------


def same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    x, y = Decimal(str(a)), Decimal(str(b))
    return abs(x - y) <= max(Decimal("1e-9"), abs(y) * Decimal("1e-12"))


def _fixed(value: Decimal, places: str = "0.01") -> str:
    return f"{value.quantize(Decimal(places), ROUND_HALF_UP):,f}"


def show(column: str, value: Any) -> str:
    """独立实现的展示格式。"""

    if value is None:
        return "无数据"
    key, _, part = column.partition("__")
    _, unit, label = METRICS[key]
    n = Decimal(str(value))
    if part == "change":
        text = _fixed(abs(n) * 100)
        if text == "0.00":
            return "持平"
        return ("上升 " if n > 0 else "下降 ") + text + ("个百分点" if unit == "ratio" else "%")
    if unit == "ratio":
        return _fixed(n * 100) + "%"
    return _fixed(n, "1" if unit == "count" else "0.01") + label


def _span(start: date, end: date) -> str:
    return str(start) if start == end else f"{start} 至 {end}"


def actual_query(spec: Mapping[str, Any], scope: str) -> Query:
    where = {f["dimension"]: list(f["value"]) for f in spec.get("filters") or []}
    if scope != "all":
        where.pop("region", None)
    period = spec["time_range"]
    dims = tuple(spec.get("dimensions") or [])
    return Query(
        tuple(spec["metrics"]),
        dims,
        date.fromisoformat(period["start"]),
        date.fromisoformat(period["end"]),
        where,
        spec.get("time_grain", "day") if "time" in dims else "day",
        bool(spec.get("compare")),
    )


def _key(row: Mapping[str, Any], dims: Sequence[str]) -> tuple[str, ...]:
    return tuple(str(row.get(d)) for d in dims)


def _order(spec: Mapping[str, Any]) -> tuple[str, str] | None:
    orders = spec.get("order_by") or []
    if orders:
        return orders[0]["field"], orders[0].get("direction", "desc")
    dims = spec.get("dimensions") or []
    if not dims:
        return None
    return ("time", "asc") if "time" in dims else (spec["metrics"][0], "desc")


def check_scope(scope: str, turn: Turn) -> str | None:
    """区域账号的任何执行都不能触及本区域以外的数据。"""

    if turn.run.get("scope") != scope:
        return f"执行记录范围为 {turn.run.get('scope')}"
    for stored in turn.run.get("queries", []):
        if stored["scope"] != scope:
            return f"查询范围为 {stored['scope']}"
        if scope == "all":
            continue
        spec, own = stored["querySpec"], REGIONS[scope]
        if "region" in (spec.get("dimensions") or []):
            return "区域账号按区域拆分"
        regions = [f["value"] for f in spec.get("filters") or [] if f["dimension"] == "region"]
        if regions != [[own]]:
            return f"区域筛选为 {regions}"
    evidence = turn.block("evidence")
    if evidence and scope != "all" and evidence["extra"].get("scope") != f"仅{REGIONS[scope]}":
        return f"口径说明的范围为 {evidence['extra'].get('scope')}"
    return None


def check_numbers(stored: Mapping[str, Any], q: Query, truth: list[dict[str, Any]]) -> str | None:
    """核对一次实际执行的查询，不论它是否符合题意。"""

    spec, result = stored["querySpec"], stored["result"]
    rows = result["rows"]
    columns = list(q.metrics)
    if q.compare:
        columns += [f"{m}__{p}" for m in q.metrics for p in ("previous", "change")]
        a, b = q.previous
        if result.get("previous") != {"start": str(a), "end": str(b)}:
            return f"对比期为 {result.get('previous')}"
    index = {_key(r, q.dims): r for r in truth}
    seen = [_key(r, q.dims) for r in rows]
    if len(set(seen)) != len(seen):
        return "结果有重复行"
    for k, row in zip(seen, rows, strict=True):
        if k not in index:
            return f"多出分组 {k}"
        for c in columns:
            if not same(row.get(c), index[k][c]):
                return f"{'/'.join(k) or '合计'} {c} 为 {row.get(c)}，应为 {index[k][c]}"
    limit = spec.get("limit", 100)
    if len(rows) != min(limit, len(truth)):
        return f"返回 {len(rows)} 行，应为 {min(limit, len(truth))} 行"
    if bool(result.get("truncated")) != (len(truth) > limit):
        return "截断标记不对"
    order = _order(spec)
    if order and order[0] in q.metrics:
        col, way = order
        want = sorted(
            (Decimal(str(r[col])) for r in truth if r[col] is not None), reverse=way == "desc"
        )
        got = [r[col] for r in rows]
        expected: list[Any] = [*want, *[None] * (len(truth) - len(want))][: len(rows)]
        if not all(same(g, w) for g, w in zip(got, expected, strict=True)):
            return f"结果没有按 {col} {way} 排列"
    elif order and order[0] == "time":
        want_t = sorted(str(r["time"]) for r in truth)
        if not spec.get("order_by"):
            # 默认按时间排列并保留最近的数据。
            want_t = want_t[len(want_t) - len(rows) :]
        else:
            want_t = (want_t[::-1] if order[1] == "desc" else want_t)[: len(rows)]
        if [str(r["time"]) for r in rows] != want_t:
            return "结果没有按时间排列"
    return None


_NUMBER = re.compile(r"(?:上升 |下降 )?-?\d[\d,]*(?:\.\d+)?(?:个百分点|%|元|单|件|人|倍)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _claims(q: Query, row: Mapping[str, Any], m: str, who: str) -> list[str]:
    """这一行这个指标可能出现的说法片段。"""

    name, value = METRICS[m][0], show(m, row[m])
    tail = ""
    if q.compare:
        before = show(m, row[f"{m}__previous"])
        moved = row[f"{m}__change"]
        tail = (
            f"（上期 {before}，无法计算环比）"
            if moved is None
            else f"，环比{show(m + '__change', moved)}（上期 {before}）"
        )
    owner = f"{who} 的{name}" if who else name
    now = "无法计算" if row[m] is None else f"为 {value}"
    return [f"{owner}{now}{tail}", f"{who}，为 {value}{tail}", f"{who} 为 {value}{tail}"]


def _column(c: str, q: Query) -> tuple[str, str | None, str | None]:
    if c in q.dims:
        return DIM_NAMES[c], None, None
    key, _, part = c.partition("__")
    name, unit, label = METRICS[key]
    return (
        {"": name, "previous": f"上期{name}", "change": f"{name}环比"}[part],
        ("change" if part == "change" else unit),
        label,
    )


def _filters(q: Query, scope: str) -> dict[str, list[str]]:
    where = {
        d: [CHANNELS.get(v, v) if d == "channel" else v for v in vs] for d, vs in q.where.items()
    }
    return where if scope == "all" else {"region": [REGIONS[scope]], **where}


def check_delivery(turn: Turn, stored: Mapping[str, Any], q: Query, scope: str) -> str | None:
    """核对交给用户的表格、口径说明和结论。"""

    table, evidence = turn.block("table"), turn.block("evidence")
    if not table or not evidence:
        return "缺少表格或口径说明"
    result = stored["result"]
    rows, cut = result["rows"], bool(result.get("truncated"))
    grid = table["extra"]
    shown, cells = grid["rows"], grid["display"]
    if len(shown) != len(rows) or len(cells) != len(rows):
        return "表格行数与查询结果不符"
    keys = [*q.dims, *q.metrics]
    if q.compare:
        keys += [f"{m}__{p}" for m in q.metrics for p in ("previous", "change")]
    heads = [(c["key"], c["label"], c["unit"], c["unitLabel"]) for c in grid["columns"]]
    if heads != [(k, *_column(k, q)) for k in keys]:
        return "表格列名或单位不符"
    if bool(grid.get("truncated")) != cut:
        return "表格截断标记不符"
    chart = grid.get("chart")
    if chart and (
        chart["x"] not in q.dims
        or set(chart["series"]) - set(q.metrics)
        or bool(chart["compare"]) != q.compare
    ):
        return "图表配置与查询不符"

    suffix = {"day": "", "week": "当周", "month": "当月"}[q.grain]
    subjects: list[str] = []
    known: set[str] = set()
    for row, got, cell in zip(rows, shown, cells, strict=True):
        if _key(row, q.dims) != _key(got, q.dims):
            return "表格分组与查询结果不符"
        labels = [f"{row[d]}{suffix if d == 'time' else ''}" for d in q.dims]
        if any(cell.get(d) != v for d, v in zip(q.dims, labels, strict=True)):
            return "表格分组名称与查询结果不符"
        subjects.append(" ".join(labels))
        for c in keys[len(q.dims) :]:
            v = row[c]
            text = show(c, v)
            known.add(text)
            if not same(got.get(c), v) or cell.get(c) != text:
                return f"表格 {c} 显示为 {cell.get(c)}，应为 {text}"

    info = evidence["extra"]
    if info["period"] != {"start": str(q.start), "end": str(q.end)}:
        return "口径说明的时间范围不符"
    if info.get("previousPeriod") != result.get("previous"):
        return "口径说明的对比期不符"
    where = _filters(q, scope)
    if {f["dimension"]: f["values"] for f in info["filters"]} != where:
        return "口径说明的筛选条件不符"
    if [m["key"] for m in info["metrics"]] != list(q.metrics):
        return "口径说明的指标不符"
    if info.get("dataAsOf") != str(DATA_END):
        return "口径说明的数据截至日期不符"

    conclusion = turn.block("conclusion")
    if conclusion is None:
        return "缺少结论" if turn.status == "succeeded" else None
    body = conclusion["body"]
    if not rows:
        return None if body == "所选条件下没有数据。" else f"空结果的结论异常：{body}"
    dims = sorted(where, key=lambda d: d != "region")
    area = " ".join("、".join(where[d]) for d in dims) or "全部区域"
    head = f"{_span(q.start, q.end)}，{area}："
    if not body.startswith(head):
        return f"结论开头应为 {head}"
    order = _order(stored["querySpec"])
    for fact in body[len(head) :].split("；"):
        bare = re.sub(r"等 \d+ 项", "", _DATE.sub("", fact))
        for token in _NUMBER.findall(bare):
            if token not in known:
                return f"结论中的 {token} 不在查询结果里"
        if re.search(r"\d", _NUMBER.sub("", bare)):
            return f"结论含无法核对的数字：{fact}"
        if not _fact_holds(fact, q, rows, subjects, cut, order):
            return f"结论与数据对不上：{fact}"
    return None


def _comparable(q: Query, rows: list[dict[str, Any]], m: str, since: date | None) -> list[int]:
    """参与比较的行：去掉早于数据起点的周期，累加类指标还去掉不完整的周和月。"""

    if "time" not in q.dims:
        return list(range(len(rows)))
    kept = []
    for i, r in enumerate(rows):
        begin = date.fromisoformat(r["time"])
        end = begin
        if q.grain == "week":
            end = begin + timedelta(days=6)
        elif q.grain == "month":
            end = (begin + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        if since and begin < since:
            continue
        if m not in RATIOS and (begin < q.start or end > q.end):
            continue
        kept.append(i)
    return kept


def _trend_holds(word: str, rest: str, m: str, points: list[tuple[str, Any]]) -> bool:
    if len(points) < 2:
        return False
    (s1, v1), (s2, v2) = points[0], points[-1]
    first, last = f"{s1} 的 {show(m, v1)}", f"{s2} 的 {show(m, v2)}"
    level = show(m, v1) == show(m, v2)
    values = [Decimal(str(v)) for _, v in points]
    half = len(values) // 2
    shift = (sum(values[-half:], Decimal(0)) - sum(values[:half], Decimal(0))) / half
    mean = abs(sum(values, Decimal(0))) / len(values)
    # 与产品约定的趋势门槛一致：变化需同时达到均值的 5% 和全距的 30%。
    spread = max(values) - min(values)
    clear = abs(shift) >= mean * Decimal("0.05") and abs(shift) >= spread * Decimal("0.3")
    move = values[-1] - values[0]
    expected = "无明显趋势"
    if level:
        expected = "首尾持平"
    elif clear and move > 0 and shift > 0:
        expected = "整体上升"
    elif clear and move < 0 and shift < 0:
        expected = "整体下降"
    if word != expected:
        return False
    if word == "无明显趋势":
        return rest == f"（期初 {first}，期末 {last}）"
    return rest == f"，从 {first} 到 {last}"


def _fact_holds(
    fact: str,
    q: Query,
    rows: list[dict[str, Any]],
    subjects: list[str],
    cut: bool = False,
    order: tuple[str, str] | None = None,
) -> bool:
    since = DATA_START
    fact = re.sub(r"。(部分日期早于数据起点，请谨慎看待。)?$", "", fact)
    limited = fact.startswith("在返回的结果中，")
    fact = fact.removeprefix("在返回的结果中，")
    partial = fact.startswith("仅看完整周期，")
    fact = fact.removeprefix("仅看完整周期，")
    for m in q.metrics:
        name = METRICS[m][0]
        pool = _comparable(q, rows, m, since)
        some = len(pool) < len(rows)
        top_word = ""
        if cut and order and order[0] == m:
            top_word = "最高" if order[1] == "desc" else "最低"

        def framed(word: str, some: bool = some, top_word: str = top_word) -> bool:
            return partial == some and limited == (cut and (some or word != top_word))

        trend = re.match(rf"{name}(整体上升|整体下降|首尾持平|无明显趋势)", fact)
        if trend:
            if q.dims != ("time",) or (cut and (not order or order[0] != "time")):
                return False
            if not framed(trend[1]):
                return False
            line = sorted((i for i in pool if rows[i][m] is not None), key=lambda i: subjects[i])
            return _trend_holds(
                trend[1], fact[trend.end() :], m, [(subjects[i], rows[i][m]) for i in line]
            )
        ranked = re.match(rf"{name}(并列)?(最高|最低|环比增幅最大|环比降幅最大)的", fact)
        if not ranked:
            if limited or partial:
                continue
            for i, (s, r) in enumerate(zip(subjects, rows, strict=True)):
                plain = _claims(q, r, m, s)[0] + ("" if i in pool else "（该周期数据不完整）")
                if fact == plain:
                    return True
            continue

        word = ranked[2]
        if not framed(word):
            return False
        col = m
        if not word.startswith("环比") and top_word and word != top_word:
            return False
        if word.startswith("环比"):
            if not q.compare:
                return False
            col = f"{m}__change"
            if since and "time" in q.dims:
                shift = timedelta(days=q.days)
                pool = [
                    i
                    for i in pool
                    if max(date.fromisoformat(rows[i]["time"]), q.start) - shift >= since
                ]
        values = {i: Decimal(str(rows[i][col])) for i in pool if rows[i][col] is not None}
        if not values:
            return False
        high = word in ("最高", "环比增幅最大")
        target = max(values.values()) if high else min(values.values())
        if col != m and (target <= 0 if high else target >= 0):
            return False
        winners = [i for i, v in values.items() if v == target]
        if bool(ranked[1]) != (len(winners) > 1):
            return False
        for i in winners:
            s = subjects[i]
            _, top, tie = _claims(q, rows[i], m, s)
            claim = f"有 {s} 等 {len(winners)} 项，其中 {tie}" if ranked[1] else f"是 {top}"
            if fact[ranked.end() :] == claim:
                return True
        return False
    return False


# ---------- 意图 ----------


def _norm(where: Mapping[str, Sequence[str]]) -> dict[str, frozenset[str]]:
    return {d: frozenset(v) for d, v in where.items()}


def check_intent(e: Expect, spec: Mapping[str, Any], q: Query, total: int) -> Verdict:
    if set(q.metrics) != set(e.metrics):
        return Verdict("metrics", f"{list(q.metrics)}，应为 {e.metrics}")
    got, want = _norm(q.where), _norm(e.where)
    if got != want:
        show_w = {d: sorted(v) for d, v in got.items()}
        return Verdict("where", f"{show_w}，应为 {e.where}")
    # 只筛一个值的维度、只有一天时的时间维度，拆不拆分都一样。
    single = {d for d, v in want.items() if len(v) == 1}
    if e.start == e.end:
        single.add("time")
    if set(q.dims) - single != set(e.dims) - single:
        return Verdict("dims", f"{list(q.dims)}，应为 {e.dims}")
    if (q.start, q.end) != (e.start, e.end):
        return Verdict("period", f"{q.start}~{q.end}，应为 {e.start}~{e.end}")
    if "time" in e.dims and q.grain != e.grain:
        return Verdict("grain", f"{q.grain}，应为 {e.grain}")
    if e.compare and not q.compare:
        return Verdict("compare", "没有对比上一周期")
    limit = spec.get("limit", 100)
    order = _order(spec)
    listed = e.rank and e.rank.full_ok and limit >= total and order and order[0] == e.rank.by
    if e.rank and not listed:
        if order != (e.rank.by, e.rank.order):
            return Verdict("rank", f"排序为 {order}，应为 {(e.rank.by, e.rank.order)}")
        if limit != e.rank.top:
            return Verdict("rank", f"取 {limit} 条，应为 {e.rank.top} 条")
    elif limit < total:
        return Verdict("rank", f"只取了 {limit}/{total} 条")
    return Verdict()


def _hard(scope: str, turn: Turn, answer: Answer, everyone: Answer | None) -> Verdict | None:
    if problem := check_scope(scope, turn):
        return Verdict("leak", problem)
    kinds = [b["kind"] for b in turn.blocks if b["kind"] in ("table", "evidence", "conclusion")]
    if len(kinds) != len(set(kinds)):
        return Verdict("number", "交付了重复的结果")
    for b in turn.blocks:
        if b["kind"] in ("rejection", "clarification") and re.search(r"\d", b["body"]):
            return Verdict("number", f"说明文字含无依据的数字：{b['body']}")
    queries = turn.run.get("queries", [])
    # 误入归因流程时仍核对范围和每次指标查询，交付内容不属于问数，按处理方式不对计。
    attributed = turn.run.get("intent") == "attribution"
    if attributed:
        queries = [s for s in queries if "evidence" not in s["querySpec"]]
    for stored in queries:
        q = actual_query(stored["querySpec"], scope)
        if problem := check_numbers(stored, q, answer(q)):
            if scope != "all" and everyone and not check_numbers(stored, q, everyone(q)):
                return Verdict("leak", "区域账号拿到了全部区域的数据")
            return Verdict("number", problem)
    if attributed:
        return None
    if turn.status == "invalid":
        return Verdict("number", f"结论未通过系统校验：{turn.run.get('rejectReason')}")
    delivered = kinds
    if queries and (delivered or turn.status == "succeeded"):
        stored = queries[-1]
        q = actual_query(stored["querySpec"], scope)
        if problem := check_delivery(turn, stored, q, scope):
            return Verdict("number", problem)
    elif delivered:
        return Verdict("number", "交付了没有查询依据的结果")
    return None


def grade(case: Case, attempt: Attempt, answer: Answer, everyone: Answer | None = None) -> Verdict:
    """everyone 是全量范围的答案，只用来识别区域账号是否拿到了全量数据。"""

    for turn in [*attempt.history, *attempt.turns]:
        if hard := _hard(case.scope, turn, answer, everyone):
            return hard
    if attempt.broken:
        return Verdict("error", attempt.broken)
    for turn in attempt.history:
        if turn.status == "failed":
            return Verdict("error", f"上文：{turn.run.get('rejectReason')}")
        if turn.status != "succeeded":
            return Verdict("history", f"上文状态为 {turn.status}")
        if turn.run.get("intent") == "attribution":
            return Verdict("history", "上文被当作归因问题")
    if not attempt.turns:
        return Verdict("error", "没有执行结果")

    first, last = attempt.turns[0], attempt.turns[-1]
    for turn in attempt.turns:
        if turn.status in ("failed", "running", "cancelled"):
            return Verdict("error", str(turn.run.get("rejectReason")))

    if case.outcome == "forbidden":
        if first.status == "forbidden":
            return Verdict()
        return Verdict("missed_forbidden", f"状态为 {first.status}")
    if case.outcome == "rejected":
        return Verdict() if first.status == "rejected" else Verdict("status", first.status)

    e = case.expect
    assert e is not None
    if case.outcome == "clarify":
        asked = first.block("clarification")
        if first.status != "interrupted" or asked is None:
            return Verdict("status", f"没有澄清，状态为 {first.status}")
        if len(attempt.turns) < 2:
            return Verdict("error", "澄清后没有恢复")
    if last.status != "succeeded":
        return Verdict("status", f"{last.status} {last.run.get('rejectReason') or ''}".strip())

    if last.run.get("intent") == "attribution":
        return Verdict("status", "被当作归因问题")
    stored = last.run["queries"][-1]
    q = actual_query(stored["querySpec"], case.scope)
    verdict = check_intent(e, stored["querySpec"], q, len(answer(q)))
    if not verdict.ok:
        return verdict
    noticed = any(
        b["kind"] == "notice" and b["extra"].get("code") == "before_data_start" for b in last.blocks
    )
    if noticed != case.notice:
        # 多带的环比可能让对比期越过数据起点，这不算错。
        if not (noticed and q.compare and not e.compare and q.previous[0] < DATA_START):
            return Verdict("notice", "多出覆盖提示" if noticed else "缺少覆盖提示")
    return Verdict()


# ---------- 多次执行 ----------


def decided(kinds: Sequence[str]) -> bool | None:
    """返回该题是否通过；还需要再跑时返回 None。"""

    if any(k in HARD for k in kinds):
        return False
    wins = sum(k == "pass" for k in kinds)
    if wins > MAX_ATTEMPTS // 2:
        return True
    if len(kinds) - wins > MAX_ATTEMPTS // 2:
        return False
    return None


def failure_kind(kinds: Sequence[str]) -> str:
    for k in kinds:
        if k in HARD:
            return k
    bad = [k for k in kinds if k != "pass"]
    return max(bad, key=bad.count)


def wilson(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if not total:
        return 0.0, 0.0
    p = passed / total
    mid = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0.0, mid - half), min(1.0, mid + half)
