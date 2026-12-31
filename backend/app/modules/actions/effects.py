"""效果验证的固定算法：挑选对照、双重差分和判定。见 docs/action-spec.md 第 5 节。"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from typing import Literal

from app.modules.actions.rules import ActionRule
from app.modules.analysis.baseline import BASE_DAYS, Baseline, Series

Verdict = Literal["effective", "ineffective", "inconclusive"]
Reason = Literal["small_sample", "no_baseline", "no_control"]

VERDICT_NAMES: dict[str, str] = {
    "effective": "有效",
    "ineffective": "无效",
    "inconclusive": "无法判断",
}
COUNT_GOAL = Fraction(3, 10)
REFUND_GOAL = Fraction(1, 10)
MINIMUM = {"units_sold": 20, "visitors": 500, "refund_rate": 10}
MAX_CONTROLS = 3
MAX_GAP = Fraction(1, 5)
ZERO = Fraction(0)


def goal(rule: ActionRule) -> Fraction:
    return COUNT_GOAL if rule.counted else REFUND_GOAL


@dataclass(frozen=True)
class Group:
    """一个对象或合并后的对照组。退款率在窗口没有 GMV 时为空。"""

    pre: Fraction | None
    post: Fraction | None
    normal: Fraction = ZERO
    pre_orders: int = 0
    post_orders: int = 0


@dataclass(frozen=True)
class Outcome:
    verdict: Verdict
    reason: Reason | None
    treated: Fraction | None
    control: Fraction | None
    net: Fraction | None
    pooled: Group | None


def trend(base: Baseline, series: Series) -> Fraction | None:
    """基期后 14 天有效日的日均相对前 14 天的变化。"""

    middle = base.window_start + timedelta(days=BASE_DAYS // 2)
    halves = [[d for d in base.valid if d < middle], [d for d in base.valid if d >= middle]]
    means = [
        sum((Fraction(series.get(d, 0)) for d in half), ZERO) / len(half) if half else ZERO
        for half in halves
    ]
    return means[1] / means[0] - 1 if all(means) else None


def pick_controls(
    treated: Fraction | None,
    candidates: Mapping[str, Fraction | None],
    intervened: Collection[str] = (),
) -> list[tuple[str, Fraction]]:
    """返回 (名称, 趋势差)，趋势最接近的在前。"""

    if treated is None:
        return []
    gaps = sorted(
        (abs(t - treated), name)
        for name, t in candidates.items()
        if t is not None and name not in intervened
    )
    return [(name, gap) for gap, name in gaps if gap <= MAX_GAP][:MAX_CONTROLS]


def pool(rule: ActionRule, groups: Sequence[Group]) -> Group | None:
    if not groups:
        return None
    pre = [g.pre or ZERO for g in groups]
    post = [g.post or ZERO for g in groups]
    if rule.counted:
        return Group(sum(pre, ZERO), sum(post, ZERO), sum((g.normal for g in groups), ZERO))
    a, b = sum(g.pre_orders for g in groups), sum(g.post_orders for g in groups)
    return Group(
        sum((v * g.pre_orders for v, g in zip(pre, groups, strict=True)), ZERO) / a,
        sum((v * g.post_orders for v, g in zip(post, groups, strict=True)), ZERO) / b,
        pre_orders=a,
        post_orders=b,
    )


def change(rule: ActionRule, g: Group) -> Fraction | None:
    if g.pre is None or g.post is None:
        return None
    if not rule.counted:
        return g.post - g.pre
    return (g.post - g.pre) / g.normal if g.normal > 0 else None


def usable(rule: ActionRule, g: Group) -> bool:
    """对照对象自身的数据是否可用。"""

    if rule.counted:
        return g.normal > 0
    return g.pre is not None and g.post is not None and min(g.pre_orders, g.post_orders) > 0


def judge(rule: ActionRule, treated: Group, controls: Sequence[Group]) -> Outcome:
    pooled = pool(rule, controls)
    mine = change(rule, treated)
    theirs = change(rule, pooled) if pooled else None

    def unknown(reason: Reason) -> Outcome:
        return Outcome("inconclusive", reason, mine, theirs, None, pooled)

    least = MINIMUM[rule.metric]
    if rule.counted:
        if (treated.post or ZERO) < least:
            return unknown("small_sample")
        if treated.normal <= 0:
            return unknown("no_baseline")
    elif mine is None or min(treated.pre_orders, treated.post_orders) < least:
        return unknown("small_sample")
    if mine is None or theirs is None:
        return unknown("no_control")
    net = mine - theirs
    gain = net if rule.counted else -net
    return Outcome(
        "effective" if gain >= goal(rule) else "ineffective", None, mine, theirs, net, pooled
    )
