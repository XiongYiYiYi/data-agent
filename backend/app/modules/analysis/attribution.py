"""归因的分析范围、基期和拆解数据。所有业务数据都经语义层按身份读取。"""

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any

from app.modules.analysis.baseline import (
    Baseline,
    KnownAnomaly,
    build_baseline,
    days_of,
    excluded_days,
    to_decimal,
)
from app.modules.analysis.decompose import (
    ATTR_METRICS,
    AttrMetric,
    Breakdown,
    Pair,
    decompose,
    is_small,
    metric_values,
    split_dims,
    total_of,
)
from app.modules.analysis.detection import load_config
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import REGION, TIME, Catalog, load_catalog
from app.modules.semantic.compiler import Scope, plan_query
from app.modules.semantic.evidence import EvidenceQuery, EvidenceRows
from app.modules.semantic.guard import check_raw_scope
from app.modules.semantic.query import MAX_LIMIT, DateRange, QueryError, ScopeError, parse_query
from app.modules.semantic.service import QueryResult

MAX_ATTR_DAYS = 14
UNSUPPORTED = "归因分析一次只支持 GMV、转化率、退款率中的一个指标。"
TOO_LONG = "归因分析的时间范围最长为 14 天，请缩短时间范围后再问。"
# 追问时从问数带来的、与归因无关的字段。
IGNORED = {"dimensions", "time_grain", "compare", "order_by", "limit"}
WEEKDAYS = "一二三四五六日"
FILTER_DIMS = (REGION, "channel", "category", "product")
PRODUCT_DIMS = {"category", "product"}
SALES = ("gmv", "units_sold", "paid_orders", "refund_amount")
TRAFFIC = ("visitors",)
CODES = {name: code for code, name in REGIONS.items()}
# 权重相同的连续日期段超过这个数时，改为按天取数。
MAX_SLICES = 4

Filters = Mapping[str, str]
Key = tuple[str, ...]
Cube = dict[Key, Pair]
Runner = Callable[[dict[str, Any], str], Awaitable[tuple[str, QueryResult]]]
EvidenceRunner = Callable[[EvidenceQuery], Awaitable[tuple[str, EvidenceRows]]]


class UnsupportedError(Exception):
    """归因请求超出支持范围，信息可直接展示。"""


@dataclass(frozen=True)
class AttrRequest:
    metric: AttrMetric
    period: DateRange
    # 维度 → 展示名。区域账号的本区域不写在这里。
    filters: dict[str, str] = field(default_factory=dict)

    def as_query(self) -> dict[str, Any]:
        return {
            "metrics": [self.metric],
            "dimensions": [],
            "filters": [{"dimension": d, "op": "eq", "value": v} for d, v in self.filters.items()],
            "time_range": self.period.model_dump(mode="json"),
            "time_grain": "day",
            "order_by": [],
        }


def parse_request(
    catalog: Catalog, raw: Mapping[str, Any], identity: Identity, today: date
) -> AttrRequest:
    """把查询描述形式的归因条件转成请求。写法错误抛 QueryError，超出范围抛 UnsupportedError。"""

    check_raw_scope(identity, raw)
    kept = {k: v for k, v in raw.items() if k not in IGNORED and v is not None}
    kept.setdefault("time_range", {"preset": "last_7_days"})
    spec = parse_query(kept)
    metric: AttrMetric | None = next((m for m in ATTR_METRICS if spec.metrics == [m]), None)
    if metric is None:
        raise UnsupportedError(UNSUPPORTED)
    span = spec.time_range
    if span.start and span.end and (span.end - span.start).days >= MAX_ATTR_DAYS:
        raise UnsupportedError(TOO_LONG)
    try:
        plan = plan_query(catalog, spec, Scope(identity.region_name), today)
    except ScopeError:
        raise
    except QueryError as exc:
        if exc.code == "unsupported_dimension":
            raise UnsupportedError("转化率没有品类和商品粒度，不能带这类筛选做归因。") from exc
        raise
    if plan.period.days > MAX_ATTR_DAYS:
        raise UnsupportedError(TOO_LONG)
    filters: dict[str, str] = {}
    for dim, values in plan.filters.items():
        if dim not in FILTER_DIMS:
            raise UnsupportedError("归因分析只支持按区域、渠道、品类和商品限定范围。")
        if len(values) != 1:
            raise UnsupportedError("归因分析的每个维度只能限定一个取值，请缩小范围后再问。")
        if dim == REGION and identity.region_name:
            continue
        filters[dim] = (catalog.dimensions[dim].values or {}).get(values[0], values[0])
    return AttrRequest(metric, plan.period, filters)


