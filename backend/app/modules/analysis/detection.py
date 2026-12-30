"""异常检测：阈值判定和同区域合并。"""

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Literal, Self, get_args

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.analysis.baseline import (
    KnownAnomaly,
    build_baseline,
    excluded_days,
    to_decimal,
)
from app.modules.identity.catalog import REGIONS

CONFIG = Path(__file__).parent / "detection.yaml"

Rule = Literal["region_gmv", "channel_gmv", "product_gmv", "product_refund"]
RULES: tuple[Rule, ...] = get_args(Rule)
Number = Decimal | Fraction


def object_type_of(rule: Rule) -> str:
    return rule.split("_")[0]


def metric_of(rule: Rule) -> str:
    return "refund_rate" if rule == "product_refund" else "gmv"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Threshold(_Strict):
    rate: Decimal = Field(gt=0)
    amount: Decimal = Field(ge=0)


class KnownDays(_Strict):
    start: date
    end: date
    regions: list[str] = Field(default_factory=lambda: list(REGIONS))
    note: str = ""

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if self.end < self.start:
            raise ValueError("已知异常日的结束日期早于开始日期")
        if unknown := set(self.regions) - set(REGIONS):
            raise ValueError(f"未知区域：{'、'.join(sorted(unknown))}")
        return self


class DetectionConfig(_Strict):
    rules: dict[Rule, Threshold]
    known_anomalies: list[KnownDays] = []

    @field_validator("rules")
    @classmethod
    def _complete(cls, rules: dict[Rule, Threshold]) -> dict[Rule, Threshold]:
        if missing := [r for r in RULES if r not in rules]:
            raise ValueError(f"缺少检测规则：{'、'.join(missing)}")
        return rules

    @property
    def version(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:8]

    def known(self) -> list[KnownAnomaly]:
        return [
            KnownAnomaly(r, "region", r, k.start, k.end, configured=True)
            for k in self.known_anomalies
            for r in k.regions
        ]


def read_config(path: Path) -> DetectionConfig:
    return DetectionConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@cache
def load_config() -> DetectionConfig:
    return read_config(CONFIG)


@dataclass(frozen=True)
class Totals:
    gmv: Fraction
    refund: Fraction = Fraction(0)

    @classmethod
    def of(cls, gmv: Number | int, refund: Number | int = 0) -> "Totals":
        return cls(Fraction(gmv), Fraction(refund))


@dataclass(frozen=True)
class Signal:
    region_id: str
    rule: Rule
    object_id: str
    baseline: Decimal
    current: Decimal
    impact: Decimal

    @property
    def object_type(self) -> str:
        return object_type_of(self.rule)

    @property
    def metric(self) -> str:
        return metric_of(self.rule)


def evaluate(
    config: DetectionConfig,
    region_id: str,
    rule: Rule,
    object_id: str,
    base: Totals,
    current: Totals,
) -> Signal | None:
    """基期 GMV 为 0 时不触发；退款率规则还要求本期 GMV 大于 0。"""

    if base.gmv <= 0:
        return None
    if rule == "product_refund":
        if current.gmv <= 0:
            return None
        before, after = base.refund / base.gmv, current.refund / current.gmv
        moved = after - before
        impact = moved * current.gmv
    else:
        before, after = base.gmv, current.gmv
        impact = before - after
        moved = impact / before
    limit = config.rules[rule]
    if moved < Fraction(limit.rate) or impact < Fraction(limit.amount):
        return None
    return Signal(
        region_id, rule, object_id, to_decimal(before), to_decimal(after), to_decimal(impact)
    )


@dataclass(frozen=True)
class Event:
    region_id: str
    impact: Decimal
    lead: Signal
    signals: tuple[Signal, ...]


def _order(s: Signal) -> tuple[Decimal, int, str]:
    return (-s.impact, RULES.index(s.rule), s.object_id)


def merge(signals: Iterable[Signal]) -> list[Event]:
    groups: dict[str, list[Signal]] = {}
    for s in signals:
        groups.setdefault(s.region_id, []).append(s)
    events = []
    for region, group in groups.items():
        group.sort(key=_order)
        # 上下级金额有重叠，不相加。
        top = next((s for s in group if s.rule == "region_gmv"), group[0])
        lead = next((s for s in group if s.rule == "product_refund"), top)
        events.append(Event(region, top.impact, lead, tuple(group)))
    return sorted(events, key=lambda e: (-e.impact, e.region_id))


@dataclass
class ObjectSeries:
    gmv: dict[date, Decimal] = field(default_factory=dict)
    refund: dict[date, Decimal] = field(default_factory=dict)


# (区域, 对象类型, 对象) → 逐日数据。
SeriesMap = Mapping[tuple[str, str, str], ObjectSeries]


@dataclass(frozen=True)
class Skipped:
    region_id: str
    object_type: str
    object_id: str


@dataclass(frozen=True)
class Detection:
    events: list[Event]
    checked: int
    skipped: list[Skipped]


def detect(
    config: DetectionConfig,
    series: SeriesMap,
    start: date,
    end: date,
    data_start: date | None,
    known: Sequence[KnownAnomaly] = (),
) -> Detection:
    everything = [*config.known(), *known]
    signals: list[Signal] = []
    skipped: list[Skipped] = []
    checked = 0
    for (region, kind, obj), data in sorted(series.items()):
        base = build_baseline(
            start, end, data_start, excluded_days(everything, region, start, kind, obj)
        )
        if not base.sufficient:
            skipped.append(Skipped(region, kind, obj))
            continue
        checked += 1
        before = Totals(base.exact(data.gmv), base.exact(data.refund))
        after = Totals.of(base.actual(data.gmv), base.actual(data.refund))
        for rule in RULES:
            if object_type_of(rule) == kind:
                if hit := evaluate(config, region, rule, obj, before, after):
                    signals.append(hit)
    return Detection(merge(signals), checked, skipped)
