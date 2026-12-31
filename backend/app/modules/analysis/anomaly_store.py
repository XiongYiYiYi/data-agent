"""读取逐日数据并保存检测结果。"""

from collections.abc import Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.analysis.baseline import BASE_DAYS, KnownAnomaly
from app.modules.analysis.detection import Event, ObjectSeries, Signal
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.runtime.jobs import Job, JobQueue, PermanentJobError
from app.modules.runtime.models import AnomalyRecord, ClockRecord, TaskRecord
from app.modules.runtime.runlog import to_json
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.query import MAX_LIMIT, DateRange

# 筛选条件一次最多接受 50 个值。
MAX_FILTER_VALUES = 50

Key = tuple[str, str, str]


async def daily_rows(
    queries: ScopedQueries,
    identity: Identity,
    region: str,
    dim: str,
    values: Sequence[str],
    metrics: list[str],
    span: DateRange,
) -> list[dict[str, Any]]:
    """按天取一个区域内若干对象的数据，分段保证结果不被截断。"""

    per_call = min(MAX_FILTER_VALUES, MAX_LIMIT // span.days)
    rows: list[dict[str, Any]] = []
    for i in range(0, len(values), per_call):
        batch = list(values[i : i + per_call])
        result = await queries.run(
            identity,
            {
                "metrics": metrics,
                "dimensions": ["time", dim],
                "filters": [
                    {"dimension": "region", "value": REGIONS[region]},
                    {"dimension": dim, "op": "in", "value": batch},
                ],
                "time_range": {"start": span.start, "end": span.end},
                "limit": MAX_LIMIT,
            },
        )
        if result.truncated:
            raise RuntimeError("巡检查询结果被截断")
        rows += result.rows
    return rows


async def load_series(
    queries: ScopedQueries, identity: Identity, regions: Sequence[str], window: DateRange
) -> dict[Key, ObjectSeries]:
    span = DateRange(start=window.start - timedelta(days=BASE_DAYS), end=window.end)
    labels = load_catalog().dimensions["channel"].values or {}
    channels = {label: code for code, label in labels.items()}
    products = await queries.dimension_values(identity, "product")
    series: dict[Key, ObjectSeries] = {}
    for region in regions:
        whole = series[region, "region", region] = ObjectSeries()
        for row in await daily_rows(
            queries, identity, region, "channel", list(channels), ["gmv"], span
        ):
            day, gmv = row["time"], Decimal(row["gmv"])
            key = (region, "channel", channels[row["channel"]])
            series.setdefault(key, ObjectSeries()).gmv[day] = gmv
            whole.gmv[day] = whole.gmv.get(day, Decimal(0)) + gmv
        metrics = ["gmv", "refund_amount"]
        for row in await daily_rows(queries, identity, region, "product", products, metrics, span):
            item = series.setdefault((region, "product", row["product"]), ObjectSeries())
            item.gmv[row["time"]] = Decimal(row["gmv"])
            item.refund[row["time"]] = Decimal(row["refund_amount"])
    return series


async def recorded_anomalies(
    queue: JobQueue, regions: Sequence[str], start: date
) -> list[KnownAnomaly]:
    """在本期开始前结束、且与基期窗口有交集的已记录异常。"""

    async with queue.sessions() as session:
        return await recorded_in(session, regions, start)


async def recorded_in(
    session: AsyncSession, regions: Sequence[str], start: date
) -> list[KnownAnomaly]:
    rows = await session.execute(
        select(
            AnomalyRecord.region_id,
            AnomalyRecord.object_type,
            AnomalyRecord.object_id,
            AnomalyRecord.period_start,
            AnomalyRecord.anomaly_date,
        )
        .distinct()
        .where(
            AnomalyRecord.region_id.in_(regions),
            AnomalyRecord.anomaly_date < start,
            AnomalyRecord.anomaly_date >= start - timedelta(days=BASE_DAYS),
        )
    )
    return [KnownAnomaly(*row) for row in rows]


def _round(value: Decimal, places: str) -> Decimal:
    return value.quantize(Decimal(places), rounding=ROUND_HALF_UP)


async def save_events(
    queue: JobQueue,
    job: Job,
    regions: Sequence[str],
    window: DateRange,
    events: Sequence[Event],
) -> set[str]:
    """覆盖这些区域在该窗口的检测结果，仍存在的触发项沿用原编号。

    同一任务恢复执行时保留已完成的归因，返回这些区域。
    """

    kept: set[str] = set()

    async with queue.holding(job) as session:
        # 锁住时钟行，写入期间不会被重新灌数。
        version = await session.scalar(select(ClockRecord.version).with_for_update(read=True))
        if version != job.payload["clock_version"]:
            raise PermanentJobError("业务数据已更新")
        old = list(
            await session.scalars(
                select(AnomalyRecord).where(
                    AnomalyRecord.region_id.in_(regions),
                    AnomalyRecord.anomaly_date == window.end,
                )
            )
        )
        existing = {(r.region_id, r.object_type, r.object_id, r.metric): r for r in old}
        event_ids = {r.region_id: r.event_id for r in old}
        now = queue.clock.now()
        for event in events:
            if event.region_id not in regions:
                raise PermanentJobError("检测结果超出任务范围")
            event_id = event_ids.get(event.region_id) or uuid4().hex
            for s in event.signals:
                key = (s.region_id, s.object_type, s.object_id, s.metric)
                record = existing.pop(key, None)
                if record is None:
                    record = AnomalyRecord(
                        anomaly_id=uuid4().hex,
                        region_id=s.region_id,
                        object_type=s.object_type,
                        object_id=s.object_id,
                        metric=s.metric,
                        anomaly_date=window.end,
                        created_at=now,
                    )
                    session.add(record)
                places = "0.01" if s.metric == "gmv" else "0.000001"
                values = (
                    _round(s.baseline, places),
                    _round(s.current, places),
                    _round(s.impact, "0.01"),
                )
                resumed = (
                    s == event.lead
                    and record.job_id == job.job_id
                    and record.is_lead
                    and record.period_start == window.start
                    and (record.baseline, record.current_value, record.impact_amount) == values
                    and (record.evidence or {}).get("status") in ("ok", "unknown")
                )
                record.event_id = event_id
                record.job_id = job.job_id
                record.period_start = window.start
                record.baseline, record.current_value, record.impact_amount = values
                record.is_lead = s == event.lead
                if resumed:
                    kept.add(s.region_id)
                else:
                    record.cause = None
                    record.evidence = {}
        stale = [r.anomaly_id for r in existing.values()]
        if stale:
            # 已关联行动任务的异常保留。
            linked = select(TaskRecord.anomaly_id).where(TaskRecord.anomaly_id.in_(stale))
            await session.execute(
                delete(AnomalyRecord).where(
                    AnomalyRecord.anomaly_id.in_(stale), AnomalyRecord.anomaly_id.not_in(linked)
                )
            )
            await session.execute(
                update(AnomalyRecord)
                .where(AnomalyRecord.anomaly_id.in_(stale))
                .values(is_lead=False)
            )
    return kept


async def save_cause(
    queue: JobQueue,
    job: Job,
    lead: Signal,
    window: DateRange,
    cause: str | None,
    evidence: dict[str, Any],
) -> None:
    """把归因结果写到本次巡检的主触发项上。"""

    async with queue.holding(job) as session:
        version = await session.scalar(select(ClockRecord.version).with_for_update(read=True))
        if version != job.payload["clock_version"]:
            raise PermanentJobError("业务数据已更新")
        await session.execute(
            update(AnomalyRecord)
            .where(
                AnomalyRecord.job_id == job.job_id,
                AnomalyRecord.region_id == lead.region_id,
                AnomalyRecord.object_type == lead.object_type,
                AnomalyRecord.object_id == lead.object_id,
                AnomalyRecord.metric == lead.metric,
                AnomalyRecord.anomaly_date == window.end,
                AnomalyRecord.is_lead,
            )
            .values(cause=cause, evidence=to_json(evidence))
        )
