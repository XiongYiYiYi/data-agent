"""校验查询描述并编译成参数化 SQL。"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.modules.semantic.catalog import REGION, TIME, Catalog
from app.modules.semantic.query import DateRange, QueryError, QuerySpec, ScopeError, resolve_range


@dataclass(frozen=True)
class Scope:
    """数据权限范围。region 为区域中文名，None 表示全部区域。"""

    region: str | None

    @property
    def label(self) -> str:
        return self.region or "全部区域"


ALL_REGIONS = Scope(region=None)


@dataclass(frozen=True)
class Plan:
    spec: QuerySpec
    scope: Scope
    period: DateRange
    previous: DateRange | None
    filters: dict[str, list[str]]


@dataclass(frozen=True)
class Compiled:
    sql: str
    params: dict[str, Any] = field(default_factory=dict)
    columns: tuple[str, ...] = ()
    # 为真时多取的一行在开头，截断时保留较新的数据。
    keep_latest: bool = False


def _names(catalog: Catalog, keys: list[str], kind: str) -> str:
    table = catalog.metrics if kind == "metric" else catalog.dimensions
    return "、".join(f"{table[k].name}({k})" for k in keys)


def _check_scope(spec: QuerySpec, scope: Scope) -> None:
    if scope.region is None:
        return
    if REGION in spec.dimensions:
        raise ScopeError(
            "out_of_scope", f"当前账号只能查看{scope.region}的数据，不能按区域拆分或对比"
        )
    for f in spec.filters:
        if f.dimension == REGION and any(v != scope.region for v in f.values):
            raise ScopeError("out_of_scope", f"当前账号只能查看{scope.region}的数据")


def plan_query(catalog: Catalog, spec: QuerySpec, scope: Scope, today: date) -> Plan:
    # 权限先于其他校验，越权请求不进入修正流程。
    _check_scope(spec, scope)

    for keys, label in ((spec.metrics, "指标"), (spec.dimensions, "维度")):
        if len(set(keys)) != len(keys):
            raise QueryError("duplicate_field", f"{label}重复")
    for key in spec.metrics:
        if key not in catalog.metrics:
            options = _names(catalog, list(catalog.metrics), "metric")
            raise QueryError("unknown_metric", f"没有指标 {key}，可用指标：{options}")

    used = [*spec.dimensions, *(f.dimension for f in spec.filters)]
    for dim in used:
        if dim not in catalog.dimensions:
            options = _names(catalog, list(catalog.dimensions), "dimension")
            raise QueryError("unknown_dimension", f"没有维度 {dim}，可用维度：{options}")
        for key in spec.metrics:
            allowed = catalog.allowed_dimensions(key)
            if dim not in allowed:
                raise QueryError(
                    "unsupported_dimension",
                    f"{catalog.metrics[key].name}不能按{catalog.dimensions[dim].name}拆分或筛选，"
                    f"可用维度：{_names(catalog, allowed, 'dimension')}",
                )

    filters: dict[str, list[str]] = {}
    for f in spec.filters:
        dim = catalog.dimensions[f.dimension]
        if f.dimension == TIME:
            raise QueryError("invalid_filter", "时间请用 time_range 指定")
        if f.dimension in filters:
            raise QueryError("invalid_filter", f"{dim.name}只能有一个筛选条件")
        values = list(dict.fromkeys(f.values))
        if dim.values:
            lookup = {**{k: k for k in dim.values}, **{v.lower(): k for k, v in dim.values.items()}}
            unknown = [v for v in values if v.lower() not in lookup]
            if unknown:
                options = "、".join(dim.values.values())
                raise QueryError(
                    "unknown_value", f"{dim.name}没有取值 {'、'.join(unknown)}，可选：{options}"
                )
            values = list(dict.fromkeys(lookup[v.lower()] for v in values))
        filters[f.dimension] = values
    if scope.region is not None:
        filters[REGION] = [scope.region]

    for order in spec.order_by:
        if order.field not in spec.metrics and order.field not in spec.dimensions:
            raise QueryError("invalid_order", f"排序字段 {order.field} 不在本次查询的指标或维度中")

    period = resolve_range(spec.time_range, today)
    previous = period.previous() if spec.compare else None
    return Plan(spec, scope, period, previous, filters)


def _from(catalog: Catalog, source_key: str, dims: set[str]) -> str:
    source = catalog.sources[source_key]
    sql = f"{source.table} f"
    if REGION in dims:
        sql += " JOIN biz.regions r ON r.region_id = f.region_id"
    if any(catalog.dimensions[d].needs_product for d in dims):
        sql += " JOIN biz.products p ON p.product_id = f.product_id"
    return sql


def _bucket(column: str, grain: str) -> str:
    return column if grain == "day" else f"date_trunc('{grain}', {column}::timestamp)::date"


def _aggregate(catalog: Catalog, plan: Plan, name: str, shift: bool, ctes: list[str]) -> str:
    """把一个区间的聚合结果写成名为 name 的 CTE。"""

    spec = plan.spec
    dims = spec.dimensions
    touched = {*dims, *plan.filters}
    grouped: dict[str, list[str]] = {}
    for key in spec.metrics:
        for base in catalog.base_metrics(key):
            bucket = grouped.setdefault(str(catalog.metrics[base].source), [])
            if base not in bucket:
                bucket.append(base)

    owner: dict[str, str] = {}
    aliases = [f"{name}{n}" for n in range(len(grouped))]
    for alias, (source_key, bases) in zip(aliases, grouped.items(), strict=True):
        source = catalog.sources[source_key]
        day = f"f.{source.date}"
        # 对比期先平移到本期，再分桶，保证两期每个桶覆盖相同天数。
        aligned = f"({day} + CAST(:shift AS integer))" if shift else day
        select = [
            f"{_bucket(aligned, spec.time_grain) if d == TIME else catalog.dimensions[d].column}"
            f" AS d_{d}"
            for d in dims
        ]
        select += [f"{catalog.metrics[b].expr} AS m_{b}" for b in bases]
        where = [f"{day} BETWEEN :{name}_start AND :{name}_end"]
        if source.where:
            where.append(source.where)
        for i, d in enumerate(plan.filters):
            where.append(f"{catalog.dimensions[d].column} = ANY(:f{i})")
        body = f"SELECT {', '.join(select)}\n  FROM {_from(catalog, source_key, touched)}\n"
        body += "  WHERE " + " AND ".join(where)
        if dims:
            body += "\n  GROUP BY " + ", ".join(str(i + 1) for i in range(len(dims)))
        ctes.append(f"{alias} AS (\n  {body}\n)")
        owner.update({b: alias for b in bases})

    def dim_ref(d: str, upto: int) -> str:
        refs = [f"{a}.d_{d}" for a in aliases[:upto]]
        return refs[0] if upto == 1 else f"COALESCE({', '.join(refs)})"

    joined = aliases[0]
    for n in range(1, len(aliases)):
        if dims:
            on = " AND ".join(f"{aliases[n]}.d_{d} = {dim_ref(d, n)}" for d in dims)
            joined += f"\n  FULL JOIN {aliases[n]} ON {on}"
        else:
            joined += f"\n  CROSS JOIN {aliases[n]}"

    def base_ref(b: str) -> str:
        return f"COALESCE({owner[b]}.m_{b}, 0)"

    select = [f"{dim_ref(d, len(aliases))} AS d_{d}" for d in dims]
    for key in spec.metrics:
        parts = catalog.metrics[key].parts
        expr = (
            f"{base_ref(parts[0])}::numeric / NULLIF({base_ref(parts[1])}, 0)"
            if parts
            else base_ref(key)
        )
        select.append(f"{expr} AS m_{key}")
    ctes.append(f"{name} AS (\n  SELECT {', '.join(select)}\n  FROM {joined}\n)")
    return name


def compile_query(catalog: Catalog, plan: Plan) -> Compiled:
    """每个事实表先各自聚合，再按维度全外连接。多取一行用于判断是否截断。"""

    spec = plan.spec
    dims = spec.dimensions
    params: dict[str, Any] = {
        "cur_start": plan.period.start,
        "cur_end": plan.period.end,
        "limit": spec.limit + 1,
    }
    for i, values in enumerate(plan.filters.values()):
        params[f"f{i}"] = values

    ctes: list[str] = []
    periods = [_aggregate(catalog, plan, "cur", False, ctes)]
    if plan.previous:
        params |= {
            "prev_start": plan.previous.start,
            "prev_end": plan.previous.end,
            "shift": plan.period.days,
        }
        periods.append(_aggregate(catalog, plan, "prev", True, ctes))

    keys = [f"d_{d}" for d in dims]
    if keys:
        # 合并两期出现过的分组，本期归零的分组也保留。
        sources = [f"SELECT {', '.join(keys)} FROM {p}" for p in periods]
        if dims == [TIME]:
            first = _bucket("CAST(:cur_start AS date)", spec.time_grain)
            sources.append(
                "SELECT g::date AS d_time FROM generate_series("
                f"{first}::timestamp, CAST(:cur_end AS timestamp), "
                f"interval '1 {spec.time_grain}') g"
            )
        ctes.append(f"keys AS (\n  {'\n  UNION '.join(sources)}\n)")
        joined = "keys" + "".join(
            f"\nLEFT JOIN {p} ON " + " AND ".join(f"{p}.{k} = keys.{k}" for k in keys)
            for p in periods
        )
    else:
        joined = " CROSS JOIN ".join(periods)

    def value(p: str, m: str) -> str:
        ref = f"{p}.m_{m}"
        return ref if catalog.metrics[m].parts else f"COALESCE({ref}, 0)"

    columns = [*dims, *spec.metrics]
    select = [f'keys.d_{d} AS "{d}"' for d in dims]
    select += [f'{value("cur", m)} AS "{m}"' for m in spec.metrics]
    if plan.previous:
        for m in spec.metrics:
            columns.append(f"{m}__previous")
            select.append(f'{value("prev", m)} AS "{m}__previous"')

    order = [f'"{o.field}" {o.direction.upper()} NULLS LAST' for o in spec.order_by]
    ordered = {o.field for o in spec.order_by}
    if not order and dims and TIME not in dims:
        order.append(f'"{spec.metrics[0]}" DESC NULLS LAST')
    # 补上维度排序，保证结果稳定。
    order += [f'"{d}" ASC' for d in dims if d not in ordered]

    sql = "WITH " + ",\n".join(ctes) + f"\nSELECT {', '.join(select)}\nFROM {joined}"
    keep_latest = TIME in dims and not spec.order_by
    if keep_latest:
        others = [f'"{d}"' for d in dims if d != TIME]
        inner = ", ".join([f'"{TIME}" DESC', *(f"{o} DESC" for o in others)])
        outer = ", ".join([f'"{TIME}" ASC', *(f"{o} ASC" for o in others)])
        sql = f"SELECT * FROM (\n{sql}\nORDER BY {inner}\nLIMIT :limit\n) latest\nORDER BY {outer}"
    else:
        if order:
            sql += "\nORDER BY " + ", ".join(order)
        sql += "\nLIMIT :limit"
    return Compiled(sql, params, tuple(columns), keep_latest)


def values_query(catalog: Catalog, dim: str, scope: Scope) -> Compiled:
    """列出当前权限范围内某维度的取值。"""

    definition = catalog.dimensions[dim]
    if dim == REGION:
        if scope.region is not None:
            return Compiled("SELECT name FROM biz.regions WHERE name = :v", {"v": scope.region})
        return Compiled("SELECT name FROM biz.regions ORDER BY name")
    if definition.needs_product:
        return Compiled(f"SELECT DISTINCT {definition.column} FROM biz.products p ORDER BY 1")
    raise QueryError("invalid_filter", f"{definition.name}没有可列出的取值")


def data_start_query(catalog: Catalog, scope: Scope) -> Compiled:
    """当前权限范围内最早有数据的日期。"""

    parts = []
    for key, source in catalog.sources.items():
        where = [source.where] if source.where else []
        if scope.region is not None:
            where.append("r.name = :v")
        joined = _from(catalog, key, {REGION} if scope.region is not None else set())
        sql = f"SELECT MIN(f.{source.date}) AS d FROM {joined}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        parts.append(sql)
    params = {"v": scope.region} if scope.region is not None else {}
    return Compiled(f"SELECT MIN(d) FROM ({' UNION ALL '.join(parts)}) s", params)
