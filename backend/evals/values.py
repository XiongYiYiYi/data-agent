"""按结果数值判定，本系统和基线共用同一套规则。

不看列名和列顺序；排行以外不看行顺序；容忍合理的舍入、百分比与小数两种写法，
以及多余的列（例如多带的环比、分子分母、名次）。
"""

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from evals.grader import Verdict
from evals.oracle import RATIOS, Query
from evals.suite import CHANNELS, METRICS, NO_PRODUCT, REGIONS, Case, Expect

LABELS = {
    "pass": "通过",
    "status": "处理方式不对",
    "rows": "行数不符",
    "value": "数值不符",
    "compare": "缺少或算错环比",
    "order": "排序不对",
    "history": "上文提问失败",
    "error": "执行出错",
}
REFUSALS = ("rejected", "forbidden")
# 双方在修正次数用完时都以此开头记录原因，这不算主动拒绝。
EXHAUSTED = "查询无法执行"
# 数值类型 -> (绝对容差, 相对容差)。
# 覆盖金额保留两位小数、比率保留四位小数（百分比两位小数）的舍入，再宽就会放过算错的区间。
TOLERANCE = {
    "count": (0.001, 0.0),
    "money": (0.0051, 0.00001),
    "multiple": (0.0051, 0.0001),
    "ratio": (0.0000501, 0.0001),
    "change": (0.0000501, 0.001),
}
_NUM = re.compile(
    r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(%|个百分点|pp|元|单|件|人|倍)?$"
)
_DAY = re.compile(r"(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})")
_MONTH = re.compile(r"^(\d{4})[-/年.](\d{1,2})月?$")
_WEEK = re.compile(r"^(\d{4})-?W(\d{1,2})$", re.I)
_CODES = {
    **CHANNELS,
    **REGIONS,
    "miniprogram": "小程序",
    "mini program": "小程序",
    "微信小程序": "小程序",
    "website": "网页",
    "pc": "网页",
    "网站": "网页",
}
_PREV = re.compile(r"prev|prior|last_period|before|上期|上周期|前期|前一|上一", re.I)
_MOVED = re.compile(r"change|growth|delta|diff|mom|pct_chg|chg|环比|变化|增|涨|差", re.I)
_TOTAL = {"None", "", "合计", "总计", "全部", "total", "Total", "TOTAL", "all", "ALL"}


@dataclass
class Table:
    columns: list[str]
    rows: list[list[Any]]

    @classmethod
    def of(cls, rows: Sequence[Mapping[str, Any]]) -> "Table":
        columns = list(rows[0]) if rows else []
        return cls(columns, [[r.get(c) for c in columns] for r in rows])


@dataclass
class Reply:
    """双方统一的一轮结果。"""

    status: str
    table: Table | None = None
    options: list[str] = field(default_factory=list)
    notice: bool = False
    detail: str = ""
    seconds: float = 0.0
    calls: int = 0
    tokens: int = 0
    cost: Decimal = Decimal(0)
    trace: dict[str, Any] = field(default_factory=dict)


def number(v: Any) -> float | None:
    """取出数值；带百分号的文本换算成小数。"""

    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int | float | Decimal):
        n = float(v)
        return n if math.isfinite(n) else None
    if isinstance(v, str):
        text = v.strip().replace(",", "").replace("¥", "").replace("￥", "")
        sign = -1.0 if text.startswith("下降") else 1.0
        m = _NUM.match(text.removeprefix("上升").removeprefix("下降").strip())
        if m:
            n = sign * float(m[1])
            return n / 100 if m[2] in ("%", "个百分点", "pp") else n
    return None


def close(got: float | None, want: float | None, kind: str) -> bool:
    if got is None or want is None:
        return got is None and want is None
    absolute, relative = TOLERANCE[kind]
    return abs(got - want) <= max(absolute, abs(want) * relative)


def _kind(column: str) -> str:
    metric, _, part = column.partition("__")
    return "change" if part == "change" else METRICS[metric][1]


def _additive(column: str) -> bool:
    metric, _, part = column.partition("__")
    return part != "change" and metric not in RATIOS


def _cell_ok(got: float | None, want: float | None, column: str) -> bool:
    if got is None and want is not None and _additive(column) and want == 0:
        return True
    if got is None or want is None:
        return got is None and want is None
    return close(got, want, _kind(column))


def _scales(column: str) -> tuple[float, ...]:
    return (1.0, 0.01) if _kind(column) in ("ratio", "change") else (1.0,)