def _filter(dim: str, values: list[str]) -> dict[str, Any]:
    if len(values) == 1:
        return {"dimension": dim, "op": "eq", "value": values[0]}
    return {"dimension": dim, "op": "in", "value": values}


@dataclass
class Source:
    """绑定身份的取数入口。runner 可由编排层替换，用来记录查询。"""

    queries: ScopedQueries
    identity: Identity
    runner: Runner | None = None
    used: list[str] = field(default_factory=list)
    evidence_runner: EvidenceRunner | None = None

    async def evidence(self, query: EvidenceQuery) -> EvidenceRows:
        if self.evidence_runner is None:
            return await self.queries.evidence(self.identity, query)
        query_id, result = await self.evidence_runner(query)
        self.used.append(query_id)
        return result

    async def run(self, spec: dict[str, Any], name: str) -> QueryResult:
        if self.runner is None:
            result = await self.queries.run(self.identity, spec)
        else:
            query_id, result = await self.runner(spec, name)
            self.used.append(query_id)
        if result.truncated:
            raise QueryError("truncated", "归因取数结果被截断")
        return result

    @property
    def own_region(self) -> str | None:
        return self.identity.region_name


def _slices(weights: Mapping[date, Fraction]) -> list[tuple[date, date, Fraction]]:
    found: list[tuple[date, date, Fraction]] = []
    for d in sorted(weights):
        if found and found[-1][1] + timedelta(days=1) == d and found[-1][2] == weights[d]:
            found[-1] = (found[-1][0], d, weights[d])
        else:
            found.append((d, d, weights[d]))
    return found


