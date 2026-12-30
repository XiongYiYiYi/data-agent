"""把归因结果整理成文字和可交付的结构。数字全部由代码填入。"""

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.modules.analysis.attribution import WEEKDAYS, Analysis, Dataset
from app.modules.analysis.baseline import BASE_DAYS, MIN_SAMPLES
from app.modules.analysis.decompose import Breakdown, Factor
from app.modules.analysis.evidence import CAUSE_NAMES, TOOL_NAMES
from app.modules.analysis.gather import Evidence
from app.modules.report.answer import CheckError, _round, period_text
from app.modules.report.numbers import has_number
from app.modules.runtime.runlog import clean_text
from app.modules.semantic.catalog import REGION, Catalog
from app.modules.semantic.query import DateRange

BASELINE_NOTE = "取本期前 28 天，按星期几对齐求日均后累加，与问数的环比不同"
MAX_REASON = 160
_WORDS = re.compile(
    "归零|清零|零库存|零销量|零成交|零销售|零星|两者|二者|双方|两方面|一方面|一并|一同|一贯"
    "|一度|一时间|一系列|一来|二来|三者|多方|单一"
)
RATE_NAMES = {"conversion_rate": "转化率", "refund_rate": "退款率"}
_SLOT = re.compile(r"\{([a-z_]+)\}")
_FACTOR_UNITS = {
    "visitors": "人",
    "units_sold": "件",
    "conversion_rate": "%",
    "aov": "元",
    "unit_price": "元",
}


def _d(v: float | Decimal) -> Decimal:
    return Decimal(str(v))


def money(v: float | Decimal) -> str:
    return f"{_round(_d(v))}元"


def pct(v: float | Decimal) -> str:
    return f"{_round(_d(v) * 100)}%"


def count(v: float | Decimal, unit: str) -> str:
    return f"{_round(_d(v), '1')}{unit}"


def moved(v: float | Decimal, unit: str = "%") -> str:
    shown = _round(abs(_d(v)) * 100)
    if shown == "0.00":
        return "持平"
    return f"{'上升' if v > 0 else '下降'} {shown}{unit}"


def show(metric: str, v: float | Decimal | None) -> str:
    if v is None:
        return "无数据"
    return money(v) if metric == "gmv" else pct(v)


def delta(metric: str, v: float | Decimal) -> str:
    sign = "+" if v > 0 else "-" if v < 0 else ""
    if metric == "gmv":
        return sign + money(abs(_d(v)))
    return f"{sign}{_round(abs(_d(v)) * 100)} 个百分点"


def change_text(metric: str, before: float | Decimal, after: float | Decimal) -> str:
    b, a = _d(before), _d(after)
    if metric != "gmv":
        return moved(a - b, " 个百分点")
    if not b:
        return "持平" if not a else f"增加 {money(a)}"
    return moved((a - b) / b)


def scope_of(data: Dataset) -> str:
    f = data.request.filters
    region = f.get(REGION) or data.source.own_region or "全部区域"
    return " ".join([region, *(f[d] for d in ("channel", "category", "product") if d in f)])


def _spans(days: tuple[date, ...]) -> str:
    spans: list[list[date]] = []
    for d in sorted(days):
        if spans and spans[-1][1] + timedelta(days=1) == d:
            spans[-1][1] = d
        else:
            spans.append([d, d])
    return "、".join(period_text(DateRange(start=a, end=b)) for a, b in spans)


def attr_basis(catalog: Catalog, data: Dataset, today: date) -> tuple[str, dict[str, Any]]:
    """口径、本期、基期和范围。字段与问数的口径说明兼容。"""

    req = data.request
    m = catalog.metrics[req.metric]
    window = DateRange(
        start=req.period.start - timedelta(days=BASE_DAYS),
        end=req.period.start - timedelta(days=1),
    )
    own = data.source.own_region
    chosen = {**({REGION: own} if own else {}), **req.filters}
    filters = [
        {"dimension": d, "name": catalog.dimensions[d].name, "values": [v]}
        for d, v in chosen.items()
    ]
    scope = f"仅{own}" if own else "全部区域"
    excluded = {r: _spans(b.excluded) for r, b in data.baselines.items() if b.excluded}
    note = BASELINE_NOTE
    if excluded:
        note += "；已剔除已知异常日（" + "；".join(f"{r} {s}" for r, s in excluded.items()) + "）"
    as_of = today - timedelta(days=1)
    lines = [
        f"{m.name}：{m.description}",
        f"本期：{period_text(req.period)}",
        f"基期：{period_text(window)}（{note}）",
        f"范围：{scope_of(data)}",
        f"数据权限：{scope}。数据截至 {as_of}。",
    ]
    detail = {
        "metrics": [
            {
                "key": req.metric,
                "name": m.name,
                "description": m.description,
                "formula": catalog.formula(req.metric),
            }
        ],
        "period": req.period.model_dump(mode="json"),
        "previousPeriod": None,
        "filters": filters,
        "scope": scope,
        "dataAsOf": as_of.isoformat(),
        "baseline": {
            **window.model_dump(mode="json"),
            "note": note,
            "excluded": {
                r: [d.isoformat() for d in b.excluded]
                for r, b in data.baselines.items()
                if b.excluded
            },
            "minSamples": MIN_SAMPLES,
            # 跨区域时取样本最少的区域。
            "samples": [
                {
                    "day": f"周{WEEKDAYS[w]}",
                    "count": min(b.counts[w] for b in data.baselines.values()),
                }
                for w in next(iter(data.baselines.values())).counts
            ]
            if data.baselines
            else [],
        },
    }
    return "\n".join(lines), detail


