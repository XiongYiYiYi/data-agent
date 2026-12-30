"""由代码决定图表类型和追问建议。"""

from typing import Any

from app.modules.semantic.catalog import REGION, TIME, Catalog
from app.modules.semantic.service import QueryResult

MAX_BARS = 20
MAX_SUGGESTIONS = 3
_GRAIN = {"day": "每日", "week": "每周", "month": "每月"}
_NEXT_METRIC = {"gmv": "paid_orders", "paid_orders": "aov", "visitors": "conversion_rate"}


def chart(catalog: Catalog, result: QueryResult) -> dict[str, Any] | None:
    """按时间拆分用折线，按单个维度对比用柱状，其余只给表格。"""

    spec = result.plan.spec
    if len(spec.dimensions) != 1 or len(result.rows) < 2:
        return None
    (dim,) = spec.dimensions
    series = [m for m in spec.metrics if any(r[m] is not None for r in result.rows)]
    if not series:
        return None
    if dim == TIME:
        kind, title = "line", f"{_GRAIN[spec.time_grain]}趋势"
    elif len(result.rows) <= MAX_BARS:
        kind, title = "bar", f"按{catalog.dimensions[dim].name}对比"
    else:
        return None
    return {
        "type": kind,
        "title": title,
        "x": dim,
        "series": series,
        "compare": result.plan.previous is not None,
    }


def suggestions(catalog: Catalog, result: QueryResult) -> list[str]:
    """在本次查询基础上可以继续问的问题。"""

    plan, spec = result.plan, result.plan.spec
    allowed = [
        d
        for d in catalog.dimensions
        if all(d in catalog.allowed_dimensions(m) for m in spec.metrics)
        and not (d == REGION and plan.scope.region)
        and len(plan.filters.get(d, [])) != 1
    ]
    found = []
    if TIME in spec.dimensions or not spec.dimensions:
        for d in ("channel", "category", REGION):
            if d in allowed:
                found.append(f"按{catalog.dimensions[d].name}拆开看")
                break
    if TIME not in spec.dimensions and plan.period.days > 1:
        found.append("看看每天的趋势")
    if plan.previous is None:
        found.append("和上期比怎么样")
    other = _NEXT_METRIC.get(spec.metrics[0], "gmv")
    used = {*spec.dimensions, *plan.filters}
    if other not in spec.metrics and used <= set(catalog.allowed_dimensions(other)):
        found.append(f"换成{catalog.metrics[other].name}呢")
    if plan.period.days < 30:
        found.append("换成近30天呢")
    return found[:MAX_SUGGESTIONS]