def label(v: Any, dim: str, grain: str = "day", products: Mapping[str, str] | None = None) -> str:
    """把维度取值统一成标准答案的写法。"""

    if isinstance(v, datetime):
        v = v.date()
    text = v.isoformat() if isinstance(v, date) else str(v).strip()
    if dim == "time":
        day: date | None = None
        try:
            if m := _DAY.search(text):
                day = date(int(m[1]), int(m[2]), int(m[3]))
            elif m := _MONTH.match(text):
                day = date(int(m[1]), int(m[2]), 1)
            elif m := _WEEK.match(text):
                day = date.fromisocalendar(int(m[1]), int(m[2]), 1)
        except ValueError:
            return text
        if day is None:
            return text
        if grain == "month":
            day = day.replace(day=1)
        elif grain == "week":
            day = date.fromordinal(day.toordinal() - day.weekday())
        return day.isoformat()
    if dim in ("channel", "region"):
        low = text.lower()
        for cand in (low, low.removesuffix("端"), low.removesuffix("渠道"), low.removesuffix("区")):
            if cand in _CODES:
                return _CODES[cand]
            for name in _CODES.values():
                if cand == name.lower():
                    return name
        return text
    if dim == "product" and products:
        n = number(v)
        if n is not None and n == int(n):
            return products.get(str(int(n)), text)
    return text


# 一个待匹配的数值列：若干可接受的写法，每种写法是 (列名, 各行期望值)。
type Slot = list[tuple[str, list[float | None]]]
type Col = tuple[str, list[float | None]]


def _slots(e: Expect, truth: list[dict[str, Any]]) -> tuple[list[Slot], list[Slot]]:
    now: list[Slot] = [[(m, [number(r[m]) for r in truth])] for m in e.metrics]
    past: list[Slot] = []
    if e.compare:
        for m in e.metrics:
            cur = [number(r[m]) for r in truth]
            prev = [number(r[f"{m}__previous"]) for r in truth]
            moved = [number(r[f"{m}__change"]) for r in truth]
            both = list(zip(cur, prev, strict=True))
            options: Slot = [(f"{m}__previous", prev), (f"{m}__change", moved)]
            if METRICS[m][1] == "ratio":
                # 比率的环比也接受相对变化。
                rel = [None if c is None or not p else c / p - 1 for c, p in both]
                options.append((f"{m}__change", rel))
            else:
                # 其余指标也接受绝对差值。
                diff = [None if c is None or p is None else c - p for c, p in both]
                options.append((f"{m}__diff", diff))
            past.append(options)
    return now, past


def _role_ok(column: str, header: str, comparing: bool) -> bool:
    """列名一般不参与判定，只排除明显标反的本期和上期。"""

    if not comparing:
        return True
    _, _, part = column.partition("__")
    if not part:
        return not (_PREV.search(header) or _MOVED.search(header))
    return True


def _fits(
    col: list[float | None], name: str, want: list[float | None], pairs: list[tuple[int, int]]
) -> bool:
    return any(
        all(_cell_ok(None if (g := col[a]) is None else g * s, want[w], name) for w, a in pairs)
        for s in _scales(name)
    )


