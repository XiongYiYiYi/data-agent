"""异常的只读查看。列表和详情都按登录身份的数据范围过滤。"""

from datetime import date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select

from app.core.content import ApiModel
from app.modules.analysis.attribution import FILTER_DIMS, MAX_ATTR_DAYS, launch_text
from app.modules.analysis.decompose import ATTR_METRICS
from app.modules.analysis.detection import (
    RULES,
    DetectionConfig,
    Rule,
    Signal,
    load_config,
    merge,
    metric_of,
    object_type_of,
)
from app.modules.analysis.evidence import CAUSE_NAMES
from app.modules.analysis.patrol import PATROL, lead_request
from app.modules.identity.catalog import ALL_SCOPE, REGIONS, Identity
from app.modules.runtime.jobs import ACTIVE, JobQueue, JobStatus
from app.modules.runtime.models import AnomalyRecord, JobRecord
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.query import DateRange, TimeRange, resolve_range

RULE_NAMES: dict[Rule, str] = {
    "region_gmv": "区域 GMV",
    "channel_gmv": "区域内渠道 GMV",
    "product_gmv": "区域内商品 GMV",
    "product_refund": "区域内商品退款率",
}
State = Literal["ok", "unknown", "insufficient", "invalid", "pending", "failed"]


class AnomalyNotFoundError(Exception):
    pass


class AnomalyRule(ApiModel):
    key: Rule
    name: str
    metric: str
    rate: float
    amount: float


class AnomalySignal(ApiModel):
    id: str
    rule: Rule
    rule_name: str
    target: str
    metric: str
    before: float
    after: float
    impact: float
    lead: bool
    # 在工作台按同一条件发起归因的问法。
    question: str


class AnomalyEvent(ApiModel):
    id: str
    region_id: str
    region: str
    title: str
    start: date
    end: date
    impact: float
    state: State
    cause: str | None
    cause_name: str | None
    signals: list[AnomalySignal]


class PatrolBrief(ApiModel):
    """所有账号可见的巡检概况，不含发起人和其他区域的统计。"""

    status: JobStatus
    trigger: str
    start: date
    end: date
    created_at: datetime
    finished_at: datetime | None


class AnomalyList(ApiModel):
    items: list[AnomalyEvent]
    rules: list[AnomalyRule]
    # 最近一次完成的巡检。
    last: PatrolBrief | None
    # 比 last 更新、仍在进行或已失败的巡检。
    latest: PatrolBrief | None
    can_rerun: bool
    # 有遗留的巡检但本进程没有在执行，管理员可手动恢复。
    stalled: bool = False


class AnomalyDetail(ApiModel):
    event: AnomalyEvent
    # 结构与问答卡片里的归因结果相同。
    attribution: dict[str, Any] | None
    error: str | None


class AttrOptions(ApiModel):
    metrics: dict[str, str]
    filters: dict[str, list[str]]
    data_start: date | None
    data_end: date
    default_start: date
    max_days: int


def _visible(identity: Identity) -> list[str]:
    return list(REGIONS) if identity.scope == ALL_SCOPE else [identity.scope]


def _brief(job: JobRecord) -> PatrolBrief:
    return PatrolBrief.model_validate(
        {
            "status": job.status,
            "trigger": job.payload.get("trigger", "manual"),
            "start": job.payload["start"],
            "end": job.payload["end"],
            "created_at": job.created_at,
            "finished_at": job.finished_at,
        }
    )


def _signal(r: AnomalyRecord) -> Signal:
    rule: Rule = next(
        k for k in RULES if object_type_of(k) == r.object_type and metric_of(k) == r.metric
    )
    return Signal(r.region_id, rule, r.object_id, r.baseline, r.current_value, r.impact_amount)


def _state(r: AnomalyRecord, active: bool) -> State:
    status = (r.evidence or {}).get("status")
    if status in ("ok", "unknown", "insufficient", "invalid", "failed"):
        return status
    return "pending" if active else "failed"


