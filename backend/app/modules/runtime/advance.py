"""业务时钟推进：串行、幂等，中断后可以补完。规则见 docs/action-spec.md。"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import uuid4

from pydantic import Field
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock
from app.core.content import ApiModel
from app.modules.runtime.models import ClockAdvanceRecord, ClockRecord

logger = logging.getLogger(__name__)

MAX_STEP = 14
MAX_TOTAL = 60

# 把数据从 (起始日) 补到 (目标日) 的前一天，第三个参数是推进前的时钟版本。必须幂等。
Append = Callable[[date, date, int], Awaitable[None]]
# 推进完成后登记巡检，返回巡检任务编号。
FollowUp = Callable[[], Awaitable[str | None]]
# 在推进时钟的同一事务里执行，参数为新的业务日期。
InTransaction = Callable[[AsyncSession, date], Awaitable[None]]


class AdvanceError(Exception):
    """当前不能推进。"""


class DataUnavailableError(AdvanceError):
    """数据源确定无法追加，且没有写入任何数据。"""


def check_step(used: int, days: int) -> Literal["ok", "invalid", "exceeded"]:
    if not 1 <= days <= MAX_STEP:
        return "invalid"
    return "exceeded" if used + days > MAX_TOTAL else "ok"


async def used_days(session: AsyncSession) -> int:
    """已推进的天数，含尚未完成的一次。"""

    return await session.scalar(select(func.coalesce(func.sum(ClockAdvanceRecord.days), 0))) or 0


class AdvanceBody(ApiModel):
    days: int = Field(ge=1, le=MAX_STEP, strict=True, description="推进天数")


class Advance(ApiModel):
    id: str
    initiator_id: str
    days: int
    from_date: date
    to_date: date
    used_days: int
    patrol_job_id: str | None
    created_at: datetime


class ClockState(ApiModel):
    today: date
    version: int
    used_days: int
    remaining_days: int
    max_step: int
    last_date: date = Field(description="最晚可以推进到的日期")
    history: list[Advance]


def _view(r: ClockAdvanceRecord) -> Advance:
    return Advance(
        id=r.advance_id,
        initiator_id=r.initiator_id,
        days=r.days,
        from_date=r.from_date,
        to_date=r.to_date,
        used_days=r.used_days,
        patrol_job_id=r.result.get("patrol_job_id"),
        created_at=r.created_at,
    )


class ClockService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        clock: Clock,
        append: Append,
        follow_up: FollowUp,
        in_transaction: InTransaction | None = None,
    ) -> None:
        self._in_transaction = in_transaction
        self._sessions = sessions
        self._clock = clock
        self._append = append
        self._follow_up = follow_up
        self._local = asyncio.Lock()

    @asynccontextmanager
    async def _serial(self) -> AsyncIterator[None]:
        # 进程内先排队，只让一个请求占用连接等数据库锁。
        async with self._local, self._sessions() as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended('clock-advance', 0))")
            )
            yield

    async def state(self) -> ClockState:
        async with self._sessions() as session:
            clock = await session.get(ClockRecord, 1)
            if clock is None:
                raise AdvanceError("业务数据尚未初始化")
            rows = list(
                await session.scalars(
                    select(ClockAdvanceRecord)
                    .where(ClockAdvanceRecord.status == "done")
                    .order_by(ClockAdvanceRecord.from_version.desc())
                )
            )
        used = sum(r.days for r in rows)
        left = MAX_TOTAL - used
        return ClockState(
            today=clock.current_date_cn,
            version=clock.version,
            used_days=used,
            remaining_days=left,
            max_step=MAX_STEP,
            last_date=clock.current_date_cn + timedelta(days=left),
            history=[_view(r) for r in rows],
        )

    async def resume(self) -> bool:
        """补完中断的推进或漏登记的巡检，返回是否做了补救。"""

        async with self._sessions() as session:
            if await self._pending(session) is None and await self._unfinished(session) is None:
                return False
        async with self._serial():
            return await self._resume()

    @staticmethod
    async def _unfinished(session: AsyncSession) -> ClockAdvanceRecord | None:
        """当前时钟对应的推进已提交，但还没登记巡检。"""

        record = await session.scalar(
            select(ClockAdvanceRecord)
            .join(ClockRecord, ClockRecord.version == ClockAdvanceRecord.from_version + 1)
            .where(ClockAdvanceRecord.status == "done")
        )
        return record if record and "patrol_job_id" not in record.result else None

    @staticmethod
    async def _pending(session: AsyncSession) -> ClockAdvanceRecord | None:
        return await session.scalar(
            select(ClockAdvanceRecord).where(ClockAdvanceRecord.status == "pending")
        )

    async def _resume(self) -> bool:
        async with self._sessions() as session:
            record = await self._pending(session)
            left = None if record else await self._unfinished(session)
        if left is not None:
            await self._after(left)
            return True
        if record is None:
            return False
        await self._finish(record)
        return True

    async def advance(self, initiator: str, days: int, key: str) -> Advance:
        if check_step(0, days) == "invalid":
            raise AdvanceError(f"每次可推进 1–{MAX_STEP} 天")
        async with self._serial():
            await self._resume()
            async with self._sessions() as session, session.begin():
                clock = await session.get(ClockRecord, 1, with_for_update=True)
                if clock is None:
                    raise AdvanceError("业务数据尚未初始化")
                record = await session.scalar(
                    select(ClockAdvanceRecord).where(ClockAdvanceRecord.idempotency_key == key)
                )
                if record is None:
                    used = await used_days(session)
                    if check_step(used, days) == "exceeded":
                        raise AdvanceError(
                            f"累计最多推进 {MAX_TOTAL} 天，还剩 {MAX_TOTAL - used} 天"
                        )
                    record = ClockAdvanceRecord(
                        advance_id=uuid4().hex,
                        idempotency_key=key,
                        initiator_id=initiator,
                        days=days,
                        from_date=clock.current_date_cn,
                        to_date=clock.current_date_cn + timedelta(days=days),
                        from_version=clock.version,
                        used_days=used + days,
                        status="pending",
                        result={},
                        created_at=self._clock.now(),
                    )
                    session.add(record)
                elif record.days != days:
                    raise AdvanceError("同一个幂等键已用于其他请求")
            if record.status == "pending":
                return await self._finish(record)
            return _view(record)

    async def _finish(self, record: ClockAdvanceRecord) -> Advance:
        try:
            await self._append(record.from_date, record.to_date, record.from_version)
        except DataUnavailableError:
            async with self._sessions() as session, session.begin():
                stale = await session.get(ClockAdvanceRecord, record.advance_id)
                if stale is not None:
                    await session.delete(stale)
            raise
        async with self._sessions() as session, session.begin():
            clock = await session.get(ClockRecord, 1, with_for_update=True)
            held = await session.get(ClockAdvanceRecord, record.advance_id)
            if clock is None or held is None or clock.version != record.from_version:
                raise AdvanceError("业务数据已更新")
            now = self._clock.now()
            clock.current_date_cn = record.to_date
            clock.version += 1
            clock.last_advance_key = record.idempotency_key
            clock.updated_at = now
            held.status, held.finished_at = "done", now
            if self._in_transaction:
                await self._in_transaction(session, record.to_date)
        return await self._after(held)

    async def _after(self, record: ClockAdvanceRecord) -> Advance:
        try:
            job_id = await self._follow_up()
        except Exception:
            # 时钟已经推进，巡检可由管理员手动重跑。
            logger.exception("推进时钟后登记巡检失败")
            return _view(record)
        record.result = {**record.result, "patrol_job_id": job_id}
        async with self._sessions() as session, session.begin():
            await session.execute(
                update(ClockAdvanceRecord)
                .where(ClockAdvanceRecord.advance_id == record.advance_id)
                .values(result=record.result)
            )
        return _view(record)
