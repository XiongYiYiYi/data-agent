"""巡检：以固定参数在后台检查近 7 天的数据。"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any

from app.core.content import ApiModel
from app.modules.analysis.anomaly_store import (
    load_series,
    recorded_anomalies,
    save_cause,
    save_events,
)
from app.modules.analysis.attribution import AttrRequest
from app.modules.analysis.detection import DetectionConfig, Signal, detect, load_config
from app.modules.identity.catalog import ALL_SCOPE, REGIONS, Identity
from app.modules.runtime.jobs import SYSTEM, Job, JobQueue, JobStatus, PermanentJobError
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.query import DateRange, TimeRange, resolve_range

PATROL = "patrol"
# 巡检规则变化时递增，让同一份数据重新自动巡检。
PATROL_VERSION = "3"
# 一次巡检里自动归因的总时长，留出余量以免整个任务超时。
ANALYSIS_BUDGET = 240.0

# 对主触发项做归因，返回 (原因, 证据)。
Analyst = Callable[[Identity, AttrRequest, str], Awaitable[tuple[str | None, dict[str, Any]]]]


def lead_request(identity: Identity, lead: Signal, window: DateRange) -> AttrRequest:
    filters = {} if identity.region_name else {"region": REGIONS[lead.region_id]}
    if lead.object_type == "channel":
        labels = load_catalog().dimensions["channel"].values or {}
        filters["channel"] = labels.get(lead.object_id, lead.object_id)
    elif lead.object_type == "product":
        filters["product"] = lead.object_id
    return AttrRequest("gmv" if lead.metric == "gmv" else "refund_rate", window, filters)


class PatrolForbiddenError(Exception):
    pass


class PatrolUnavailableError(Exception):
    pass


class PatrolStatus(ApiModel):
    job_id: str
    trigger: str
    initiator_id: str
    scope: str
    status: JobStatus
    attempts: int
    start: date
    end: date
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class PatrolCreated(ApiModel):
    created: bool
    patrol: PatrolStatus


class LatestPatrol(ApiModel):
    patrol: PatrolStatus | None


def _status(job: Job) -> PatrolStatus:
    return PatrolStatus(
        job_id=job.job_id,
        trigger=job.payload["trigger"],
        initiator_id=job.initiator_id,
        scope=job.scope,
        status=job.status,
        attempts=job.attempts,
        start=job.payload["start"],
        end=job.payload["end"],
        result=job.result,
        error=job.last_error,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


def job_identity(job: Job) -> Identity:
    """按任务记录的范围构造查询身份，与发起人当前的权限无关。"""

    if job.scope == ALL_SCOPE:
        return Identity(job.initiator_id, "巡检", "headquarters")
    if job.scope in REGIONS:
        return Identity(job.initiator_id, "巡检", "region", job.scope)
    raise PermanentJobError(f"未知的数据范围 {job.scope}")


class PatrolService:
    def __init__(
        self,
        queue: JobQueue,
        runtime: RuntimeService,
        queries: ScopedQueries,
        config: DetectionConfig | None = None,
        analyst: Analyst | None = None,
    ) -> None:
        self._analyst = analyst
        self._config = config or load_config()
        self._queue = queue
        self._runtime = runtime
        self._queries = queries

    async def _enqueue(
        self, trigger: str, initiator: str, scope: str, today: date, version: int
    ) -> tuple[Job, bool]:
        window = resolve_range(TimeRange(preset="last_7_days"), today)
        payload = {
            "trigger": trigger,
            "start": window.start,
            "end": window.end,
            "clock_version": version,
        }
        key = (
            f"{PATROL}:{PATROL_VERSION}:{self._config.version}:{today}:{version}"
            if trigger == "auto"
            else None
        )
        return await self._queue.enqueue(
            PATROL, initiator, scope, payload, dedupe_key=key, exclusive="clock_version"
        )

    async def schedule_auto(self) -> Job | None:
        clock = await self._runtime.business_clock()
        if clock is None:
            return None
        job, _ = await self._enqueue("auto", SYSTEM, ALL_SCOPE, *clock)
        return job

    async def rerun(self, identity: Identity) -> PatrolCreated:
        self._require_admin(identity)
        clock = await self._runtime.business_clock()
        if clock is None:
            raise PatrolUnavailableError("业务数据尚未初始化")
        job, created = await self._enqueue("manual", identity.id, identity.scope, *clock)
        return PatrolCreated(created=created, patrol=_status(job))

    async def latest(self, identity: Identity) -> LatestPatrol:
        self._require_admin(identity)
        job = await self._queue.latest(PATROL)
        return LatestPatrol(patrol=_status(job) if job else None)

    @staticmethod
    def _require_admin(identity: Identity) -> None:
        if not identity.is_admin:
            raise PatrolForbiddenError("只有管理员可以管理巡检")

    async def run(self, job: Job) -> dict[str, Any]:
        clock = await self._runtime.business_clock()
        if clock is None or clock[1] != job.payload["clock_version"]:
            raise PermanentJobError("业务数据已更新")
        identity = job_identity(job)
        window = DateRange(start=job.payload["start"], end=job.payload["end"])
        by_name = {name: key for key, name in REGIONS.items()}
        names = await self._queries.dimension_values(identity, "region")
        regions = sorted(by_name[n] for n in names if n in by_name)
        series = await load_series(self._queries, identity, regions, window)
        found = detect(
            self._config,
            series,
            window.start,
            window.end,
            await self._queries.data_start(identity),
            await recorded_anomalies(self._queue, regions, window.start),
        )
        kept = await save_events(self._queue, job, regions, window, found.events)
        extra: dict[str, Any] = {}
        if self._analyst is not None:
            leads = [e.lead for e in found.events if e.region_id not in kept]
            extra["attributed"] = len(kept) + await self._attribute(
                self._analyst, job, identity, window, leads
            )
        return {
            **extra,
            "start": window.start,
            "end": window.end,
            "regions": regions,
            "checked": found.checked,
            "events": len(found.events),
            "signals": sum(len(e.signals) for e in found.events),
            "skipped": [
                {"region": s.region_id, "object_type": s.object_type, "object_id": s.object_id}
                for s in found.skipped
            ],
        }

    async def _attribute(
        self,
        analyst: Analyst,
        job: Job,
        identity: Identity,
        window: DateRange,
        leads: list[Signal],
    ) -> int:
        """逐个归因并立即保存。单个失败不影响检测结果。"""

        deadline = time.monotonic() + ANALYSIS_BUDGET
        done = 0
        for lead in leads:
            cause: str | None = None
            evidence: dict[str, Any] = {"status": "failed", "error": "timeout"}
            left = deadline - time.monotonic()
            if left > 0:
                try:
                    async with asyncio.timeout(left):
                        cause, evidence = await analyst(
                            identity, lead_request(identity, lead, window), job.job_id
                        )
                except TimeoutError:
                    pass
            await save_cause(self._queue, job, lead, window, cause, evidence)
            done += cause is not None
        return done
