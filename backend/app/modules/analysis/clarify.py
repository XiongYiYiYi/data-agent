"""澄清候选项的校验，以及把用户的选择填回查询。"""

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from app.modules.semantic.catalog import Catalog
from app.modules.semantic.compiler import Scope, plan_query
from app.modules.semantic.query import QueryError, ScopeError, parse_query

MAX_OPTIONS = 5
DEFAULT_OPTIONS = ("gmv", "paid_orders", "aov", "conversion_rate")


def fill(catalog: Catalog, draft: Mapping[str, Any], metric: str) -> dict[str, Any]:
    """把选定的指标填入澄清前已确定的查询条件。"""

    query = {**draft, "metrics": [metric]}
    if query.get("time_range") is None:
        query["time_range"] = {"preset": "last_7_days"}
    orders = draft.get("order_by")
    if isinstance(orders, list):
        # 按指标排序的条件改为按选定的指标排序。
        fixed: list[Any] = []
        for order in orders:
            if isinstance(order, dict) and str(order.get("field")) not in catalog.dimensions:
                order = {**order, "field": metric}
            if order not in fixed:
                fixed.append(order)
        query["order_by"] = fixed
    return query


def executable(catalog: Catalog, query: Mapping[str, Any], scope: Scope, today: date) -> bool:
    """查询能否直接执行。越权时抛出 ScopeError。"""

    try:
        plan_query(catalog, parse_query(query), scope, today)
    except ScopeError:
        raise
    except QueryError:
        return False
    return True


def compatible(catalog: Catalog, draft: Mapping[str, Any], metric: str) -> bool:
    if metric not in catalog.metrics:
        return False
    dims = draft.get("dimensions")
    filters = draft.get("filters")
    used = [*(dims if isinstance(dims, list) else [])]
    used += [
        f.get("dimension")
        for f in (filters if isinstance(filters, list) else [])
        if isinstance(f, dict)
    ]
    allowed = catalog.allowed_dimensions(metric)
    return all(d in allowed for d in used if isinstance(d, str) and d in catalog.dimensions)


def candidates(
    catalog: Catalog, draft: Mapping[str, Any], proposed: Iterable[str], recalled: Iterable[str]
) -> list[str]:
    """只保留存在且与已知条件相容的指标，不足两个时补上常用指标。"""

    chosen = [m for m in dict.fromkeys(proposed) if compatible(catalog, draft, m)]
    if len(chosen) < 2:
        for m in (*recalled, *DEFAULT_OPTIONS, *catalog.metrics):
            if len(chosen) >= len(DEFAULT_OPTIONS):
                break
            if m not in chosen and compatible(catalog, draft, m):
                chosen.append(m)
    return chosen[:MAX_OPTIONS]
