"""经语义层读取处理组和候选对照的数据，生成效果验证结果。"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.content import ApiModel
from app.modules.actions.effects import (
    MAX_CONTROLS,
    MAX_GAP,
    MINIMUM,
    ZERO,
    Group,
    Outcome,
    Reason,
    Verdict,
    change,
    goal,
    judge,
    pick_controls,
    trend,
    usable,
)
from app.modules.actions.plan import object_label
from app.modules.actions.rules import ONE, ActionRule, Span, Windows, normal_baseline, windows
from app.modules.analysis.anomaly_store import daily_rows, recorded_in
from app.modules.analysis.baseline import BASE_DAYS, KnownAnomaly, days_of, excluded_days
from app.modules.analysis.detection import load_config
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.runtime.models import InterventionRecord
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.query import MAX_LIMIT, DateRange

# 指标 → 日期 → 数值。
Data = Mapping[str, Mapping[date, Decimal]]


class EffectGroup(ApiModel):
    name: str
    normal: float | None = Field(description="计数类的正常水平")
    pre: float | None
    post: float | None
    pre_orders: int | None
    post_orders: int | None
    change: float | None
    gap: float | None = Field(description="与处理组的趋势差")


class EffectPoint(ApiModel):
    day: date
    treated: float | None
    control: float | None


class EffectTrend(ApiModel):
    """逐日走势。计数类为当日值，退款率为当日退款率，多个对照按当日订单数加权。"""

    controls: list[str]
    treated_normal: float | None
    control_normal: float | None
    points: list[EffectPoint]


class Effect(ApiModel):
    verdict: Verdict
    reason: Reason | None
    summary: str
    threshold: float
    treated: EffectGroup
    pooled: EffectGroup | None
    controls: list[EffectGroup]
    net: float | None
    trend: EffectTrend
    notes: list[str]


@dataclass(frozen=True)
class Subject:
    rule: ActionRule
    region_id: str
    object_id: str
    onset: date
    confirmed: date
    # 创建时保存的正常水平和剔除日。
    exact: Mapping[str, Any] = field(default_factory=dict)

    @property
    def windows(self) -> Windows:
        return windows(self.confirmed, self.rule.days)

    @property
    def base_start(self) -> date:
        return self.onset - timedelta(days=BASE_DAYS)


@dataclass(frozen=True)
class Inputs:
    subject: Subject
    # 对象编号 → 数据，含处理组。
    data: Mapping[str, Data]
    data_start: date | None
    known: Sequence[KnownAnomaly] = ()
    intervened: Collection[str] = ()
    family: str = ""
    # 已有数据的最后一天。
    until: date | None = None


def _f(v: Fraction | None) -> float | None:
    return None if v is None else round(float(v), 6)


def _sum(data: Data, metric: str, span: Span) -> Fraction:
    series = data.get(metric, {})
    return sum((Fraction(series.get(d, 0)) for d in days_of(span.start, span.end)), ZERO)


def _rate(part: Fraction, whole: Fraction) -> Fraction | None:
    return part / whole if whole else None


def _group(rule: ActionRule, data: Data, w: Windows, normal: Fraction) -> Group:
    if rule.counted:
        return Group(_sum(data, rule.metric, w.pre), _sum(data, rule.metric, w.post), normal)
    return Group(
        _rate(_sum(data, "refund_amount", w.pre), _sum(data, "gmv", w.pre)),
        _rate(_sum(data, "refund_amount", w.post), _sum(data, "gmv", w.post)),
        pre_orders=int(_sum(data, "paid_orders", w.pre)),
        post_orders=int(_sum(data, "paid_orders", w.post)),
    )


def _view(rule: ActionRule, name: str, g: Group, gap: Fraction | None = None) -> EffectGroup:
    return EffectGroup(
        name=name,
        normal=_f(g.normal) if rule.counted else None,
        pre=_f(g.pre),
        post=_f(g.post),
        pre_orders=None if rule.counted else g.pre_orders,
        post_orders=None if rule.counted else g.post_orders,
        change=_f(change(rule, g)),
        gap=_f(gap),
    )


def pp(v: Fraction) -> str:
    return f"{float(v) * 100:.1f} 个百分点"


def _summary(rule: ActionRule, g: Group, o: Outcome) -> str:
    metric = load_catalog().metrics[rule.metric]
    least = MINIMUM[rule.metric]
    if o.reason == "small_sample":
        if rule.counted:
            return (
                f"样本不足：后窗口{metric.name}为 {int(g.post or 0)} {metric.unit_label}，"
                f"至少需要 {least} {metric.unit_label}。"
            )
        if g.pre is None or g.post is None:
            return "样本不足：前窗口或后窗口没有 GMV，无法计算退款率。"
        return (
            f"样本不足：前窗口 {g.pre_orders} 单、后窗口 {g.post_orders} 单，各需至少 {least} 单。"
        )
    if o.reason == "no_baseline":
        return "异常前的数据不足，无法确定正常水平。"
    if o.net is None:
        return "没有找到未被干预、且异常前 4 周趋势相近的同类对象，缺少对照组。"
    gain = o.net if rule.counted else -o.net
    good, bad = ("净恢复", "净下降") if rule.counted else ("净下降", "净上升")
    moved = f"{good} {pp(gain)}" if gain >= 0 else f"{bad} {pp(-gain)}"
    reached = "达到" if o.verdict == "effective" else "未达到"
    return f"{metric.name}{moved}，{reached}{good} {int(goal(rule) * 100)} 个百分点的门槛。"


def criteria(rule: ActionRule) -> tuple[str, str]:
    """执行前展示的 (有效门槛, 样本要求)。"""

    least, limit = MINIMUM[rule.metric], int(goal(rule) * 100)
    if rule.counted:
        metric = load_catalog().metrics[rule.metric]
        return (
            f"净恢复不少于 {limit} 个百分点",
            f"后窗口{metric.name}至少 {least} {metric.unit_label}",
        )
    return f"净下降不少于 {limit} 个百分点", f"前后窗口各至少 {least} 单"


def _notes(x: Inputs) -> list[str]:
    s, rule = x.subject, x.subject.rule
    w = s.windows
    metric = load_catalog().metrics[rule.metric]
    least, limit = MINIMUM[rule.metric], int(goal(rule) * 100)
    base = f"{s.base_start} 至 {s.onset - ONE}"
    if rule.counted:
        how = "各组变化 =（后窗口 − 前窗口）÷ 正常水平。"
        level = f"正常水平取异常起点前 4 周（{base}）按星期几对齐的日均，折算到 {rule.days} 天。"
        merge, by = "对照组的数值和正常水平直接相加", metric.name
        rule_text = (
            f"净恢复不少于 {limit} 个百分点为有效，否则无效。"
            f"后窗口少于 {least} {metric.unit_label}、没有正常水平或没有对照时为无法判断。"
        )
    else:
        how = "各组变化 = 后窗口退款率 − 前窗口退款率。"
        level = f"异常起点为 {s.onset}，挑选对照用的基期为 {base}。"
        merge, by = "对照组按各窗口的支付订单数加权", "GMV"
        rule_text = (
            f"净下降不少于 {limit} 个百分点为有效，否则无效。"
            f"任一窗口少于 {least} 单、没有 GMV 或没有对照时为无法判断。"
        )
    family = f"{x.family or '同'}类的其他商品" if rule.object_type == "product" else "其他渠道"
    return [
        f"{how}净变化 = 处理组变化 − 对照组变化，用来扣掉不干预也会发生的变化。",
        f"前窗口 {w.pre.start} 至 {w.pre.end}，后窗口 {w.post.start} 至 {w.post.end}。",
        level,
        f"对照取{REGIONS[s.region_id]}{family}中未被干预、基期{by}趋势最接近的对象，"
        f"趋势差不超过 {int(MAX_GAP * 100)} 个百分点，至多 {MAX_CONTROLS} 个。{merge}。",
        rule_text,
    ]


def _daily(rule: ActionRule, items: Sequence[Data], day: date) -> Fraction | None:
    def total(m: str) -> Fraction:
        return sum((Fraction(d.get(m, {}).get(day, 0)) for d in items), ZERO)

    if rule.counted:
        return total(rule.metric)
    # 与窗口口径一致，按各对象当日的订单数加权。
    parts = [
        (r, n)
        for d in items
        if (n := Fraction(d.get("paid_orders", {}).get(day, 0)))
        and (
            r := _rate(
                Fraction(d.get("refund_amount", {}).get(day, 0)),
                Fraction(d.get("gmv", {}).get(day, 0)),
            )
        )
        is not None
    ]
    return _rate(sum((r * n for r, n in parts), ZERO), sum((n for _, n in parts), ZERO))


def _select(x: Inputs) -> tuple[Group, list[tuple[str, Group, Fraction]]]:
    s, rule = x.subject, x.subject.rule
    w = s.windows
    basis = rule.metric if rule.counted else "gmv"
    groups: dict[str, Group] = {}
    trends: dict[str, Fraction | None] = {}
    for obj in {s.object_id, *x.data}:
        data = x.data.get(obj, {})
        mine = obj == s.object_id
        saved = s.exact if mine and "normal" in s.exact else None
        excluded = (
            {date.fromisoformat(d) for d in saved.get("excluded", [])}
            if saved
            else excluded_days(x.known, s.region_id, s.onset, rule.object_type, obj)
        )
        base = normal_baseline(s.onset, rule.days, x.data_start, excluded)
        series = data.get(basis, {})
        normal = ZERO
        if saved:
            normal = Fraction(saved["normal"])
        elif rule.counted and base.sufficient:
            normal = base.exact(series)
        groups[obj] = _group(rule, data, w, normal)
        trends[obj] = trend(base, series)

    treated = groups[s.object_id]
    partial = x.until is not None and x.until < w.post.end
    by_label = {
        object_label(rule.object_type, obj): obj
        for obj, g in groups.items()
        if obj != s.object_id
        # 观察期内后窗口还不完整，只要求前窗口有数据。
        and (usable(rule, g) or (partial and not rule.counted and g.pre is not None))
    }
    picked = pick_controls(
        trends[s.object_id],
        {k: trends[o] for k, o in by_label.items()},
        {k for k, o in by_label.items() if o in x.intervened},
    )
    return treated, [(by_label[k], groups[by_label[k]], gap) for k, gap in picked]


def _trend(x: Inputs, treated: Group, picked: Sequence[tuple[str, Group, Fraction]]) -> EffectTrend:
    s, rule = x.subject, x.subject.rule
    w = s.windows
    mine = [x.data.get(s.object_id, {})]
    others = [x.data[o] for o, _, _ in picked]
    last = min(x.until or w.post.end, w.post.end)
    return EffectTrend(
        controls=[object_label(rule.object_type, o) for o, _, _ in picked],
        treated_normal=_f(treated.normal) if rule.counted and treated.normal else None,
        control_normal=_f(sum((g.normal for _, g, _ in picked), ZERO))
        if rule.counted and picked
        else None,
        points=[
            EffectPoint(
                day=d,
                treated=_f(_daily(rule, mine, d)),
                control=_f(_daily(rule, others, d)) if others else None,
            )
            for d in days_of(w.pre.start, last)
        ],
    )


def observe(x: Inputs) -> EffectTrend:
    return _trend(x, *_select(x))


@dataclass(frozen=True)
class Checked:
    outcome: Outcome
    controls: list[str]
    effect: Effect


def evaluate(x: Inputs) -> Checked:
    s, rule = x.subject, x.subject.rule
    treated, picked = _select(x)
    o = judge(rule, treated, [g for _, g, _ in picked])
    effect = Effect(
        verdict=o.verdict,
        reason=o.reason,
        summary=_summary(rule, treated, o),
        threshold=float(goal(rule)),
        treated=_view(rule, object_label(rule.object_type, s.object_id), treated),
        pooled=_view(rule, "对照组合计", o.pooled) if o.pooled else None,
        controls=[
            _view(rule, object_label(rule.object_type, obj), g, gap) for obj, g, gap in picked
        ],
        net=_f(o.net),
        trend=_trend(x, treated, picked),
        notes=_notes(x),
    )
    return Checked(o, [obj for obj, _, _ in picked], effect)


class Checker:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], queries: ScopedQueries) -> None:
        self._sessions = sessions
        self._queries = queries
        self._known = load_config().known()

    async def _peers(
        self, identity: Identity, s: Subject, span: DateRange
    ) -> tuple[str, dict[str, str]]:
        """返回 (品类, 展示名 → 对象编号)，含处理组。"""

        if s.rule.object_type == "channel":
            labels = load_catalog().dimensions["channel"].values or {}
            return "", {label: code for code, label in labels.items()}
        result = await self._queries.run(
            identity,
            {
                "metrics": ["gmv"],
                "dimensions": ["category", "product"],
                "filters": [{"dimension": "region", "value": REGIONS[s.region_id]}],
                "time_range": {"start": span.start, "end": span.end},
                "limit": MAX_LIMIT,
            },
        )
        if result.truncated:
            raise RuntimeError("商品列表被截断")
        family = {r["product"]: r["category"] for r in result.rows}
        mine = family.get(s.object_id)
        if mine is None:
            return "", {s.object_id: s.object_id}
        return mine, {p: p for p, c in family.items() if c == mine}

    async def load(self, identity: Identity, s: Subject, until: date) -> Inputs:
        rule, w = s.rule, s.windows
        last = min(until, w.post.end)
        span = DateRange(start=min(s.base_start, w.pre.start), end=last)
        family, peers = await self._peers(identity, s, span)
        metrics = [rule.metric] if rule.counted else ["gmv", "refund_amount", "paid_orders"]
        rows = await daily_rows(
            self._queries, identity, s.region_id, rule.object_type, list(peers), metrics, span
        )
        data: dict[str, dict[str, dict[date, Decimal]]] = {
            o: {m: {} for m in metrics} for o in peers.values()
        }
        for r in rows:
            for m in metrics:
                if r.get(m) is not None:
                    data[peers[r[rule.object_type]]][m][r["time"]] = Decimal(r[m])
        async with self._sessions() as session:
            known = [*self._known, *await recorded_in(session, [s.region_id], s.onset)]
            hit = await session.scalars(
                select(InterventionRecord.object_id).where(
                    InterventionRecord.region_id == s.region_id,
                    InterventionRecord.object_type == rule.object_type,
                    InterventionRecord.effective_date.between(s.base_start, w.post.end),
                )
            )
            intervened = set(hit)
        return Inputs(
            s, data, await self._queries.data_start(identity), known, intervened, family, last
        )

    async def check(self, identity: Identity, s: Subject) -> Checked:
        return evaluate(await self.load(identity, s, s.windows.post.end))

    async def watch(self, identity: Identity, s: Subject, until: date) -> EffectTrend:
        return observe(await self.load(identity, s, until))
