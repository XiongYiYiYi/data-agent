"""行动任务的固定规则。见 docs/action-spec.md。"""

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from typing import Literal

from app.modules.analysis.baseline import Baseline, build_baseline, days_of

Action = Literal["restock", "adjust_budget", "investigate_quality"]
ObjectType = Literal["product", "channel"]
TaskStatus = Literal["pending", "rejected", "doing", "checking", "done", "archived"]
Operation = Literal["confirm", "reject", "archive"]

ONE = timedelta(days=1)
MAX_LOOKBACK = 60
RESTOCK_WEEKS = 4
OPEN: tuple[str, ...] = ("pending", "doing", "checking")
TRANSITIONS: dict[Operation, tuple[TaskStatus, TaskStatus]] = {
    "confirm": ("pending", "doing"),
    "reject": ("pending", "rejected"),
    "archive": ("done", "archived"),
}


@dataclass(frozen=True)
class ActionRule:
    cause: str
    action: Action
    name: str
    object_type: ObjectType
    metric: str
    days: int

    @property
    def counted(self) -> bool:
        return self.metric != "refund_rate"


RULES: dict[str, ActionRule] = {
    r.cause: r
    for r in (
        ActionRule("stockout", "restock", "补货", "product", "units_sold", 7),
        ActionRule("ad_cut", "adjust_budget", "恢复预算", "channel", "visitors", 7),
        ActionRule(
            "quality_issue", "investigate_quality", "排查质量", "product", "refund_rate", 14
        ),
    )
}
BY_ACTION: dict[str, ActionRule] = {r.action: r for r in RULES.values()}


def rule_for(cause: str | None) -> ActionRule | None:
    return RULES.get(cause or "")


@dataclass(frozen=True)
class Span:
    start: date
    end: date

    def overlaps(self, other: "Span") -> bool:
        return self.start <= other.end and other.start <= self.end

    def __str__(self) -> str:
        return f"{self.start}/{self.end}"

    @classmethod
    def parse(cls, text: str) -> "Span":
        start, end = text.split("/")
        return cls(date.fromisoformat(start), date.fromisoformat(end))


@dataclass(frozen=True)
class Windows:
    pre: Span
    post: Span
    due: date


def windows(confirmed: date, days: int) -> Windows:
    n = timedelta(days=days)
    return Windows(
        Span(confirmed - n, confirmed - ONE), Span(confirmed, confirmed + n - ONE), confirmed + n
    )


def conflicts(status: str, window: Span, post_end: date | None, new: Span) -> bool:
    """同一对象上的已有任务是否挡住新任务。"""

    if status in OPEN:
        return True
    covered = Span(window.start, max(window.end, post_end)) if post_end else window
    return covered.overlaps(new)


def normal_baseline(
    onset: date, days: int, data_start: date | None, excluded: Collection[date] = ()
) -> Baseline:
    """异常起点前 28 天的基期，折算到 days 天。"""

    return build_baseline(onset, onset + timedelta(days=days - 1), data_start, excluded)


def restock_quantity(normal: Fraction, days: int = 7) -> int:
    return math.ceil(normal * RESTOCK_WEEKS * 7 / days)


def stockout_onset(zero_days: Collection[date], window: Span) -> date:
    inside = [d for d in zero_days if window.start <= d <= window.end]
    if not inside:
        return window.start
    floor = window.start - timedelta(days=MAX_LOOKBACK)
    day = max(inside)
    while day - ONE in zero_days and day > floor:
        day -= ONE
    return day


@dataclass(frozen=True)
class BudgetCut:
    day: date
    before: Fraction
    after: Fraction


def latest_cut(changes: Iterable[tuple[date, Fraction]], until: date) -> BudgetCut | None:
    ordered = sorted(c for c in changes if c[0] <= until)
    for (_, before), (day, after) in zip(
        reversed(ordered[:-1]), reversed(ordered[1:]), strict=True
    ):
        if after < before:
            return BudgetCut(day, before, after)
    return None


def feedback_onset(counts: Mapping[date, int], window: Span) -> date:
    days = days_of(window.start, window.end)
    rate = Fraction(sum(counts.get(d, 0) for d in days), len(days))
    floor = window.start - timedelta(days=MAX_LOOKBACK)
    onset = window.start
    while onset - timedelta(days=7) >= floor:
        week = sum(counts.get(onset - timedelta(days=i), 0) for i in range(1, 8))
        if week < 4 or Fraction(week, 7) < rate / 2:
            break
        onset -= timedelta(days=7)
    return onset
