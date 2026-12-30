"""指标拆解：GMV 用 LMDI，比率用中点权重法。规则见 docs/attribution-spec.md。"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Literal

AttrMetric = Literal["gmv", "conversion_rate", "refund_rate"]
ATTR_METRICS: tuple[AttrMetric, ...] = ("gmv", "conversion_rate", "refund_rate")
SPLIT_DIMS = ("region", "channel", "product")
RATIO_PARTS = {
    "conversion_rate": ("paid_orders", "visitors"),
    "refund_rate": ("refund_amount", "gmv"),
}
UNALLOCATED_FLOOR = 0.00005
SMALL = {
    "gmv": Fraction("0.05"),
    "conversion_rate": Fraction("0.002"),
    "refund_rate": Fraction("0.005"),
}

Values = Mapping[str, Decimal]


@dataclass(frozen=True)
class Pair:
    """同一对象两期的可加指标合计。"""

    base: Values = field(default_factory=dict)
    current: Values = field(default_factory=dict)

    def b(self, key: str) -> Decimal:
        return self.base.get(key, Decimal(0))

    def c(self, key: str) -> Decimal:
        return self.current.get(key, Decimal(0))


def total_of(pairs: Sequence[Pair] | Mapping[str, Pair]) -> Pair:
    items = pairs.values() if isinstance(pairs, Mapping) else pairs
    base: dict[str, Decimal] = {}
    current: dict[str, Decimal] = {}
    for p in items:
        for src, dst in ((p.base, base), (p.current, current)):
            for k, v in src.items():
                dst[k] = dst.get(k, Decimal(0)) + v
    return Pair(base, current)


def metric_values(metric: str, pair: Pair) -> tuple[Decimal, Decimal] | None:
    """两期指标值。比率任一分母为 0 时为空。"""

    if metric == "gmv":
        return pair.b("gmv"), pair.c("gmv")
    num, den = RATIO_PARTS[metric]
    if not pair.b(den) or not pair.c(den):
        return None
    return pair.b(num) / pair.b(den), pair.c(num) / pair.c(den)


def is_small(metric: str, base: Decimal, current: Decimal) -> bool:
    size = abs(Fraction(current) - Fraction(base))
    if metric == "gmv":
        if not base:
            return not current
        size /= Fraction(base)
    return size < SMALL[metric]


def lmdi(
    before: Sequence[float | None],
    after: Sequence[float | None],
    total: tuple[float, float] | None = None,
) -> tuple[list[float], bool]:
    """LMDI 加法分解。任一因子为 0 或缺失时，总变化全部记在第一个因子。"""

    def product(xs: Sequence[float | None]) -> float:
        return math.prod(x or 0.0 for x in xs)

    v0, v1 = total or (product(before), product(after))
    xs = [x for x in before if x is not None and x > 0]
    ys = [y for y in after if y is not None and y > 0]
    if len(xs) < len(before) or len(ys) < len(after) or v0 <= 0 or v1 <= 0:
        return [v1 - v0, *[0.0] * (len(before) - 1)], True
    weight = v0 if v0 == v1 else (v1 - v0) / math.log(v1 / v0)
    return [weight * math.log(y / x) for x, y in zip(xs, ys, strict=True)], False


@dataclass(frozen=True)
class RatioGroup:
    n0: float
    d0: float
    n1: float
    d1: float


@dataclass(frozen=True)
class RatioSplit:
    r0: float
    r1: float
    mix: float
    rate: float


def ratio_group(metric: str, pair: Pair) -> RatioGroup:
    num, den = RATIO_PARTS[metric]
    return RatioGroup(
        float(pair.b(num)), float(pair.b(den)), float(pair.c(num)), float(pair.c(den))
    )


def rate_term(g: RatioGroup, d0: float, d1: float) -> float:
    """一组的比率变化项，权重按整体分母计算。"""

    if not g.d0 or not g.d1:
        return 0.0
    return (g.n1 / g.d1 - g.n0 / g.d0) * (g.d0 / d0 + g.d1 / d1) / 2


def midpoint(groups: Sequence[RatioGroup]) -> tuple[list[RatioSplit], float]:
    """返回各组的结构变化、比率变化，以及未分摊的差额。"""

    d0, d1 = sum(g.d0 for g in groups), sum(g.d1 for g in groups)
    if not d0 or not d1:
        raise ValueError("整体分母为 0")
    r0, r1 = sum(g.n0 for g in groups) / d0, sum(g.n1 for g in groups) / d1
    center = (r0 + r1) / 2
    splits = []
    for g in groups:
        x1 = g.n1 / g.d1 if g.d1 else 0.0
        x0 = g.n0 / g.d0 if g.d0 else x1
        if not g.d1:
            x1 = x0
        mix = (g.d1 / d1 - g.d0 / d0) * ((x0 + x1) / 2 - center)
        splits.append(RatioSplit(x0, x1, mix, rate_term(g, d0, d1)))
    return splits, (r1 - r0) - sum(s.mix + s.rate for s in splits)


@dataclass(frozen=True)
class Factor:
    key: str
    name: str
    value: float
    before: float | None = None
    after: float | None = None


@dataclass(frozen=True)
class Share:
    name: str
    # 比率在该组分母为 0 时为空。
    before: float | None
    after: float | None
    value: float
    mix: float | None = None
    rate: float | None = None


@dataclass(frozen=True)
class DimensionSplit:
    dimension: str
    rows: tuple[Share, ...]
    unallocated: float = 0.0

    @property
    def mix(self) -> float:
        return sum(r.mix or 0.0 for r in self.rows)

    @property
    def rate(self) -> float:
        return sum(r.rate or 0.0 for r in self.rows)


@dataclass(frozen=True)
class Breakdown:
    metric: AttrMetric
    before: float
    after: float
    method: str
    factors: tuple[Factor, ...]
    dimensions: tuple[DimensionSplit, ...]
    zero: bool = False
    # 比率瀑布图所用的维度。
    main: str | None = None

    @property
    def change(self) -> float:
        return self.after - self.before


def split_dims(metric: str, fixed: Sequence[str] | set[str]) -> list[str]:
    return [
        d
        for d in SPLIT_DIMS
        if d not in fixed and not (metric == "conversion_rate" and d == "product")
    ]


def _div(a: Decimal, b: Decimal) -> float | None:
    return float(a / b) if b else None


def _sorted(rows: list[Share]) -> tuple[Share, ...]:
    return tuple(sorted(rows, key=lambda r: (-abs(r.value), r.name)))


def _gmv(total: Pair, groups: Mapping[str, Mapping[str, Pair]], by_units: bool) -> Breakdown:
    def factors(get) -> list[float | None]:
        if by_units:
            return [float(get("units_sold")), _div(get("gmv"), get("units_sold"))]
        return [
            float(get("visitors")),
            _div(get("paid_orders"), get("visitors")),
            _div(get("gmv"), get("paid_orders")),
        ]

    names = (
        [("units_sold", "销量"), ("unit_price", "单价")]
        if by_units
        else [("visitors", "访客数"), ("conversion_rate", "转化率"), ("aov", "客单价")]
    )
    v0, v1 = float(total.b("gmv")), float(total.c("gmv"))
    x0, x1 = factors(total.b), factors(total.c)
    parts, zero = lmdi(x0, x1, (v0, v1))
    dims = tuple(
        DimensionSplit(
            d,
            _sorted(
                [
                    Share(n, float(p.b("gmv")), float(p.c("gmv")), float(p.c("gmv") - p.b("gmv")))
                    for n, p in groups[d].items()
                ]
            ),
        )
        for d in SPLIT_DIMS
        if d in groups
    )
    return Breakdown(
        "gmv",
        v0,
        v1,
        "LMDI 加法分解：GMV = " + " × ".join(n for _, n in names),
        tuple(Factor(k, n, v, a, b) for (k, n), v, a, b in zip(names, parts, x0, x1, strict=True)),
        dims,
        zero,
    )


def _ratio(metric: AttrMetric, total: Pair, groups: Mapping[str, Mapping[str, Pair]]) -> Breakdown:
    whole = ratio_group(metric, total)
    r0, r1 = whole.n0 / whole.d0, whole.n1 / whole.d1
    dims: list[DimensionSplit] = []
    for d in SPLIT_DIMS:
        if not groups.get(d):
            continue
        names = list(groups[d])
        parts = [ratio_group(metric, groups[d][n]) for n in names]
        splits, rest = midpoint(parts)
        rows = [
            Share(
                n,
                s.r0 if g.d0 else None,
                s.r1 if g.d1 else None,
                s.mix + s.rate,
                s.mix,
                s.rate,
            )
            for n, g, s in zip(names, parts, splits, strict=True)
        ]
        dims.append(DimensionSplit(d, _sorted(rows), rest))
    if not dims:
        return Breakdown(
            metric,
            r0,
            r1,
            "当前范围没有可再拆分的维度，变化全部来自自身比率",
            (Factor("rate", "比率变化", r1 - r0, r0, r1),),
            (),
        )
    # 抹掉浮点误差，相同时保持区域、渠道、商品的顺序。
    main = max(dims, key=lambda s: round(abs(s.mix), 12))
    factors = [Factor("mix", "结构变化", main.mix), Factor("rate", "比率变化", main.rate)]
    if abs(main.unallocated) >= UNALLOCATED_FLOOR:
        factors.append(Factor("unallocated", "未分摊", main.unallocated))
    weight = "访客占比" if metric == "conversion_rate" else "GMV 占比"
    label = {"region": "区域", "channel": "渠道", "product": "商品"}[main.dimension]
    return Breakdown(
        metric,
        r0,
        r1,
        f"中点权重法，按{label}拆分：结构变化 = {weight}变化 ×（该组两期比率均值 − 整体水平）；"
        f"比率变化 = 比率变化 × 两期{weight}均值",
        tuple(factors),
        (main, *(s for s in dims if s is not main)),
        main=main.dimension,
    )


def decompose(
    metric: AttrMetric,
    total: Pair,
    groups: Mapping[str, Mapping[str, Pair]],
    by_units: bool = False,
) -> Breakdown:
    if metric == "gmv":
        return _gmv(total, groups, by_units)
    return _ratio(metric, total, groups)