def headline(catalog: Catalog, data: Dataset, result: Analysis) -> str:
    req = data.request
    return (
        f"{scope_of(data)} {period_text(req.period)} 的{catalog.metrics[req.metric].name}"
        f"为 {show(req.metric, result.after)}，基期 {show(req.metric, result.before)}，"
        f"{change_text(req.metric, result.before, result.after)}。"
    )


def _factor_value(f: Factor, v: float | None) -> str:
    unit = _FACTOR_UNITS.get(f.key)
    if unit is None:
        return ""
    if v is None:
        return "无数据"
    return pct(v) if unit == "%" else money(v) if unit == "元" else count(v, unit)


def breakdown_view(catalog: Catalog, b: Breakdown) -> dict[str, Any]:
    return {
        "metric": b.metric,
        "before": b.before,
        "after": b.after,
        "change": b.change,
        "method": b.method,
        "zero": b.zero,
        "main": b.main,
        "factors": [
            {
                "key": f.key,
                "name": f.name,
                "value": f.value,
                "before": _factor_value(f, f.before),
                "after": _factor_value(f, f.after),
            }
            for f in b.factors
        ],
        "dims": [
            {
                "key": s.dimension,
                "name": catalog.dimensions[s.dimension].name,
                "unallocated": s.unallocated,
                "rows": [
                    {
                        "name": r.name,
                        "before": r.before,
                        "after": r.after,
                        "value": r.value,
                        "mix": r.mix,
                        "rate": r.rate,
                    }
                    for r in s.rows
                ],
            }
            for s in b.dimensions
        ],
    }


def breakdown_table(catalog: Catalog, b: Breakdown) -> dict[str, Any]:
    """供现有工作台展示的拆解表。"""

    m = catalog.metrics[b.metric]
    prev, diff = f"{b.metric}__previous", f"{b.metric}__change"
    items: list[tuple[str, float | None, float | None, float]] = [
        ("合计", b.before, b.after, b.change)
    ]
    items += [(f"因子：{f.name}", None, None, f.value) for f in b.factors]
    for s in b.dimensions:
        label = catalog.dimensions[s.dimension].name
        items += [(f"{label}：{r.name}", r.before, r.after, r.value) for r in s.rows[:5]]

    def col(key: str, label: str, unit: str | None) -> dict[str, Any]:
        return {
            "key": key,
            "label": label,
            "unit": unit,
            "unitLabel": m.unit_label if unit else None,
        }

    return {
        "columns": [
            col("item", "拆解项", None),
            col(prev, "基期", m.unit),
            col(b.metric, "本期", m.unit),
            col(diff, "变化贡献", "change"),
        ],
        "rows": [{"item": n, prev: x, b.metric: y, diff: v} for n, x, y, v in items],
        "display": [
            {
                "item": n,
                prev: "—" if x is None else show(b.metric, x),
                b.metric: "—" if y is None else show(b.metric, y),
                diff: delta(b.metric, v),
            }
            for n, x, y, v in items
        ],
        "truncated": False,
        "chart": None,
    }


def breakdown_text(catalog: Catalog, b: Breakdown, top: int = 3) -> str:
    """交给模型阅读的拆解摘要。"""

    lines = [f"拆解方法：{b.method}"]
    if b.zero:
        lines.append("有因子为零，总变化全部记在首个因子上。")
    for f in b.factors:
        span = (
            f"（{_factor_value(f, f.before)} → {_factor_value(f, f.after)}）"
            if f.key in _FACTOR_UNITS
            else ""
        )
        lines.append(f"- {f.name}：{delta(b.metric, f.value)}{span}")
    for s in b.dimensions:
        rows = "；".join(f"{r.name} {delta(b.metric, r.value)}" for r in s.rows[:top])
        lines.append(f"按{catalog.dimensions[s.dimension].name}：{rows}")
    return "\n".join(lines)


