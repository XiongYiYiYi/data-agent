"""归因取证用的固定只读查询。不开放为问数指标，也不读取成本。"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from app.modules.semantic.catalog import Catalog
from app.modules.semantic.compiler import Compiled, Scope
from app.modules.semantic.query import DateRange, QueryError, ScopeError

EvidenceKind = Literal["inventory", "budget", "feedback", "feedback_text", "campaigns"]
MAX_EVIDENCE_ROWS = 20000
MAX_EVIDENCE_DAYS = 60
TEXT_LIMIT = 60

_FROM = "JOIN biz.regions r ON r.region_id = f.region_id"
_PRODUCT = "JOIN biz.v_products p ON p.product_id = f.product_id"


@dataclass(frozen=True)
class EvidenceQuery:
    kind: EvidenceKind
    span: DateRange
    # 区域展示名。
    regions: tuple[str, ...]
    # 维度 → 展示名，只接受 channel、category、product。
    filters: Mapping[str, str]


@dataclass(frozen=True)
class EvidenceRows:
    query: EvidenceQuery
    columns: tuple[str, ...]
    rows: list[dict[str, Any]]
    sql: str
    data_as_of: date

    def spec(self) -> dict[str, Any]:
        q = self.query
        return {
            "evidence": q.kind,
            "metrics": [],
            "dimensions": [],
            "filters": [
                {"dimension": "region", "op": "in", "value": list(q.regions)},
                *({"dimension": d, "op": "in", "value": [v]} for d, v in q.filters.items()),
            ],
            "time_range": q.span.model_dump(mode="json"),
        }


def compile_evidence(catalog: Catalog, query: EvidenceQuery, scope: Scope, today: date) -> Compiled:
    regions = list(query.regions)
    if scope.region is not None:
        if any(r != scope.region for r in regions):
            raise ScopeError("out_of_scope", f"当前账号只能查看{scope.region}的数据")
        regions = [scope.region]
    if not regions:
        raise QueryError("invalid_filter", "取证需要指定区域")
    span = query.span
    if not 1 <= span.days <= MAX_EVIDENCE_DAYS or span.end >= today:
        raise QueryError("invalid_range", "取证时间范围不合法")
    if set(query.filters) - {"channel", "category", "product"}:
        raise QueryError("invalid_filter", "取证不支持该筛选")

    product = str(catalog.dimensions["product"].column)
    labels = catalog.dimensions["channel"].values or {}
    codes = {label: code for code, label in labels.items()}
    params: dict[str, Any] = {"regions": regions, "start": span.start, "end": span.end}
    where = ["r.name = ANY(:regions)"]
    channel = query.filters.get("channel")
    if channel is not None:
        if channel not in codes:
            raise QueryError("unknown_value", f"渠道没有取值 {channel}")
        params["channel"] = codes[channel]
    for dim in ("category", "product"):
        if dim in query.filters:
            params[dim] = query.filters[dim]

    def by_product() -> None:
        for dim in ("category", "product"):
            if dim in params:
                where.append(f"{catalog.dimensions[dim].column} = :{dim}")

    order = "1, 2, 3"
    match query.kind:
        case "inventory":
            columns = ("region", "product", "day")
            select = f"r.name, {product}, f.stat_date"
            source = f"biz.inventory_daily f {_FROM} {_PRODUCT}"
            where += ["f.stat_date BETWEEN :start AND :end", "f.on_hand_qty = 0"]
            by_product()
        case "budget":
            columns = ("region", "channel", "day", "budget")
            select = "r.name, f.channel, f.effective_from, f.daily_budget"
            source = f"biz.ad_budgets f {_FROM}"
            params.pop("start")
            where.append("f.effective_from <= :end")
            if channel is not None:
                where.append("f.channel = :channel")
        case "feedback":
            columns = ("region", "product", "day", "count")
            select = f"r.name, {product}, f.feedback_date, COUNT(*)"
            source = f"biz.quality_feedback f {_FROM} {_PRODUCT}"
            where.append("f.feedback_date BETWEEN :start AND :end")
            by_product()
            order = "GROUP"
        case "feedback_text":
            columns = ("issue", "content", "count")
            select = f"f.issue_type, LEFT(f.content, {TEXT_LIMIT}), COUNT(*)"
            source = f"biz.quality_feedback f {_FROM} {_PRODUCT}"
            where.append("f.feedback_date BETWEEN :start AND :end")
            by_product()
            order = "TEXT"
        case "campaigns":
            columns = ("group", "region", "name", "start", "end", "channel", "category", "product")
            select = (
                "f.campaign_group, r.name, f.name, f.start_date, f.end_date, f.channel,"
                f" f.category, CASE WHEN p.product_id IS NULL THEN NULL ELSE {product} END"
            )
            source = f"biz.campaigns f {_FROM} LEFT {_PRODUCT}"
            where += ["f.start_date <= :end", "f.end_date >= :start"]
            if channel is not None:
                where.append("(f.channel IS NULL OR f.channel = :channel)")
            if "category" in params:
                where += [
                    "(f.category IS NULL OR f.category = :category)",
                    "(f.product_id IS NULL OR p.category = :category)",
                ]
            if "product" in params:
                where += [
                    f"(f.product_id IS NULL OR {product} = :product)",
                    "(f.category IS NULL OR f.category IN (SELECT p.category"
                    f" FROM biz.v_products p WHERE {product} = :product))",
                ]
        case _:
            raise QueryError("invalid_query", "未知的取证查询")

    used = {k: v for k, v in params.items() if f":{k}" in " ".join(where)}
    sql = f"SELECT {select}\nFROM {source}\nWHERE " + "\n  AND ".join(where)
    match order:
        case "GROUP":
            sql += "\nGROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
        case "TEXT":
            sql += "\nGROUP BY 1, 2 ORDER BY 3 DESC, 1, 2 LIMIT 3"
        case _:
            sql += f"\nORDER BY {order}"
    if order != "TEXT":
        sql += "\nLIMIT :limit"
        used["limit"] = MAX_EVIDENCE_ROWS + 1
    return Compiled(sql, used, columns)


def label_rows(
    catalog: Catalog,
    query: EvidenceQuery,
    compiled: Compiled,
    fetched: list[tuple[Any, ...]],
    today: date,
) -> EvidenceRows:
    if len(fetched) > MAX_EVIDENCE_ROWS:
        raise QueryError("truncated", "取证数据过多")
    labels = catalog.dimensions["channel"].values or {}
    rows = [dict(zip(compiled.columns, raw, strict=True)) for raw in fetched]
    for row in rows:
        if row.get("channel") is not None:
            row["channel"] = labels.get(row["channel"], row["channel"])
    return EvidenceRows(query, compiled.columns, rows, compiled.sql, today - timedelta(days=1))