class AnomalyService:
    def __init__(
        self,
        queue: JobQueue,
        runtime: RuntimeService,
        queries: ScopedQueries,
        config: DetectionConfig | None = None,
    ) -> None:
        self._queue = queue
        self._runtime = runtime
        self._queries = queries
        self._config = config or load_config()
        self._catalog = load_catalog()

    def _event(
        self, identity: Identity, rows: list[AnomalyRecord], active: set[str]
    ) -> tuple[AnomalyEvent, AnomalyRecord]:
        by_signal = {_signal(r): r for r in rows}
        (merged,) = merge(by_signal)
        lead_row = next((r for r in rows if r.is_lead), by_signal[merged.lead])
        lead = _signal(lead_row)
        window = DateRange(start=lead_row.period_start, end=lead_row.anomaly_date)
        region = REGIONS[lead.region_id]
        labels = self._catalog.dimensions["channel"].values or {}

        def target(s: Signal) -> str:
            if s.object_type == "region":
                return region
            return (
                labels.get(s.object_id, s.object_id) if s.object_type == "channel" else s.object_id
            )

        if lead.rule == "product_refund":
            title = f"{region}{target(lead)}退款率上升"
        elif lead.rule == "region_gmv":
            title = f"{region} GMV 下降"
        else:
            title = f"{region} {target(lead)} GMV 下降"
        signals = []
        for s in merged.signals:
            request = lead_request(identity, s, window)
            signals.append(
                AnomalySignal(
                    id=by_signal[s].anomaly_id,
                    rule=s.rule,
                    rule_name=RULE_NAMES[s.rule],
                    target=target(s),
                    metric=s.metric,
                    before=float(s.baseline),
                    after=float(s.current),
                    impact=float(s.impact),
                    lead=s == lead,
                    question=launch_text(self._catalog, request.metric, window, request.filters),
                )
            )
        event = AnomalyEvent(
            id=lead_row.event_id,
            region_id=lead.region_id,
            region=region,
            title=title,
            start=window.start,
            end=window.end,
            impact=float(merged.impact),
            state=_state(lead_row, lead_row.job_id in active),
            cause=lead_row.cause,
            cause_name=CAUSE_NAMES.get(lead_row.cause or ""),
            signals=signals,
        )
        return event, lead_row

    async def _load(
        self, identity: Identity, *where: Any
    ) -> list[tuple[AnomalyEvent, AnomalyRecord]]:
        async with self._queue.sessions() as session:
            rows = list(
                await session.scalars(
                    select(AnomalyRecord).where(
                        AnomalyRecord.region_id.in_(_visible(identity)), *where
                    )
                )
            )
            active = set(
                await session.scalars(
                    select(JobRecord.job_id).where(
                        JobRecord.kind == PATROL, JobRecord.status.in_(ACTIVE)
                    )
                )
            )
        groups: dict[str, list[AnomalyRecord]] = {}
        for r in rows:
            groups.setdefault(r.event_id, []).append(r)
        # 没有主触发项的残留记录不成事件。
        found = [
            self._event(identity, g, active) for g in groups.values() if any(r.is_lead for r in g)
        ]
        return sorted(found, key=lambda x: (-x[0].impact, x[0].region_id))

    async def overview(self, identity: Identity) -> AnomalyList:
        clock = await self._runtime.business_clock()
        last = latest = None
        async with self._queue.sessions() as session:
            if clock is not None:
                jobs = (
                    select(JobRecord)
                    .where(
                        JobRecord.kind == PATROL,
                        JobRecord.scope.in_({ALL_SCOPE, identity.scope}),
                        JobRecord.payload["clock_version"].as_integer() == clock[1],
                    )
                    .order_by(JobRecord.created_at.desc(), JobRecord.job_id)
                    .limit(1)
                )
                newest = await session.scalar(jobs)
                done = await session.scalar(jobs.where(JobRecord.status == "succeeded"))
                last = _brief(done) if done else None
                if newest and newest.status != "succeeded":
                    latest = _brief(newest)
                end = await session.scalar(
                    select(AnomalyRecord.anomaly_date)
                    .order_by(AnomalyRecord.anomaly_date.desc())
                    .limit(1)
                )
            else:
                end = None
        # 只展示最近一个窗口。进行中的巡检可能已经写入了新窗口。
        window = last.end if last else end
        if latest and end and (window is None or end > window):
            window = end
        events = await self._load(identity, AnomalyRecord.anomaly_date == window) if window else []
        return AnomalyList(
            items=[e for e, _ in events],
            rules=[
                AnomalyRule(
                    key=k,
                    name=RULE_NAMES[k],
                    metric=metric_of(k),
                    rate=float(self._config.rules[k].rate),
                    amount=float(self._config.rules[k].amount),
                )
                for k in RULES
            ],
            last=last,
            latest=latest,
            can_rerun=identity.is_admin,
        )

    async def get(self, identity: Identity, event_id: str) -> AnomalyDetail:
        found = await self._load(identity, AnomalyRecord.event_id == event_id)
        if not found:
            # 不区分不存在和无权查看。
            raise AnomalyNotFoundError("这个异常不存在，或你无权查看。")
        event, lead = found[0]
        stored = dict(lead.evidence or {})
        # 巡检的执行记录和原始查询属于系统，不随异常详情下发。
        stored.pop("runId", None)
        stored.pop("queryIds", None)
        if event.state in ("pending", "failed"):
            return AnomalyDetail(event=event, attribution=None, error=stored.get("error"))
        stored["evidence"] = [
            {k: v for k, v in e.items() if k != "queryIds"} for e in stored.get("evidence", [])
        ]
        return AnomalyDetail(event=event, attribution=stored, error=None)

    async def options(self, identity: Identity) -> AttrOptions:
        today = await self._queries.today(identity)
        window = resolve_range(TimeRange(preset="last_7_days"), today)
        return AttrOptions(
            metrics={m: self._catalog.metrics[m].name for m in ATTR_METRICS},
            filters={
                d: await self._queries.dimension_values(identity, d)
                for d in FILTER_DIMS
                if d != "category"
            },
            data_start=await self._queries.data_start(identity),
            data_end=today - timedelta(days=1),
            default_start=window.start,
            max_days=MAX_ATTR_DAYS,
        )
