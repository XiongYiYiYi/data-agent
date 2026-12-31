"""最低证据条件。规则见 docs/attribution-spec.md 第 5 节。"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from app.modules.analysis.decompose import RATIO_PARTS, Pair

Cause = Literal["stockout", "ad_cut", "quality_issue", "campaign_change"]
Direction = Literal["up", "down"]
Tool = Literal["inventory", "budget", "feedback", "campaigns"]

CAUSES: dict[Cause, str] = {
    "stockout": "缺货",
    "ad_cut": "投放削减",
    "quality_issue": "商品质量问题",
    "campaign_change": "活动变化",
}
UNKNOWN = "unknown"
CAUSE_NAMES: dict[str, str] = {**CAUSES, UNKNOWN: "原因未确认"}
TOOLS: dict[Tool, Cause] = {
    "inventory": "stockout",
    "budget": "ad_cut",
    "feedback": "quality_issue",
    "campaigns": "campaign_change",
}
TOOL_NAMES: dict[str, str] = {
    "inventory": "库存",
    "budget": "预算",
    "feedback": "质量反馈",
    "campaigns": "活动",
}
TOOL_OF: dict[str, Tool] = {c: t for t, c in TOOLS.items()}

ALLOWED: dict[str, set[tuple[str, str]]] = {
    "stockout": {("gmv", "down"), ("conversion_rate", "down")},
    "ad_cut": {("gmv", "down")},
    "quality_issue": {("gmv", "down"), ("refund_rate", "up")},
    "campaign_change": {(m, d) for m in ("gmv", "conversion_rate") for d in ("up", "down")},
}
MIN_SHARE = Fraction("0.3")

Facts = Mapping[str, Fraction | None]


def F(value: object) -> Fraction:
    return value if isinstance(value, Fraction) else Fraction(str(value))


def explains(cause: str, metric: str, direction: str) -> bool:
    return (metric, direction) in ALLOWED.get(cause, set())


def usable_tools(metric: str, direction: str) -> list[Tool]:
    return [t for t, c in TOOLS.items() if explains(c, metric, direction)]


def feedback_floor(days: int) -> int:
    return min(8, max(4, math.ceil(Fraction(8 * days, 7))))


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    passed: bool


def _at_least(value: Fraction | None, limit: str | Fraction) -> bool:
    return value is not None and value >= F(limit)


def _at_most(value: Fraction | None, limit: str) -> bool:
    return value is not None and value <= F(limit)


def judge(
    cause: str, metric: str, direction: str, days: int, facts: Facts, by_gmv: bool = False
) -> list[Check]:
    """逐条判定。by_gmv 表示转化率遇到商品级对象，对象变化改看 GMV。"""

    get = facts.get
    checks = [Check("explains", "该原因能解释本次指标和方向", explains(cause, metric, direction))]
    match cause:
        case "stockout":
            zero, base = get("zero_days"), get("base_zero_ratio")
            need = min(2, days)
            checks += [
                Check("zero_days", f"本期断货不少于 {need} 天", _at_least(zero, Fraction(need))),
                Check(
                    "zero_rise",
                    "断货天数占比比基期高至少 20 个百分点",
                    zero is not None and base is not None and _at_least(zero / days - base, "0.2"),
                ),
                Check("units_change", "销量下降至少 30%", _at_most(get("units_change"), "-0.3")),
            ]
        case "ad_cut":
            checks += [
                Check(
                    "budget_change",
                    "日均预算下降至少 20%",
                    _at_most(get("budget_change"), "-0.2"),
                ),
                Check(
                    "visitors_change",
                    "访客数下降至少 10%",
                    _at_most(get("visitors_change"), "-0.1"),
                ),
            ]
        case "quality_issue":
            count, base = get("feedback"), get("base_feedback")
            floor = feedback_floor(days)
            moved = get("object_change")
            checks += [
                Check("feedback", f"本期反馈不少于 {floor} 条", _at_least(count, Fraction(floor))),
                Check(
                    "feedback_rise",
                    "反馈数不少于基期的 3 倍",
                    count is not None and base is not None and count >= 3 * base,
                ),
                Check("object_change", "该商品 GMV 下降至少 20%", _at_most(moved, "-0.2"))
                if metric == "gmv"
                else Check(
                    "object_change",
                    "该商品退款率上升至少 5 个百分点",
                    _at_least(moved, "0.05"),
                ),
            ]
        case "campaign_change":
            sign = 1 if direction == "up" else -1
            word = "增加" if sign > 0 else "减少"
            verb = "上升" if sign > 0 else "下降"
            now, base, moved = get("coverage"), get("base_coverage"), get("object_change")
            gmv = metric == "gmv" or by_gmv
            checks += [
                Check(
                    "coverage",
                    f"活动覆盖率{word}至少 25 个百分点",
                    now is not None and base is not None and _at_least(sign * (now - base), "0.25"),
                ),
                Check(
                    "object_change",
                    f"对象 GMV {verb}至少 15%" if gmv else f"对象转化率{verb}至少 0.3 个百分点",
                    moved is not None and _at_least(sign * moved, "0.15" if gmv else "0.003"),
                ),
            ]
    checks.append(Check("share", "贡献占比不低于 30%", _at_least(get("share"), MIN_SHARE)))
    return checks


def supported(checks: list[Check]) -> bool:
    return all(c.passed for c in checks)


def relative(before: Fraction, after: Fraction) -> Fraction | None:
    return (after - before) / before if before else None


def _b(pair: Pair, key: str) -> Fraction:
    return Fraction(pair.b(key))


def _c(pair: Pair, key: str) -> Fraction:
    return Fraction(pair.c(key))


def change_of(metric: str, pair: Pair) -> Fraction | None:
    """GMV 等可加指标返回相对变化，比率返回差值。"""

    if metric not in RATIO_PARTS:
        return relative(_b(pair, metric), _c(pair, metric))
    num, den = RATIO_PARTS[metric]
    if not _b(pair, den) or not _c(pair, den):
        return None
    return _c(pair, num) / _c(pair, den) - _b(pair, num) / _b(pair, den)


def gmv_share(part: Fraction, whole: Fraction) -> Fraction | None:
    return part / whole if whole else None


def fallback_share(part: Fraction, whole: Fraction, direction: str) -> Fraction | None:
    sign = 1 if direction == "up" else -1
    return part / whole if sign * whole > 0 else None


def ratio_share(obj: tuple[Fraction, ...], scope: tuple[Fraction, ...]) -> Fraction | None:
    """对象的比率变化项占总变化的比例。参数为 (基期分子, 基期分母, 本期分子, 本期分母)。"""

    a0, b0, a1, b1 = obj
    n0, d0, n1, d1 = scope
    if not d0 or not d1:
        return None
    whole = n1 / d1 - n0 / d0
    if not whole:
        return None
    if not b0 or not b1:
        return Fraction(0)
    return (a1 / b1 - a0 / b0) * (b0 / d0 + b1 / d1) / 2 / whole


def _quad(metric: str, pair: Pair) -> tuple[Fraction, ...]:
    num, den = RATIO_PARTS[metric]
    return _b(pair, num), _b(pair, den), _c(pair, num), _c(pair, den)


def share_of(
    metric: str, direction: str, obj: Pair, scope: Pair, by_gmv: bool = False
) -> Fraction | None:
    part = _c(obj, "gmv") - _b(obj, "gmv")
    whole = _c(scope, "gmv") - _b(scope, "gmv")
    if metric == "gmv":
        return gmv_share(part, whole)
    if by_gmv:
        return fallback_share(part, whole, direction)
    return ratio_share(_quad(metric, obj), _quad(metric, scope))
