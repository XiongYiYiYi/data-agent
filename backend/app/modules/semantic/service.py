"""执行语义查询，合并对比期结果。"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock
from app.modules.semantic.catalog import TIME, Catalog, load_catalog
from app.modules.semantic.compiler import (
    Compiled,
    Plan,
    Scope,
    compile_query,
    plan_query,
    values_query,
)
from app.modules.semantic.query import DateRange, QueryError, QuerySpec, parse_query, today_of

Value = Decimal | int | None


@dataclass(frozen=True)
class QueryResult:
    plan: Plan
    columns: tuple[str, ...]
    rows: list[dict[str, Any]]
    truncated: bool
    sql: list[str]


def _bucket(day: date, grain: str) -> date:
    if grain == "week":
        return day - timedelta(days=day.weekday())
    if grain == "month":
        return day.replace(day=1)
    return day


def _bucket_index(day: date, period: DateRange, grain: str) -> int:
    """对比期按第几个时间桶与本期对齐。"""

    first = _bucket(period.start, grain)
    if grain == "month":
        return (day.year - first.year) * 12 + day.month - first.month
    return (day - first).days // (7 if grain == "week" else 1)


def change(current: Value, previous: Value, unit: str) -> Decimal | None:
    """比率指标返回差值，其余返回相对变化。"""

    if current is None or previous is None:
        return None
    cur, prev = Decimal(current), Decimal(previous)
    if unit == "ratio":
        return cur - prev
    return (cur - prev) / prev if prev else None


class SemanticService:
    """engine 应由调用方按身份提供，scope 决定查询前的权限校验。"""

    def __init__(self, engine: AsyncEngine, clock: Clock, catalog: Catalog | None = None) -> None:
        self._engine = engine
        self._clock = clock
        self.catalog = catalog or load_catalog()

    async def _fetch(self, compiled: Compiled) -> list[tuple[Any, ...]]:
        async with self._engine.connect() as conn:
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            result = await conn.execute(text(compiled.sql), compiled.params)
            return [tuple(row) for row in result]

    async def dimension_values(self, dim: str, scope: Scope) -> list[str]:
        definition = self.catalog.dimensions.get(dim)
        if definition is None:
            raise QueryError("unknown_dimension", f"没有维度 {dim}")
        if definition.values:
            return list(definition.values.values())
        return [row[0] for row in await self._fetch(values_query(self.catalog, dim, scope))]

    async def _check_values(self, plan: Plan) -> None:
        for dim, values in plan.filters.items():
            definition = self.catalog.dimensions[dim]
            if definition.values:
                continue
            known = await self.dimension_values(dim, plan.scope)
            unknown = [v for v in values if v not in known]
            if unknown:
                sample = "、".join(known[:20]) + ("等" if len(known) > 20 else "")
                raise QueryError(
                    "unknown_value",
                    f"{definition.name}没有取值 {'、'.join(unknown)}，可选：{sample or '无'}",
                )

    def _label(self, dim: str, value: Any) -> Any:
        mapping = self.catalog.dimensions[dim].values
        return mapping.get(value, value) if mapping else value

    async def run(self, query: QuerySpec | Mapping[str, Any], scope: Scope) -> QueryResult:
        spec = query if isinstance(query, QuerySpec) else parse_query(query)
        plan = plan_query(self.catalog, spec, scope, today_of(self._clock))
        await self._check_values(plan)

        current = compile_query(self.catalog, plan, plan.period)
        fetched = await self._fetch(current)
        truncated = len(fetched) > spec.limit
        fetched = fetched[: spec.limit]
        width = len(spec.dimensions)
        sql = [current.sql]
        columns = list(current.columns)

        before: dict[tuple[Any, ...], tuple[Any, ...]] = {}

        def key(row: tuple[Any, ...], period: DateRange) -> tuple[Any, ...]:
            return tuple(
                _bucket_index(row[i], period, spec.time_grain) if d == TIME else row[i]
                for i, d in enumerate(spec.dimensions)
            )

        if plan.previous:
            prior = compile_query(self.catalog, plan, plan.previous, unlimited=True)
            sql.append(prior.sql)
            before = {key(r, plan.previous): r[width:] for r in await self._fetch(prior)}
            for m in spec.metrics:
                columns += [f"{m}__previous", f"{m}__change"]

        rows: list[dict[str, Any]] = []
        for raw in fetched:
            row = {d: self._label(d, raw[i]) for i, d in enumerate(spec.dimensions)}
            row.update(zip(spec.metrics, raw[width:], strict=True))
            if plan.previous:
                prev = before.get(key(raw, plan.period))
                for i, m in enumerate(spec.metrics):
                    # 对比期没有该分组时，加总指标记 0，比率指标为空。
                    missing = None if self.catalog.metrics[m].parts else 0
                    row[f"{m}__previous"] = prev[i] if prev else missing
                    row[f"{m}__change"] = change(
                        row[m], row[f"{m}__previous"], self.catalog.metrics[m].unit
                    )
            rows.append(row)
        return QueryResult(plan, tuple(columns), rows, truncated, sql)