def _num(e: Evidence, key: str) -> float | None:
    v = e.facts.get(key)
    return None if v is None else float(v)


def evidence_slots(e: Evidence, metric: str, days: int) -> dict[str, str]:
    """一条证据里可被引用的事实。"""

    s = e.shown
    slots: dict[str, str] = {"target": e.target}

    def put(name: str, key: str, fmt: Any) -> None:
        v = _num(e, key)
        if v is not None:
            slots[name] = fmt(v)

    looked = "gmv" if e.by_gmv else metric
    unit = "%" if looked == "gmv" else " 个百分点"
    match e.cause:
        case "stockout":
            put("zero_days", "zero_days", lambda v: f"{int(v)} 天")
            put("base_zero_ratio", "base_zero_ratio", pct)
            put("units_change", "units_change", moved)
        case "ad_cut":
            put("budget_change", "budget_change", moved)
            put("visitors_change", "visitors_change", moved)
            if s.get("budget_before") is not None and s.get("budget_after") is not None:
                slots["budget"] = (
                    f"从 {money(s['budget_before'] or 0)} 变为 {money(s['budget_after'] or 0)}"
                )
        case "quality_issue":
            put("feedback", "feedback", lambda v: f"{int(v)} 条")
            put("base_feedback", "base_feedback", lambda v: f"{_round(_d(v), '0.1')} 条")
            put("object_change", "object_change", lambda v: moved(v, unit))
            if e.issues:
                slots["issue"] = e.issues[0][0]
        case "campaign_change":
            put("base_coverage", "base_coverage", pct)
            put("coverage", "coverage", pct)
            put("object_change", "object_change", lambda v: moved(v, unit))
    put("share", "share", pct)
    return slots


def evidence_text(e: Evidence, metric: str, days: int) -> str:
    s = evidence_slots(e, metric, days)
    looked = "GMV" if e.by_gmv or metric == "gmv" else RATE_NAMES[metric]

    def g(key: str) -> str:
        return s.get(key, "无法比较")

    obj = f"{looked}{g('object_change')}"
    match e.cause:
        case "stockout":
            text = f"本期 {days} 天中有 {g('zero_days')}断货，基期断货占比 {g('base_zero_ratio')}，"
            text += f"销量{g('units_change')}"
        case "ad_cut":
            text = f"日均预算{g('budget')}，{g('budget_change')}，访客数{g('visitors_change')}"
        case "quality_issue":
            text = f"本期质量反馈 {g('feedback')}，基期约 {g('base_feedback')}，{obj}"
            if "issue" in s:
                text += f"，主要问题为{s['issue']}"
        case _:
            text = f"活动覆盖率从 {g('base_coverage')} 变为 {g('coverage')}，{obj}"
    basis = "（按 GMV 计）" if e.by_gmv else ""
    share = f"贡献占比 {s['share']}{basis}" if "share" in s else "贡献占比无法计算"
    return f"{text}；{share}。"


TOOL_TABLES = {
    "inventory": "biz.inventory_daily",
    "budget": "biz.ad_budgets",
    "feedback": "biz.quality_feedback",
    "campaigns": "biz.campaigns",
}


def _facts(e: Evidence, metric: str, days: int) -> list[list[str]]:
    """依据面板里逐项列出的事实。"""

    s = evidence_slots(e, metric, days)
    looked = "gmv" if e.by_gmv else metric
    name = "GMV" if looked == "gmv" else RATE_NAMES[metric]

    def pair(a: str, b: str, fmt: Any) -> str:
        x, y = e.shown.get(a), e.shown.get(b)
        return " → ".join("无数据" if v is None else fmt(v) for v in (x, y))

    def get(key: str) -> str:
        return s.get(key, "无法比较")

    obj = [f"对象{name}", pair("before", "after", lambda v: show(looked, v))]
    match e.cause:
        case "stockout":
            rows = [
                ["本期断货", f"{get('zero_days')} / {days} 天"],
                ["基期断货占比", get("base_zero_ratio")],
                ["销量", pair("units_before", "units_after", lambda v: count(v, "件"))],
                ["销量变化", get("units_change")],
            ]
        case "ad_cut":
            rows = [
                ["日均预算", pair("budget_before", "budget_after", money)],
                ["预算变化", get("budget_change")],
                ["访客数", pair("visitors_before", "visitors_after", lambda v: count(v, "人"))],
                ["访客变化", get("visitors_change")],
            ]
        case "quality_issue":
            rows = [
                ["本期反馈", get("feedback")],
                ["基期反馈", get("base_feedback")],
                obj,
                [f"{name}变化", get("object_change")],
            ]
            if e.issues:
                rows.append(["主要问题", "、".join(f"{i} {n} 条" for i, n in e.issues[:3])])
        case _:
            rows = [
                ["活动覆盖率", f"{get('base_coverage')} → {get('coverage')}"],
                obj,
                [f"{name}变化", get("object_change")],
            ]
    share = get("share") + ("（按 GMV 计）" if e.by_gmv and "share" in s else "")
    return [*rows, ["贡献占比", share]]


