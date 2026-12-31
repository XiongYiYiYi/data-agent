"""从归因结果找出候选对象，并经语义层算出动作参数。"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.actions.rules import (
    MAX_LOOKBACK,
    ActionRule,
    Span,
    feedback_onset,
    latest_cut,
    normal_baseline,
    restock_quantity,
    rule_for,
    stockout_onset,
)
from app.modules.analysis.anomaly_store import daily_rows, recorded_in
from app.modules.analysis.baseline import BASE_DAYS, excluded_days, to_decimal
from app.modules.analysis.detection import load_config
from app.modules.analysis.evidence import CAUSE_NAMES
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.evidence import MAX_EVIDENCE_DAYS, EvidenceKind, EvidenceQuery
from app.modules.semantic.query import DateRange

REGION_IDS = {name: key for key, name in REGIONS.items()}


class PlanError(Exception):
    """这份归因结果或这个对象不能生成任务。"""


@dataclass(frozen=True)
class Candidate:
    evidence_id: str
    rule: ActionRule
    region_id: str
    # 渠道存编号，商品存名称，与 app.anomalies 一致。
    object_id: str
    label: str
    window: Span
    evidence: str


@dataclass(frozen=True)
class Plan:
    onset: date
    params: dict[str, Any]


def object_label(object_type: str, object_id: str) -> str:
    if object_type == "channel":
        labels = load_catalog().dimensions["channel"].values or {}
        return labels.get(object_id, object_id)
    return object_id


def candidates(detail: dict[str, Any] | None, region_id: str | None = None) -> list[Candidate]:
    """按所引证据的顺序列出候选，同一对象只取一次。"""

    if not detail or detail.get("status") not in ("ok", "unknown"):
        raise PlanError("这次归因没有可用的结论，不能创建任务")
    cause = detail.get("cause")
    rule = rule_for(cause)
    if detail.get("status") != "ok" or rule is None:
        name = CAUSE_NAMES.get(cause or "", "原因未确认")
        raise PlanError(f"{name}没有对应的动作，不生成任务")
    period = detail["period"]
    window = Span(date.fromisoformat(period["start"]), date.fromisoformat(period["end"]))
    labels = load_catalog().dimensions["channel"].values or {}
    codes = {label: code for code, label in labels.items()}
    by_id = {e["id"]: e for e in detail.get("evidence", [])}
    found: dict[tuple[str, str], Candidate] = {}
    for ref in detail.get("cited", []):
        e = by_id.get(ref)
        if not e or e.get("cause") != rule.cause or not e.get("passed"):
            continue
        scope = e.get("scope") or {}
        region = REGION_IDS.get(scope.get("region", ""))
        label = scope.get(rule.object_type)
        if not region or not label or (region_id and region != region_id):
            continue
        obj = codes.get(label) if rule.object_type == "channel" else label
        if obj and (region, obj) not in found:
            found[region, obj] = Candidate(ref, rule, region, obj, label, window, e.get("text", ""))
    if not found:
        raise PlanError("归因结论没有指明可以处理的对象")
    return list(found.values())


def _money(value: Fraction) -> str:
    return str(to_decimal(value).quantize(Decimal("0.01")))


class Planner:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], queries: ScopedQueries) -> None:
        self._sessions = sessions
        self._queries = queries
        self._known = load_config().known()

    async def _evidence(
        self, identity: Identity, c: Candidate, kind: EvidenceKind, start: date
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        end = c.window.end
        while end >= start:
            first = max(start, end - timedelta(days=MAX_EVIDENCE_DAYS - 1))
            query = EvidenceQuery(
                kind,
                DateRange(start=first, end=end),
                (REGIONS[c.region_id],),
                {c.rule.object_type: c.label},
            )
            rows += (await self._queries.evidence(identity, query)).rows
            end = first - timedelta(days=1)
        return rows

    async def normal(
        self,
        identity: Identity,
        region_id: str,
        rule: ActionRule,
        object_id: str,
        onset: date,
    ) -> Fraction | None:
        """对象在异常前的正常水平，基期样本不足时为空。"""

        async with self._sessions() as session:
            known = [*self._known, *await recorded_in(session, [region_id], onset)]
        excluded = excluded_days(known, region_id, onset, rule.object_type, object_id)
        data_start = await self._queries.data_start(identity)
        base = normal_baseline(onset, rule.days, data_start, excluded)
        if not base.sufficient:
            return None
        rows = await daily_rows(
            self._queries,
            identity,
            region_id,
            rule.object_type,
            [object_label(rule.object_type, object_id)],
            [rule.metric],
            DateRange(start=onset - timedelta(days=BASE_DAYS), end=base.window_end),
        )
        return base.exact({r["time"]: Decimal(r[rule.metric] or 0) for r in rows})

    async def plan(self, identity: Identity, c: Candidate) -> Plan:
        floor = c.window.start - timedelta(days=MAX_LOOKBACK)
        params: dict[str, Any] = {}
        match c.rule.action:
            case "restock":
                rows = await self._evidence(identity, c, "inventory", floor)
                onset = stockout_onset({r["day"] for r in rows}, c.window)
            case "adjust_budget":
                rows = await self._evidence(identity, c, "budget", c.window.end)
                cut = latest_cut(((r["day"], Fraction(r["budget"])) for r in rows), c.window.end)
                if cut is None:
                    raise PlanError("找不到预算下调记录，无法确定要恢复的预算")
                onset = max(cut.day, floor)
                params = {"budgetBefore": _money(cut.after), "budgetTarget": _money(cut.before)}
            case _:
                rows = await self._evidence(identity, c, "feedback", floor)
                onset = feedback_onset({r["day"]: r["count"] for r in rows}, c.window)
        if c.rule.counted:
            normal = await self.normal(identity, c.region_id, c.rule, c.object_id, onset)
            if not normal:
                raise PlanError("异常前的数据不足，无法确定正常水平")
            params["normal"] = round(float(normal), 2)
            if c.rule.action == "restock":
                params["quantity"] = restock_quantity(normal, c.rule.days)
        return Plan(onset, params)
