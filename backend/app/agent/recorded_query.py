"""执行语义查询，并把过程和结果写入执行日志。"""

from collections.abc import Mapping
from typing import Any

from app.modules.identity.catalog import Identity
from app.modules.runtime.runlog import RunRecorder
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import semantic_version
from app.modules.semantic.evidence import EvidenceQuery, EvidenceRows
from app.modules.semantic.query import QueryError, QuerySpec, ScopeError
from app.modules.semantic.service import QueryResult


async def recorded_query(
    queries: ScopedQueries,
    recorder: RunRecorder,
    identity: Identity,
    query: QuerySpec | Mapping[str, Any],
    name: str = "query",
) -> tuple[str, QueryResult]:
    """返回 (query_id, 结果)。结果先落库，失败时记录原因后原样抛出。"""

    if (identity.id, identity.scope) != (recorder.user_id, recorder.scope):
        raise ValueError("查询身份与执行记录不一致")
    raw = query.model_dump(mode="json") if isinstance(query, QuerySpec) else dict(query)
    async with recorder.step("query", name, query=raw) as step:
        try:
            result = await queries.run(identity, query)
        except QueryError as exc:
            step.status = "forbidden" if isinstance(exc, ScopeError) else "invalid"
            step.detail |= {"code": exc.code, "message": exc.message}
            failure = exc
        else:
            plan = result.plan
            spec = plan.spec.model_dump(mode="json") | {
                "time_range": plan.period.model_dump(mode="json"),
                "filters": [
                    {"dimension": d, "op": "in", "value": v} for d, v in plan.filters.items()
                ],
            }
            stored = {
                "columns": result.columns,
                "rows": result.rows,
                "truncated": result.truncated,
                "previous": plan.previous.model_dump(mode="json") if plan.previous else None,
            }
            query_id = await recorder.save_query(
                spec,
                result.sql,
                stored,
                result.data_as_of,
                recorder.config_version or semantic_version(),
            )
            step.detail |= {"query_id": query_id, "rows": len(result.rows)}
            return query_id, result
    raise failure


async def recorded_evidence(
    queries: ScopedQueries, recorder: RunRecorder, identity: Identity, query: EvidenceQuery
) -> tuple[str, EvidenceRows]:
    """执行固定取证查询并记录。"""

    if (identity.id, identity.scope) != (recorder.user_id, recorder.scope):
        raise ValueError("查询身份与执行记录不一致")
    async with recorder.step("query", "evidence_query", evidence=query.kind) as step:
        result = await queries.evidence(identity, query)
        stored = {"columns": result.columns, "rows": result.rows, "truncated": False}
        query_id = await recorder.save_query(
            result.spec(),
            result.sql,
            stored,
            result.data_as_of,
            recorder.config_version or semantic_version(),
        )
        step.detail |= {"query_id": query_id, "rows": len(result.rows)}
        return query_id, result
