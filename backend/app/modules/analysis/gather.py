"""固定取证工具：读取证据、计算事实并判定最低条件。"""

import re
import statistics
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction
from typing import Any

from app.modules.analysis.attribution import PRODUCT_DIMS, Cube, Dataset
from app.modules.analysis.baseline import Baseline, days_of
from app.modules.analysis.decompose import RATIO_PARTS, Pair, total_of
from app.modules.analysis.evidence import (
    TOOLS,
    Cause,
    Check,
    Direction,
    Tool,
    change_of,
    judge,
    relative,
    share_of,
    supported,
)
from app.modules.semantic.catalog import REGION
from app.modules.semantic.evidence import EvidenceKind, EvidenceQuery
from app.modules.semantic.query import DateRange

# 一次调用最多返回的对象数。
MAX_OBJECTS = 3
MAX_TEXT = 40
ISSUES = {"damaged": "破损", "mismatch": "与描述不符", "malfunction": "故障", "defect": "质量缺陷"}
_UNSAFE = re.compile(r"[\s\x00-\x1f\x7f<>{}\[\]`\"\\|#]+")

Facts = dict[str, Fraction | None]


def untrusted(text: str) -> str:
    """清理用户填写的文本：去掉控制字符和标记符号并截断。"""

    plain = "".join(
        ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch)[0] != "C"
    )
    return _UNSAFE.sub(" ", plain).strip()[:MAX_TEXT]


@dataclass
class Evidence:
    cause: Cause
    tool: Tool
    target: str
    scope: dict[str, str]
    facts: Facts
    checks: list[Check]
    # 展示用的两期原始值。
    shown: dict[str, float | None] = field(default_factory=dict)
    by_gmv: bool = False
    issues: list[tuple[str, int]] = field(default_factory=list)
    # 不可信的用户原文，只交给模型参考，不进入结论。
    samples: list[str] = field(default_factory=list)
    query_ids: list[str] = field(default_factory=list)
    id: str = ""

    @property
    def passed(self) -> bool:
        return supported(self.checks)

    @property
    def share(self) -> float | None:
        value = self.facts.get("share")
        return None if value is None else float(value)

    @property
    def key(self) -> tuple[str, str]:
        return self.cause, self.target


def _avg(baseline: Baseline, value: Mapping[date, Fraction]) -> Fraction:
    weights = baseline.weights()
    total = sum((value.get(d, Fraction(0)) * w for d, w in weights.items()), Fraction(0))
    return total / ((baseline.end - baseline.start).days + 1)


def _now(days: list[date], value: Mapping[date, Fraction]) -> Fraction:
    return sum((value.get(d, Fraction(0)) for d in days), Fraction(0)) / len(days)


def feedback_base(baseline: Baseline, counts: Mapping[date, int]) -> Fraction:
    """四个 7 天段各自折算成整周后取中位数，再折算到本期天数。"""

    valid = set(baseline.valid)
    weeks = []
    for i in range(4):
        first = baseline.window_start + timedelta(days=7 * i)
        kept = [d for d in days_of(first, first + timedelta(days=6)) if d in valid]
        if kept:
            weeks.append(Fraction(sum(counts.get(d, 0) for d in kept) * 7, len(kept)))
    if not weeks:
        return Fraction(0)
    days = (baseline.end - baseline.start).days + 1
    return Fraction(statistics.median(weeks)) * days / 7


def daily_budget(
    changes: Iterable[tuple[date, Fraction]], days: list[date]
) -> dict[date, Fraction]:
    ordered = sorted(changes)
    found: dict[date, Fraction] = {}
    for d in days:
        for since, amount in ordered:
            if since <= d:
                found[d] = amount
    return found


def _rank(e: Evidence) -> tuple[bool, float, int, str]:
    return (
        not e.passed,
        -(e.share if e.share is not None else -1e9),
        -sum(c.passed for c in e.checks),
        e.target,
    )


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


