"""把查询结果整理成表格、口径说明和经过数字校验的结论。"""

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.modules.report.numbers import has_number, strip_known
from app.modules.runtime.runlog import clean_text
from app.modules.semantic.catalog import REGION, TIME, Catalog
from app.modules.semantic.query import DateRange
from app.modules.semantic.service import QueryResult

# 交给模型写结论的最大行数，完整结果在表格里。
MAX_PROMPT_ROWS = 15
MAX_TEXT = 600
EMPTY = "无数据"
_SLOT = re.compile(r"\{\{([^{}]+)\}\}")
_GRAIN = {"day": "", "week": "当周", "month": "当月"}


class CheckError(Exception):
    """结论没有通过数字校验。信息是固定文案，不回显模型写的内容。"""


def _round(value: Decimal, places: str = "0.01") -> str:
    return f"{value.quantize(Decimal(places), rounding=ROUND_HALF_UP):,}"


def period_text(period: DateRange) -> str:
    return str(period.start) if period.start == period.end else f"{period.start} 至 {period.end}"


def _split(column: str) -> tuple[str, str]:
    key, _, part = column.partition("__")
    return key, part


def column_label(catalog: Catalog, column: str) -> str:
    if column in catalog.dimensions:
        return catalog.dimensions[column].name
    key, part = _split(column)
    name = catalog.metrics[key].name
    return {"": name, "previous": f"上期{name}", "change": f"{name}环比"}[part]


def format_value(catalog: Catalog, result: QueryResult, column: str, value: Any) -> str:
    if value is None:
        return EMPTY
    if column == TIME:
        return f"{value}{_GRAIN[result.plan.spec.time_grain]}"
    if column in catalog.dimensions:
        return str(value)
    key, part = _split(column)
    metric = catalog.metrics[key]
    number = Decimal(value)
    if part == "change":
        unit = "个百分点" if metric.unit == "ratio" else "%"
        shown = _round(abs(number) * 100)
        if shown == "0.00":
            return "持平"
        return f"{'上升' if number > 0 else '下降'} {shown}{unit}"
    match metric.unit:
        case "ratio":
            return f"{_round(number * 100)}%"
        case "count":
            return f"{_round(number, '1')}{metric.unit_label}"
        case _:
            return f"{_round(number)}{metric.unit_label}"


def _filter_labels(catalog: Catalog, result: QueryResult) -> list[dict[str, Any]]:
    filters = []
    for dim, values in result.plan.filters.items():
        definition = catalog.dimensions[dim]
        labels = [(definition.values or {}).get(v, v) for v in values]
        filters.append({"dimension": dim, "name": definition.name, "values": labels})
    return filters


def _filter_text(catalog: Catalog, result: QueryResult) -> str:
    filters = sorted(_filter_labels(catalog, result), key=lambda f: f["dimension"] != REGION)
    labels = ["、".join(f["values"]) for f in filters]
    return " ".join(labels) or "全部区域"


def slots(catalog: Catalog, result: QueryResult) -> dict[str, str]:
    """结论可以引用的全部取值。"""

    plan = result.plan
    found = {"period": period_text(plan.period), "filters": _filter_text(catalog, result)}
    if plan.previous:
        found["previous_period"] = period_text(plan.previous)
    for i, row in enumerate(result.rows[:MAX_PROMPT_ROWS]):
        for column in result.columns:
            found[f"{i}.{column}"] = format_value(catalog, result, column, row[column])
    return found


def _known_names(catalog: Catalog, result: QueryResult) -> list[str]:
    names = [m.name for m in catalog.metrics.values()]
    for row in result.rows[:MAX_PROMPT_ROWS]:
        names += [str(row[d]) for d in result.plan.spec.dimensions if d != TIME]
    names += [v for f in _filter_labels(catalog, result) for v in f["values"]]
    return names


def render_conclusion(catalog: Catalog, result: QueryResult, draft: str) -> str:
    """校验模型草稿并用查询结果填入占位符。"""

    draft = draft.strip()
    if not draft or len(draft) > MAX_TEXT:
        raise CheckError("结论为空或过长")
    values = slots(catalog, result)
    used = _SLOT.findall(draft)
    if any(name not in values for name in used):
        raise CheckError("结论引用了查询结果中不存在的数据")
    if not any(_split(n.partition(".")[2])[0] in catalog.metrics for n in used):
        raise CheckError("结论没有引用任何指标数值")
    literal = _SLOT.sub("□", draft)
    if "{" in literal or "}" in literal:
        raise CheckError("结论中的占位符格式不正确")
    if has_number(strip_known(literal, _known_names(catalog, result))):
        raise CheckError("结论中出现了不是来自查询结果的数字")
    return clean_text(_SLOT.sub(lambda m: values[m.group(1)], draft))


def safe_text(text: str, fallback: str) -> str:
    """拒答、澄清等说明文字不得夹带数字，否则换成固定文案。"""

    text = text.strip()
    if not text or len(text) > 200 or has_number(text):
        return fallback
    return clean_text(text)


def coverage_notices(result: QueryResult, data_start: date | None) -> list[str]:
    """本期或对比期早于数据起点时给出提示。"""

    if data_start is None:
        return ["当前数据范围内还没有任何数据。"]
    notices = []
    for label, period in (("本期", result.plan.period), ("对比期", result.plan.previous)):
        if period is None or period.start >= data_start:
            continue
        extent = "整段都" if period.end < data_start else "有部分日期"
        notices.append(
            f"{label}（{period_text(period)}）{extent}早于数据起点 {data_start}，"
            "缺少数据的日期按 0 计算，结果仅供参考。"
        )
    return notices


def table(catalog: Catalog, result: QueryResult) -> dict[str, Any]:
    columns = []
    for column in result.columns:
        key, part = _split(column)
        metric = catalog.metrics.get(key)
        columns.append(
            {
                "key": column,
                "label": column_label(catalog, column),
                "unit": ("change" if part == "change" else metric.unit) if metric else None,
                "unitLabel": metric.unit_label if metric else None,
            }
        )
    return {
        "columns": columns,
        "rows": result.rows,
        "display": [
            {c: format_value(catalog, result, c, row[c]) for c in result.columns}
            for row in result.rows
        ],
        "truncated": result.truncated,
    }


def basis(catalog: Catalog, result: QueryResult) -> tuple[str, dict[str, Any]]:
    """口径说明：指标定义、时间范围、筛选条件和权限范围。"""

    plan = result.plan
    metrics = [
        {
            "key": k,
            "name": catalog.metrics[k].name,
            "description": catalog.metrics[k].description,
            "formula": catalog.formula(k),
        }
        for k in plan.spec.metrics
    ]
    filters = _filter_labels(catalog, result)
    scope = f"仅{plan.scope.region}" if plan.scope.region else "全部区域"

    lines = [f"{m['name']}：{m['description']}" for m in metrics]
    lines.append(f"时间范围：{period_text(plan.period)}")
    if plan.previous:
        lines.append(f"对比期：{period_text(plan.previous)}")
    if filters:
        lines.append("筛选：" + "；".join(f"{f['name']}={'、'.join(f['values'])}" for f in filters))
    lines.append(f"数据权限：{scope}。数据截至 {result.data_as_of}。")
    detail = {
        "metrics": metrics,
        "period": plan.period.model_dump(mode="json"),
        "previousPeriod": plan.previous.model_dump(mode="json") if plan.previous else None,
        "filters": filters,
        "scope": scope,
        "dataAsOf": result.data_as_of.isoformat(),
    }
    return "\n".join(lines), detail