def evidence_view(e: Evidence, metric: str, days: int) -> dict[str, Any]:
    return {
        "id": e.id,
        "cause": e.cause,
        "causeName": CAUSE_NAMES[e.cause],
        "tool": e.tool,
        "toolName": TOOL_NAMES[e.tool],
        "target": e.target,
        "scope": e.scope,
        "text": evidence_text(e, metric, days),
        "passed": e.passed,
        "share": e.share,
        "byGmv": e.by_gmv,
        "facts": {k: _num(e, k) for k in e.facts},
        "checks": [{"key": c.key, "label": c.label, "passed": c.passed} for c in e.checks],
        "queryIds": e.query_ids,
        "details": _facts(e, metric, days),
        "table": TOOL_TABLES[e.tool],
    }


def fill_reason(template: str, slots: dict[str, str]) -> str:
    """把占位符换成证据里的事实。模型自己写的文字不能带数字。"""

    text = clean_text(" ".join(template.split()))
    if not text or len(text) > MAX_REASON:
        raise CheckError("推理说明为空或过长")
    names = _SLOT.findall(text)
    if any(n not in slots for n in names):
        raise CheckError("推理说明引用了证据中不存在的事实")
    bare = _SLOT.sub("□", text)
    if has_number(_WORDS.sub("□", bare)) or "{" in bare or "}" in bare:
        raise CheckError("推理说明中出现了未经查询的数字")
    return _SLOT.sub(lambda m: slots[m.group(1)], text)


_LEAD_MOVE = re.compile(r"(上升|上涨|增长|增加|提升|下降|下跌|减少|降低|下滑|降|涨|升|跌)了?\s*$")
_CLAUSE = re.compile(r"[，。；,;、]")


def slot_labels(e: Evidence, metric: str) -> dict[str, tuple[str, ...]]:
    """每个变化类事实所属的指标，第一个用于展示。"""

    looked = "gmv" if e.by_gmv else metric
    names = {
        "gmv": ("GMV", "销售额", "成交额", "成交金额"),
        "conversion_rate": ("转化率", "转化"),
        "refund_rate": ("退款率", "退款"),
    }
    return {
        "units_change": ("销量", "销售量"),
        "budget_change": ("日均预算", "预算", "投放", "投入"),
        "visitors_change": ("访客数", "访客", "流量"),
        "object_change": names[looked],
    }


def reason_slots(e: Evidence, metric: str, days: int) -> dict[str, str]:
    """推理说明可引用的事实。按 GMV 替代计算的占比带上口径。"""

    slots = evidence_slots(e, metric, days)
    if e.by_gmv and "share" in slots:
        slots["share"] += "（按 GMV 计）"
    return slots


def label_reason(template: str, labels: dict[str, tuple[str, ...]]) -> str:
    """保证变化数值前有所属指标，并拒绝与占位符冲突的方向词。"""

    out, pos = "", 0
    for m in _SLOT.finditer(template):
        out += template[pos : m.start()]
        pos = m.end()
        names = labels.get(m.group(1))
        if names:
            if _LEAD_MOVE.search(out):
                raise CheckError(f"{{{m.group(1)}}} 已包含方向词，前面不要再写升降")
            clause = _CLAUSE.split(out)[-1].upper()
            if not any(n.upper() in clause for n in names):
                out += names[0]
        out += m.group(0)
    return out + template[pos:]


def plain_note(text: str, fallback: str) -> str:
    """假设说明等辅助文字，不合规时换成固定文案。"""

    text = " ".join(text.split())
    if not text or len(text) > 80 or has_number(_WORDS.sub("□", text)):
        return fallback
    return clean_text(text)