class Investigator:
    """在一次归因的范围内取证。"""

    def __init__(self, data: Dataset, total: Pair, direction: Direction) -> None:
        self.data = data
        self.total = total
        self.direction: Direction = direction
        self.metric = data.request.metric
        self.period = data.request.period
        self.days = days_of(self.period.start, self.period.end)
        self.span = DateRange(start=self.period.start - timedelta(days=28), end=self.period.end)

    async def _read(
        self, kind: EvidenceKind, scope: Mapping[str, str], span: DateRange | None = None
    ) -> list[dict[str, Any]]:
        regions = tuple(r for r in self.data.regions if scope.get(REGION, r) == r)
        filters = {d: v for d, v in scope.items() if d != REGION}
        query = EvidenceQuery(kind, span or self.span, regions, filters)
        return (await self.data.source.evidence(query)).rows

    def narrow(self, target: Mapping[str, str]) -> dict[str, str] | None:
        """把工具参数并入分析范围。超出范围时返回空。"""

        scope = dict(self.data.request.filters)
        for dim, value in target.items():
            if dim == REGION:
                if value not in self.data.regions:
                    return None
            elif value not in self.data.values.get(dim, ()):
                return None
            if scope.get(dim, value) != value:
                return None
            scope[dim] = value
        return scope

    async def call(self, tool: Tool, target: Mapping[str, str] | None = None) -> list[Evidence]:
        scope = self.narrow(target or {})
        if scope is None:
            raise ValueError("取证对象超出分析范围")
        mark = len(self.data.source.used)
        handler = {
            "inventory": self._inventory,
            "budget": self._budget,
            "feedback": self._feedback,
            "campaigns": self._campaigns,
        }[tool]
        found = sorted(await handler(scope), key=_rank)[:MAX_OBJECTS]
        if tool == "feedback":
            for e in found:
                rows = await self._read("feedback_text", e.scope, self.period)
                issues: dict[str, int] = defaultdict(int)
                for row in rows:
                    issues[ISSUES.get(row["issue"], "其他")] += row["count"]
                e.issues = sorted(issues.items(), key=lambda x: (-x[1], x[0]))
                e.samples = [t for row in rows if (t := untrusted(row["content"]))]
        used = list(dict.fromkeys(self.data.source.used[mark:]))
        for e in found:
            e.query_ids = used
        return found

    def _make(
        self,
        tool: Tool,
        target: str,
        scope: dict[str, str],
        facts: Facts,
        obj: Pair,
        shown: dict[str, Any],
        by_gmv: bool = False,
    ) -> Evidence:
        cause = TOOLS[tool]
        facts = {**facts, "share": share_of(self.metric, self.direction, obj, self.total, by_gmv)}
        checks = judge(cause, self.metric, self.direction, len(self.days), facts, by_gmv)
        return Evidence(
            cause, tool, target, scope, facts, checks, {k: _f(v) for k, v in shown.items()}, by_gmv
        )

    async def _cube(self, dim: str, scope: Mapping[str, str] | None = None) -> Cube:
        """默认按本次分析范围统计。工具参数只用来挑选对象，不改变统计口径。"""

        return await self.data.cube([dim], scope, name="evidence_metrics")

    def _moved(self, metric: str, obj: Pair) -> dict[str, Any]:
        if metric == "gmv":
            return {"before": obj.b("gmv"), "after": obj.c("gmv")}
        num, den = RATIO_PARTS[metric]
        return {
            "before": obj.b(num) / obj.b(den) if obj.b(den) else None,
            "after": obj.c(num) / obj.c(den) if obj.c(den) else None,
        }

    async def _inventory(self, scope: dict[str, str]) -> list[Evidence]:
        zero: dict[tuple[str, str], dict[date, Fraction]] = defaultdict(dict)
        for row in await self._read("inventory", scope):
            zero[row["region"], row["product"]][row["day"]] = Fraction(1)
        hits = {k: v for k, v in zero.items() if any(d in v for d in self.days)}
        if not hits:
            return []
        cube = await self._cube("product")
        found = []
        for (region, product), marks in hits.items():
            obj = cube.get((region, product), Pair())
            count = sum(d in marks for d in self.days)
            facts: Facts = {
                "zero_days": Fraction(count),
                "base_zero_ratio": _avg(self.data.baselines[region], marks),
                "units_change": change_of("units_sold", obj),
            }
            shown = {"units_before": obj.b("units_sold"), "units_after": obj.c("units_sold")}
            found.append(
                self._make(
                    "inventory",
                    f"{region} {product}",
                    {REGION: region, "product": product},
                    facts,
                    obj,
                    shown,
                    self.metric == "conversion_rate",
                )
            )
        return found

    async def _budget(self, scope: dict[str, str]) -> list[Evidence]:
        changes: dict[tuple[str, str], list[tuple[date, Fraction]]] = defaultdict(list)
        for row in await self._read("budget", scope):
            changes[row["region"], row["channel"]].append((row["day"], Fraction(row["budget"])))
        every = days_of(self.span.start, self.span.end)
        moved: dict[tuple[str, str], tuple[Fraction, Fraction]] = {}
        for key, items in changes.items():
            series = daily_budget(items, every)
            before, after = _avg(self.data.baselines[key[0]], series), _now(self.days, series)
            if before != after:
                moved[key] = (before, after)
        if not moved:
            return []
        cube = await self._cube("channel")
        traffic = cube
        whole = self.data.request.filters
        if PRODUCT_DIMS & set(whole):
            # 访客数按证据对象自身统计。
            own = {d: v for d, v in whole.items() if d not in PRODUCT_DIMS}
            traffic = await self.data.cube(["channel"], own, ("visitors",), "evidence_metrics")
        found = []
        for (region, channel), (before, after) in moved.items():
            seen = traffic.get((region, channel), Pair())
            facts: Facts = {
                "budget_change": relative(before, after),
                "visitors_change": change_of("visitors", seen),
            }
            shown = {
                "budget_before": before,
                "budget_after": after,
                "visitors_before": seen.b("visitors"),
                "visitors_after": seen.c("visitors"),
            }
            found.append(
                self._make(
                    "budget",
                    f"{region} {channel}",
                    {REGION: region, "channel": channel},
                    facts,
                    cube.get((region, channel), Pair()),
                    shown,
                )
            )
        return found

    async def _feedback(self, scope: dict[str, str]) -> list[Evidence]:
        counts: dict[tuple[str, str], dict[date, int]] = defaultdict(dict)
        for row in await self._read("feedback", scope):
            counts[row["region"], row["product"]][row["day"]] = row["count"]
        hits = {k: v for k, v in counts.items() if any(d in v for d in self.days)}
        if not hits:
            return []
        cube = await self._cube("product")
        found = []
        for (region, product), seen in hits.items():
            obj = cube.get((region, product), Pair())
            facts: Facts = {
                "feedback": Fraction(sum(seen.get(d, 0) for d in self.days)),
                "base_feedback": feedback_base(self.data.baselines[region], seen),
                "object_change": change_of(self.metric, obj),
            }
            found.append(
                self._make(
                    "feedback",
                    f"{region} {product}",
                    {REGION: region, "product": product},
                    facts,
                    obj,
                    self._moved(self.metric, obj),
                )
            )
        return found

    def _cover(
        self, regions: list[str], marks: Mapping[str, Mapping[date, Fraction]]
    ) -> tuple[Fraction, Fraction]:
        before = sum((_avg(self.data.baselines[r], marks[r]) for r in regions), Fraction(0))
        after = sum((_now(self.days, marks[r]) for r in regions), Fraction(0))
        return before / len(regions), after / len(regions)

    async def _campaigns(self, scope: dict[str, str]) -> list[Evidence]:
        whole = dict(self.data.request.filters)
        rows = await self._read("campaigns", whole)

        def area_of(row: dict[str, Any]) -> tuple[Any, ...]:
            return row["channel"], row["category"], row["product"]

        def group_of(row: dict[str, Any]) -> tuple[Any, ...]:
            return row["group"], *area_of(row)

        # 工具参数只决定看哪些活动组。
        chosen = {
            group_of(r) for r in (rows if scope == whole else await self._read("campaigns", scope))
        }
        # 同一作用范围先后的多场活动合并；同一 campaign_group 跨区域合并。
        every = days_of(self.span.start, self.span.end)
        covered: dict[tuple[Any, ...], dict[str, dict[date, Fraction]]] = defaultdict(
            lambda: defaultdict(dict)
        )
        groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            groups[group_of(row)].append(row)
            for d in every:
                if row["start"] <= d <= row["end"]:
                    covered[area_of(row)][row["region"]][d] = Fraction(1)

        def regions_of(key: tuple[Any, ...]) -> list[str]:
            return sorted({m["region"] for m in groups[key]})

        def weight(key: tuple[Any, ...]) -> tuple[Fraction, date, str]:
            own: dict[str, dict[date, Fraction]] = defaultdict(dict)
            for m in groups[key]:
                for d in every:
                    if m["start"] <= d <= m["end"]:
                        own[m["region"]][d] = Fraction(1)
            before, after = self._cover(regions_of(key), own)
            main = after - before if self.direction == "up" else before - after
            return main, max(m["end"] for m in groups[key]), str(key[0])

        found: list[Evidence] = []
        seen: dict[tuple[Any, ...], set[str]] = defaultdict(set)
        # 区域多的在前，被它包含的活动组不再单列；同样多时取最能代表变化方向的一组。
        for key in sorted(groups, key=lambda k: (len(regions_of(k)), *weight(k)), reverse=True):
            _, channel, category, product = key
            area = (channel, category, product)
            regions = regions_of(key)
            if set(regions) <= seen[area]:
                continue
            seen[area] |= set(regions)
            if key not in chosen and not any(
                k in chosen and k[1:] == area and set(regions_of(k)) <= set(regions) for k in groups
            ):
                continue
            before, after = self._cover(regions, covered[area])
            if before == after:
                continue
            target = {
                d: v
                for d, v in (("channel", channel), ("category", category), ("product", product))
                if v
            }
            inner = {**whole, **target}
            if "product" in whole:
                inner.pop("category", None)
            dim = "product" if PRODUCT_DIMS & set(inner) else "channel"
            cube = await self._cube(dim, inner)
            obj = total_of([p for k, p in cube.items() if k[0] in regions])
            by_gmv = self.metric == "conversion_rate" and bool(PRODUCT_DIMS & set(inner))
            looked = "gmv" if by_gmv else self.metric
            facts: Facts = {
                "base_coverage": before,
                "coverage": after,
                "object_change": change_of(looked, obj),
            }
            latest = max(groups[key], key=lambda m: m["end"])
            where = (
                "、".join(regions)
                if len(regions) < len(self.data.regions) or len(regions) == 1
                else "全部区域"
            )
            label = " ".join([where, *target.values(), f"「{untrusted(latest['name'])}」"])
            shown_scope = {**target, **({REGION: regions[0]} if len(regions) == 1 else {})}
            found.append(
                self._make(
                    "campaigns", label, shown_scope, facts, obj, self._moved(looked, obj), by_gmv
                )
            )
        return found