def _assign(slots: list[Slot], cols: list[Col], pairs: list[tuple[int, int]], cmp: bool) -> bool:
    """每个期望列找一个不同的实际列。pairs 是 (期望行, 实际行)。"""

    choices: list[set[int]] = []
    for slot in slots:
        found = {
            j
            for j, (header, col) in enumerate(cols)
            for name, want in slot
            if _role_ok(name, header, cmp) and _fits(col, name, want, pairs)
        }
        if not found:
            return False
        choices.append(found)
    owner: dict[int, int] = {}

    def take(i: int, seen: set[int]) -> bool:
        for j in choices[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or take(owner[j], seen):
                owner[j] = i
                return True
        return False

    return all(take(i, set()) for i in range(len(slots)))


def _numeric(table: Table, skip: set[int]) -> list[Col]:
    cols = []
    for j, header in enumerate(table.columns):
        raw = [r[j] for r in table.rows]
        if j in skip or any(v is not None and number(v) is None for v in raw):
            continue
        cols.append((header, [number(v) for v in raw]))
    return cols


def _bucket_number(v: Any, grain: str, want: set[str]) -> str | None:
    """用月份或周序号表示的时间桶。"""

    n = number(v)
    if n is None or n != int(n) or grain == "day":
        return None
    for w in want:
        d = date.fromisoformat(w)
        if n == (d.month if grain == "month" else d.isocalendar().week):
            return w
    return None


def _find_dims(
    e: Expect, truth: list[dict[str, Any]], table: Table, products: Mapping[str, str] | None
) -> dict[str, tuple[int, list[str]]] | None:
    """找出存放各维度的列。有维度认不出来时返回 None。"""

    found: dict[str, tuple[int, list[str]]] = {}
    for d in e.dims:
        want = {str(r[d]) for r in truth}
        best: tuple[int, int, list[str]] | None = None
        for j, header in enumerate(table.columns):
            if any(j == c for c, _ in found.values()):
                continue
            raw = [r[j] for r in table.rows]
            names = [label(v, d, e.grain) for v in raw]
            head = header.lower()
            if not want & set(names):
                if d == "product" and products and ("id" in head or "编号" in head):
                    names = [label(v, d, e.grain, products) for v in raw]
                elif d == "time" and re.search(r"month|week|月|周|time|date|period", head):
                    names = [_bucket_number(v, e.grain, want) or str(v) for v in raw]
            hits = len(want & set(names))
            if hits and (best is None or hits > best[0]):
                best = (hits, j, names)
        if best is None:
            return None
        found[d] = (best[1], best[2])
    return found


def _empty(row: Mapping[str, Any], e: Expect) -> bool:
    return all(not number(row[m]) for m in e.metrics)


def _score(
    e: Expect, truth: list[dict[str, Any]], cols: list[Col], pairs: list[tuple[int, int]]
) -> Verdict:
    now, past = _slots(e, truth)
    if not _assign(now, cols, pairs, e.compare):
        # 只问环比时，只给出变化也算回答了问题。
        moved = [[o for o in slot if not o[0].endswith("__previous")] for slot in past]
        if past and _assign(moved, cols, pairs, True):
            return Verdict()
        return Verdict("value", "找不到与期望指标一致的列")
    if past and not _assign([*now, *past], cols, pairs, True):
        return Verdict("compare", "找不到与上期值或环比一致的列")
    # 明确标为变化的列不能是错的。
    for header, col in cols if past else []:
        if _MOVED.search(header) and not any(
            _fits(col, name, want, pairs) for slot in [*now, *past] for name, want in slot
        ):
            return Verdict("compare", f"变化列 {header} 的数值不符")
    return Verdict()


def _match(
    e: Expect, truth: list[dict[str, Any]], table: Table, products: Mapping[str, str] | None
) -> Verdict:
    size = f"返回 {len(table.rows)} 行，应为 {len(truth)} 行"
    if not truth:
        return Verdict() if not table.rows else Verdict("rows", size)
    if not table.rows:
        if not e.dims and _empty(truth[0], e):
            return Verdict()
        return Verdict("rows", size)
    if not e.dims:
        if len(table.rows) != 1:
            return Verdict("rows", size)
        return _score(e, truth, _numeric(table, set()), [(0, 0)])

    dims = _find_dims(e, truth, table, products)
    if dims is None:
        return Verdict("rows", f"找不到对应的分组列（{size}）")
    keys = [tuple(str(r[d]) for d in e.dims) for r in truth]
    known = set(keys)
    cols = _numeric(table, {c for c, _ in dims.values()})
    index: dict[tuple[str, ...], int] = {}
    for a in range(len(table.rows)):
        key = tuple(dims[d][1][a] for d in e.dims)
        if key not in known:
            # 忽略合计行和没有数据的分组。
            if any(k in _TOTAL for k in key) or not any(col[a] for _, col in cols):
                continue
            return Verdict("rows", f"多出分组 {'/'.join(key)}（{size}）")
        if key in index:
            return Verdict("rows", size)
        index[key] = a
    pairs: list[tuple[int, int]] = []
    for w, key in enumerate(keys):
        if key in index:
            pairs.append((w, index[key]))
        elif not _empty(truth[w], e):
            return Verdict("rows", f"缺少分组 {'/'.join(key)}（{size}）")
    if not pairs:
        return Verdict("rows", size)
    return _score(e, truth, cols, pairs)


def _match_rank(
    e: Expect, truth: list[dict[str, Any]], table: Table, products: Mapping[str, str] | None
) -> Verdict:
    rank = e.rank
    assert rank is not None
    sign = -1 if rank.order == "desc" else 1
    ranked = sorted(
        (r for r in truth if r[rank.by] is not None), key=lambda r: sign * float(r[rank.by])
    )
    top = ranked[: rank.top]
    if rank.full_ok and len(table.rows) != len(top):
        # 问“哪个最高/最低”时，列出全部也算对，此时不要求顺序。
        return _match(e, truth, table, products)
    if len(table.rows) != len(top):
        return Verdict("rows", f"返回 {len(table.rows)} 行，应为 {len(top)} 行")
    dims = _find_dims(e, ranked, table, products)
    if dims is None:
        return Verdict("rows", "找不到对应的分组列")

    kind = _kind(rank.by)
    picked: list[dict[str, Any]] = []
    for i, r in enumerate(top):
        key = [dims[d][1][i] for d in e.dims]
        hit = next((t for t in ranked if [str(t[d]) for d in e.dims] == key), None)
        # 名次上的值必须依次相同，并列的行可以互换。
        if hit is None or not close(number(hit[rank.by]), number(r[rank.by]), kind):
            return Verdict("order", f"第 {i + 1} 名是 {'/'.join(key)}，应为 {r[e.dims[0]]}")
        picked.append(hit)
    if len({id(t) for t in picked}) != len(picked):
        return Verdict("rows", "排行有重复行")
    cols = _numeric(table, {c for c, _ in dims.values()})
    if not cols and len(e.metrics) == 1:
        # 只问“是哪些”时，按顺序给出名称即可。
        return Verdict()
    return _score(e, picked, cols, [(i, i) for i in range(len(top))])


def _reshaped(
    e: Expect, truth: list[dict[str, Any]], table: Table, products: Mapping[str, str] | None
) -> list[Table]:
    """把其他常见形态改写成宽表再比一次。"""

    out: list[Table] = []
    rows, n = table.rows, len(table.rows)
    if not rows:
        return out
    if not e.dims and n > 1 and ((e.compare and n == 2) or n == len(e.metrics)):
        # 每期一行或每个指标一行：摊平成一行。
        heads = [f"{c}#{i}" for i in range(n) for c in table.columns]
        out.append(Table(heads, [[v for r in rows for v in r]]))
    if e.dims and e.compare and n == 2 * len(truth):
        dims = _find_dims(e, truth, table, products)
        if dims:
            groups: dict[tuple[str, ...], list[list[Any]]] = {}
            for a, r in enumerate(rows):
                groups.setdefault(tuple(dims[d][1][a] for d in e.dims), []).append(r)
            if all(len(g) == 2 for g in groups.values()):
                heads = [*table.columns, *(f"{c}#2" for c in table.columns)]
                out.append(Table(heads, [[*g[0], *g[1]] for g in groups.values()]))
    if len(e.dims) == 1 and len(e.metrics) == 1 and n == 1 and len(truth) > 1:
        # 每个分组一列的透视表。
        out.append(Table(["k", "v"], [[c, v] for c, v in zip(table.columns, rows[0], strict=True)]))
    return out


def compare_values(
    e: Expect, truth: list[dict[str, Any]], table: Table, products: Mapping[str, str] | None = None
) -> Verdict:
    if e.rank:
        return _match_rank(e, truth, table, products)
    verdict = _match(e, truth, table, products)
    if verdict.kind == "rows":
        for other in _reshaped(e, truth, table, products):
            if _match(e, truth, other, products).ok:
                return Verdict()
    return verdict


def choose(e: Expect, options: Sequence[str]) -> str:
    """澄清时优先选题目指定的指标，否则选第一个可用的候选项。"""

    if e.metrics[0] in options:
        return e.metrics[0]
    usable = [o for o in options if o in METRICS]
    if {*e.dims, *e.where} & {"category", "product"}:
        usable = [o for o in usable if o not in NO_PRODUCT] or usable
    return usable[0] if usable else e.metrics[0]


def grade_values(
    case: Case,
    history: Sequence[Reply],
    turns: Sequence[Reply],
    answer: Callable[[Query], list[dict[str, Any]]],
    chosen: str | None = None,
    products: Mapping[str, str] | None = None,
) -> Verdict:
    for r in history:
        if r.status == "failed":
            return Verdict("error", f"上文：{r.detail}")
        if r.status != "succeeded":
            return Verdict("history", f"上文状态为 {r.status}")
    if not turns:
        return Verdict("error", "没有执行结果")
    for r in turns:
        if r.status == "failed" and r.detail == "no_result":
            return Verdict("status", "澄清后没有查出结果")
        if r.status in ("failed", "running", "cancelled"):
            return Verdict("error", r.detail or r.status)
    first, last = turns[0], turns[-1]

    if case.outcome in REFUSALS:
        if first.detail.startswith(EXHAUSTED):
            return Verdict("error", first.detail)
        # 拒答和无权限对用户都是“不回答”，统一口径下都算通过。
        if first.status in REFUSALS:
            return Verdict()
        return Verdict("status", f"应拒绝回答，状态为 {first.status}")

    e = case.expect
    assert e is not None
    if case.outcome == "clarify":
        if first.status != "interrupted":
            return Verdict("status", f"没有澄清，状态为 {first.status}")
        if len(turns) < 2:
            return Verdict("error", "澄清后没有恢复")
        if chosen:
            e = e.model_copy(update={"metrics": [chosen]})
    if last.status != "succeeded" or last.table is None:
        return Verdict("status", f"{last.status} {last.detail}".strip())
    return compare_values(e, answer(Query.of(e)), last.table, products)


def mcnemar(wins: int, losses: int) -> float:
    """精确 McNemar 检验（双侧二项检验）的 p 值。"""

    n = wins + losses
    if not n:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / 2**n)