class Dataset:
    """一次归因的基期和取数缓存。"""

    def __init__(
        self,
        source: Source,
        request: AttrRequest,
        baselines: dict[str, Baseline],
        sizes: dict[str, int],
    ) -> None:
        self.source = source
        self.request = request
        # 区域展示名 → 基期。
        self.baselines = baselines
        self._sizes = sizes
        self._cache: dict[Any, Cube] = {}
        self._origin: dict[Any, list[str]] = {}
        # 各维度的已知取值。
        self.values: dict[str, set[str]] = {}

    @property
    def regions(self) -> list[str]:
        return list(self.baselines)

    @property
    def fixed(self) -> set[str]:
        return {*self.request.filters, *([REGION] if len(self.baselines) == 1 else [])}

    @property
    def by_product(self) -> bool:
        return bool(PRODUCT_DIMS & set(self.request.filters))

    @property
    def missing(self) -> list[str]:
        return [r for r, b in self.baselines.items() if not b.sufficient]

    def _spec(
        self,
        metrics: Iterable[str],
        dims: list[str],
        filters: Filters,
        regions: list[str],
        start: date,
        end: date,
        daily: bool,
    ) -> dict[str, Any]:
        where = [_filter(d, [v]) for d, v in filters.items() if d != REGION]
        group = [d for d in dims if d != REGION]
        if self.source.own_region is None:
            where.append(_filter(REGION, regions))
            group.insert(0, REGION)
        if daily:
            group.append(TIME)
        return {
            "metrics": list(metrics),
            "dimensions": group,
            "filters": where,
            "time_range": {"start": start.isoformat(), "end": end.isoformat()},
            "limit": MAX_LIMIT,
        }

    async def _sum(
        self,
        metrics: tuple[str, ...],
        dims: list[str],
        filters: Filters,
        regions: list[str],
        weights: Mapping[date, Fraction],
        out: dict[Key, dict[str, Fraction]],
        name: str,
    ) -> None:
        inner = [d for d in dims if d != REGION]
        slices = _slices(weights)
        daily = len(slices) > MAX_SLICES
        if daily:
            width = max(1, len(regions))
            for d in inner:
                width *= max(1, 1 if d in filters else self._sizes.get(d, 1))
            step = max(1, MAX_LIMIT // width)
            first, last = min(weights), max(weights)
            slices = [
                (
                    first + timedelta(days=i),
                    min(last, first + timedelta(days=i + step - 1)),
                    Fraction(1),
                )
                for i in range(0, (last - first).days + 1, step)
            ]
        for start, end, weight in slices:
            result = await self.source.run(
                self._spec(metrics, dims, filters, regions, start, end, daily), name
            )
            for row in result.rows:
                w = weights.get(row[TIME]) if daily else weight
                if w is None:
                    continue
                cell = out.setdefault(
                    (str(row.get(REGION) or self.source.own_region), *(row[d] for d in inner)), {}
                )
                for m in metrics:
                    cell[m] = cell.get(m, Fraction(0)) + Fraction(row[m] or 0) * w

    async def cube(
        self,
        dims: Iterable[str] = (),
        filters: Filters | None = None,
        metrics: tuple[str, ...] | None = None,
        name: str = "attribution",
    ) -> Cube:
        """按（区域，*dims）分组的两期合计。filters 默认用分析范围。"""

        inner = [d for d in dims if d != REGION]
        scope = dict(self.request.filters if filters is None else filters)
        if metrics is None:
            product = bool(PRODUCT_DIMS & {*inner, *scope})
            metrics = SALES if product else (*SALES, *TRAFFIC)
        key = (tuple(inner), tuple(sorted(scope.items())), metrics)
        if key in self._cache:
            # 复用缓存时也记下数据来自哪些查询。
            self.source.used += self._origin[key]
            return self._cache[key]
        mark = len(self.source.used)

        regions = [r for r in self.regions if scope.get(REGION, r) == r]
        shared: dict[tuple[tuple[date, Fraction], ...], list[str]] = {}
        for r in regions:
            shared.setdefault(tuple(self.baselines[r].weights().items()), []).append(r)
        base: dict[Key, dict[str, Fraction]] = {}
        current: dict[Key, dict[str, Fraction]] = {}
        for weights, group in shared.items():
            await self._sum(metrics, inner, scope, group, dict(weights), base, name)
        if regions:
            period = self.request.period
            now = {d: Fraction(1) for d in days_of(period.start, period.end)}
            await self._sum(metrics, inner, scope, regions, now, current, name)

        def plain(cell: Mapping[str, Fraction]) -> dict[str, Decimal]:
            return {m: to_decimal(cell.get(m, Fraction(0))) for m in metrics}

        cube = {
            k: Pair(plain(base.get(k, {})), plain(current.get(k, {})))
            for k in sorted({*base, *current})
        }
        self._cache[key] = cube
        self._origin[key] = self.source.used[mark:]
        return cube

    async def total(self, filters: Filters | None = None, name: str = "attribution") -> Pair:
        return total_of(list((await self.cube((), filters, name=name)).values()))


def regroup(cube: Cube, index: int) -> dict[str, Pair]:
    groups: dict[str, list[Pair]] = {}
    for k, pair in cube.items():
        groups.setdefault(k[index], []).append(pair)
    return {name: total_of(items) for name, items in groups.items()}


def _object(filters: Filters) -> tuple[str, str]:
    """渠道级、商品级异常只在范围恰好是该对象时生效。"""

    rest = {d: v for d, v in filters.items() if d != REGION}
    if len(rest) == 1 and "product" in rest:
        return "product", rest["product"]
    if len(rest) == 1 and "channel" in rest:
        labels = load_catalog().dimensions["channel"].values or {}
        codes = {label: code for code, label in labels.items()}
        return "channel", codes.get(rest["channel"], rest["channel"])
    return "region", ""


async def open_dataset(
    source: Source, request: AttrRequest, known: Iterable[KnownAnomaly] = ()
) -> Dataset:
    """校验筛选值并确定各区域的基期，此时还不取分析指标。known 为已记录的异常。"""

    known = [*load_config().known(), *known]
    check_raw_scope(source.identity, {"filters": dict(request.filters)})
    if request.period.days > MAX_ATTR_DAYS or request.period.days < 1:
        raise UnsupportedError(TOO_LONG)
    sizes = {
        d: await source.queries.dimension_values(source.identity, d)
        for d in ("channel", "category", "product")
    }
    catalog = load_catalog()
    for dim, value in request.filters.items():
        if dim in sizes and value not in sizes[dim]:
            options = "、".join(sizes[dim][:20]) + ("等" if len(sizes[dim]) > 20 else "")
            raise QueryError(
                "unknown_value", f"{catalog.dimensions[dim].name}没有取值 {value}，可选：{options}"
            )
    if source.own_region:
        regions = [source.own_region]
    else:
        regions = await source.queries.dimension_values(source.identity, REGION)
        if REGION in request.filters:
            if request.filters[REGION] not in regions:
                raise QueryError(
                    "unknown_value",
                    f"区域没有取值 {request.filters[REGION]}，可选：{'、'.join(regions)}",
                )
            regions = [request.filters[REGION]]
    data_start = await source.queries.data_start(source.identity)
    period = request.period
    kind, obj = _object(request.filters)
    baselines = {
        r: build_baseline(
            period.start,
            period.end,
            data_start,
            excluded_days(known, CODES.get(r, r), period.start, kind, obj),
        )
        for r in regions
    }
    data = Dataset(source, request, baselines, {d: len(v) for d, v in sizes.items()})
    data.values = {d: set(v) for d, v in sizes.items()}
    return data


@dataclass(frozen=True)
class Analysis:
    """拆解阶段的结果。problem 非空表示数据不足。"""

    total: Pair = field(default_factory=Pair)
    before: Decimal = Decimal(0)
    after: Decimal = Decimal(0)
    small: bool = False
    breakdown: Breakdown | None = None
    problem: str = ""


async def analyze(data: Dataset) -> Analysis:
    if not data.baselines:
        return Analysis(problem="当前范围内没有数据。")
    if data.missing:
        lines = []
        for r in data.missing:
            b = data.baselines[r]
            if not b.covered:
                return Analysis(problem="本期早于数据起始日，无法建立基期。")
            counts = "、".join(f"周{WEEKDAYS[w]} {n} 天" for w, n in b.counts.items())
            lines.append(f"{r}：{counts}")
        return Analysis(
            problem="基期同一星期几的有效日期不足 2 天，无法建立基期。" + "；".join(lines) + "。"
        )
    request = data.request
    channels = await data.cube(["channel"])
    total = total_of(list(channels.values()))
    values = metric_values(request.metric, total)
    if values is None:
        what = "访客数" if request.metric == "conversion_rate" else "GMV"
        return Analysis(total, problem=f"基期或本期的{what}为零，无法计算比率。")
    before, after = values
    groups: dict[str, dict[str, Pair]] = {}
    for dim in split_dims(request.metric, data.fixed):
        if dim == REGION:
            groups[dim] = regroup(channels, 0)
        elif dim == "channel":
            groups[dim] = regroup(channels, 1)
        else:
            groups[dim] = regroup(await data.cube(["product"]), 1)
    return Analysis(
        total,
        before,
        after,
        is_small(request.metric, before, after),
        breakdown=decompose(request.metric, total, groups, data.by_product),
    )


LAUNCH_PREFIX = "归因分析："
LAUNCH_SEP = "｜"
_LAUNCH_SPAN = re.compile(r"(\d{4}-\d{2}-\d{2}) 至 (\d{4}-\d{2}-\d{2})")


def launch_text(catalog: Catalog, metric: str, period: DateRange, filters: Filters) -> str:
    """按条件发起归因时使用的固定问法，前后端一致。"""

    parts = [catalog.metrics[metric].name, f"{period.start} 至 {period.end}"]
    parts += [f"{catalog.dimensions[d].name}={filters[d]}" for d in FILTER_DIMS if d in filters]
    return LAUNCH_PREFIX + LAUNCH_SEP.join(parts)


def parse_launch(catalog: Catalog, question: str) -> dict[str, Any] | None:
    """识别固定问法，直接得到归因条件。不合格式时返回 None，交给模型理解。"""

    text = question.strip()
    if not text.startswith(LAUNCH_PREFIX):
        return None
    head, *rest = text[len(LAUNCH_PREFIX) :].split(LAUNCH_SEP)
    metric = next((m for m in ATTR_METRICS if catalog.metrics[m].name == head), None)
    span = _LAUNCH_SPAN.fullmatch(rest[0]) if rest else None
    if metric is None or span is None:
        return None
    dims = {catalog.dimensions[d].name: d for d in FILTER_DIMS}
    filters: dict[str, str] = {}
    for part in rest[1:]:
        name, _, value = part.partition("=")
        dim = dims.get(name)
        if dim is None or dim in filters or not value.strip():
            return None
        filters[dim] = value.strip()
    return {
        "metrics": [metric],
        "time_range": {"start": span[1], "end": span[2]},
        "filters": [{"dimension": d, "op": "eq", "value": v} for d, v in filters.items()],
    }
