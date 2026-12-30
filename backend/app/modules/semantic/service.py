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
    data_start_query,
    plan_query,
    values_query,
)
from app.modules.semantic.evidence import (
    EvidenceQuery,
    EvidenceRows,
    compile_evidence,
    label_rows,
)
from app.modules.semantic.query import QueryError, QuerySpec, parse_query, today_of

Value = Decimal | int | None


@dataclass(frozen=True)
class QueryResult:
    plan: Plan
    columns: tuple[str, ...]
    rows: list[dict[str, Any]]
    truncated: bool
    sql: str
    data_as_of: date
    # 按指标截断时，被截掉的第一行与保留的最后一行同值。
    tied_at_cut: bool = False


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
            await conn.execute(text("SET LOCAL statement_timeout = '10s'"))
            result = await conn.execute(text(compiled.sql), compiled.params)
            return [tuple(row) for row in result]

    async def dimension_values(self, dim: str, scope: Scope) -> list[str]:
        definition = self.catalog.dimensions.get(dim)
        if definition is None:
            raise QueryError("unknown_dimension", f"没有维度 {dim}")
        if definition.values:
            return list(definition.values.values())
        return [row[0] for row in await self._fetch(values_query(self.catalog, dim, scope))]

    async def data_start(self, scope: Scope) -> date | None:
        (row,) = await self._fetch(data_start_query(self.catalog, scope))
        return row[0]

    def today(self) -> date:
        return today_of(self._clock)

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
        today = today_of(self._clock)
        plan = plan_query(self.catalog, spec, scope, today)
        await self._check_values(plan)

        compiled = compile_query(self.catalog, plan)
        fetched = await self._fetch(compiled)
        truncated = len(fetched) > spec.limit
        tied = False
        lead = spec.order_by[0].field if spec.order_by else None
        if not spec.order_by and spec.dimensions and TIME not in spec.dimensions:
            lead = spec.metrics[0]
        if truncated and lead in spec.metrics:
            at = compiled.columns.index(lead)
            tied = fetched[spec.limit][at] == fetched[spec.limit - 1][at]
        fetched = fetched[-spec.limit :] if compiled.keep_latest else fetched[: spec.limit]

        columns = [*spec.dimensions, *spec.metrics]
        if plan.previous:
            for m in spec.metrics:
                columns += [f"{m}__previous", f"{m}__change"]

        rows: list[dict[str, Any]] = []
        for raw in fetched:
            found = dict(zip(compiled.columns, raw, strict=True))
            for d in spec.dimensions:
                found[d] = self._label(d, found[d])
            if plan.previous:
                for m in spec.metrics:
                    unit = self.catalog.metrics[m].unit
                    found[f"{m}__change"] = change(found[m], found[f"{m}__previous"], unit)
            rows.append({c: found[c] for c in columns})
        as_of = today - timedelta(days=1)
        return QueryResult(plan, tuple(columns), rows, truncated, compiled.sql, as_of, tied)

    async def evidence(self, query: EvidenceQuery, scope: Scope) -> EvidenceRows:
        today = today_of(self._clock)
        compiled = compile_evidence(self.catalog, query, scope, today)
        return label_rows(self.catalog, query, compiled, await self._fetch(compiled), today)
