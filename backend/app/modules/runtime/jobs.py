"""基于 PostgreSQL 的后台任务队列。处理器由 main 注册。"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock
from app.modules.runtime.models import JobRecord
from app.modules.runtime.runlog import to_json

logger = logging.getLogger(__name__)

JobStatus = Literal["queued", "running", "succeeded", "failed"]
ACTIVE = ("queued", "running")
SYSTEM = "system"


@dataclass(frozen=True)
class Job:
    job_id: str
    kind: str
    initiator_id: str
    scope: str
    payload: dict[str, Any]
    status: JobStatus
    attempts: int
    max_attempts: int
    run_after: datetime
    locked_until: datetime | None
    lease_token: str | None
    result: dict[str, Any] | None
    last_error: str | None
    created_at: datetime
    finished_at: datetime | None


Handler = Callable[[Job], Awaitable[dict[str, Any]]]


class PermanentJobError(Exception):
    """重试也不会成功的错误，任务直接失败。"""


class LeaseLostError(Exception):
    """租约已被别人接手或任务已作废。"""


def _job(r: JobRecord) -> Job:
    return Job(**{name: getattr(r, name) for name in Job.__dataclass_fields__})


@dataclass(frozen=True)
class JobPolicy:
    lease: timedelta = timedelta(seconds=60)
    # 第 n 次失败后等待 retry_delay × 2^(n-1)。
    retry_delay: timedelta = timedelta(seconds=5)
    timeout: float = 300
    poll: float = 2


class JobQueue:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        clock: Clock,
        policy: JobPolicy | None = None,
    ) -> None:
        self.sessions = sessions
        self.clock = clock
        self.policy = policy or JobPolicy()

    async def enqueue(
        self,
        kind: str,
        initiator_id: str,
        scope: str,
        payload: Mapping[str, Any],
        *,
        dedupe_key: str | None = None,
        exclusive: str | None = None,
        max_attempts: int = 3,
    ) -> tuple[Job, bool]:
        """返回任务和是否新建。

        dedupe_key 永久去重，但已失败的任务会让出去重键。exclusive 给出 payload 中的字段名：
        同类任务同时只允许一个未完成，该字段不同的旧任务会被作废。
        """

        async with self.sessions() as session, session.begin():
            # 同类任务的入队串行执行。
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"jobs:{kind}"},
            )
            now = self.clock.now()
            body = to_json(dict(payload))
            if exclusive is not None:
                active = await session.scalars(
                    select(JobRecord)
                    .where(JobRecord.kind == kind, JobRecord.status.in_(ACTIVE))
                    .with_for_update()
                )
                for old in active:
                    if old.payload.get(exclusive) == body.get(exclusive):
                        return _job(old), False
                    old.status, old.last_error, old.finished_at = "failed", "Superseded", now
                    old.locked_until = old.lease_token = None
                await session.flush()
            if dedupe_key is not None:
                found = await session.scalar(
                    select(JobRecord).where(JobRecord.dedupe_key == dedupe_key)
                )
                if found and found.status != "failed":
                    return _job(found), False
                if found:
                    found.dedupe_key = None
                    await session.flush()
            record = JobRecord(
                job_id=uuid4().hex,
                kind=kind,
                initiator_id=initiator_id,
                scope=scope,
                payload=body,
                status="queued",
                attempts=0,
                max_attempts=max_attempts,
                run_after=now,
                dedupe_key=dedupe_key,
                created_at=now,
            )
            session.add(record)
            await session.flush()
            return _job(record), True

    async def get(self, job_id: str) -> Job | None:
        async with self.sessions() as session:
            record = await session.get(JobRecord, job_id)
            return _job(record) if record else None

    async def latest(self, kind: str) -> Job | None:
        async with self.sessions() as session:
            record = await session.scalar(
                select(JobRecord)
                .where(JobRecord.kind == kind)
                .order_by(JobRecord.created_at.desc(), JobRecord.job_id)
                .limit(1)
            )
            return _job(record) if record else None

    async def claim(self, kinds: list[str]) -> Job | None:
        """领取一个到期任务，或接手租约已过期的任务。"""

        now = self.clock.now()
        expired = and_(JobRecord.status == "running", JobRecord.locked_until <= now)
        async with self.sessions() as session, session.begin():
            await session.execute(
                update(JobRecord)
                .where(expired, JobRecord.attempts >= JobRecord.max_attempts)
                .values(
                    status="failed",
                    locked_until=None,
                    lease_token=None,
                    last_error="LeaseExpired",
                    finished_at=now,
                )
            )
            record = await session.scalar(
                select(JobRecord)
                .where(
                    JobRecord.kind.in_(kinds),
                    or_(and_(JobRecord.status == "queued", JobRecord.run_after <= now), expired),
                )
                .order_by(JobRecord.run_after, JobRecord.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if record is None:
                return None
            record.status = "running"
            record.attempts += 1
            record.locked_until = now + self.policy.lease
            record.lease_token = uuid4().hex
            return _job(record)

    async def _update_held(self, job: Job, **values: Any) -> bool:
        """只有仍持有租约的执行者能修改任务。"""

        async with self.sessions() as session, session.begin():
            done = await session.scalar(
                update(JobRecord)
                .where(
                    JobRecord.job_id == job.job_id,
                    JobRecord.status == "running",
                    JobRecord.lease_token == job.lease_token,
                )
                .values(**values)
                .returning(JobRecord.job_id)
            )
            return done is not None

    @asynccontextmanager
    async def holding(self, job: Job) -> AsyncIterator[AsyncSession]:
        """在持有租约的前提下开一个事务，供处理器写入业务结果。"""

        async with self.sessions() as session, session.begin():
            held = await session.scalar(
                select(JobRecord.job_id)
                .where(
                    JobRecord.job_id == job.job_id,
                    JobRecord.status == "running",
                    JobRecord.lease_token == job.lease_token,
                )
                .with_for_update()
            )
            if held is None:
                raise LeaseLostError(job.job_id)
            yield session

    async def renew(self, job: Job) -> bool:
        return await self._update_held(job, locked_until=self.clock.now() + self.policy.lease)

    async def succeed(self, job: Job, result: Mapping[str, Any]) -> bool:
        return await self._update_held(
            job,
            status="succeeded",
            result=to_json(dict(result)),
            last_error=None,
            locked_until=None,
            lease_token=None,
            finished_at=self.clock.now(),
        )

    async def fail(self, job: Job, error: str, *, retry: bool = True) -> bool:
        now = self.clock.now()
        values: dict[str, Any] = {"last_error": error, "locked_until": None, "lease_token": None}
        if retry and job.attempts < job.max_attempts:
            delay = self.policy.retry_delay * 2 ** (job.attempts - 1)
            values |= {"status": "queued", "run_after": now + delay}
        else:
            values |= {"status": "failed", "finished_at": now}
        return await self._update_held(job, **values)

    async def release(self, job: Job) -> bool:
        """停机时放回队列，不计入尝试次数。"""

        return await self._update_held(
            job,
            status="queued",
            attempts=job.attempts - 1,
            run_after=self.clock.now(),
            locked_until=None,
            lease_token=None,
        )


class JobWorker:
    """在当前进程里逐个执行任务。首次 wake 时才开始轮询。"""

    def __init__(self, queue: JobQueue, handlers: Mapping[str, Handler]) -> None:
        self.queue = queue
        self.handlers = dict(handlers)
        self._wake = asyncio.Event()
        self._loop: asyncio.Task[None] | None = None
        self._closed = False

    @property
    def awake(self) -> bool:
        return self._loop is not None and not self._loop.done()

    def wake(self) -> None:
        if self._closed:
            return
        self._wake.set()
        if self._loop is None or self._loop.done():
            self._loop = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._closed = True
        if self._loop:
            self._loop.cancel()
            await asyncio.wait({self._loop})

    async def _run(self) -> None:
        while not self._closed:
            self._wake.clear()
            try:
                while not self._closed and await self.run_once():
                    pass
            except Exception:
                logger.exception("后台任务轮询失败")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self.queue.policy.poll)

    async def run_once(self) -> bool:
        """执行一个任务，没有可执行的任务时返回 False。"""

        job = await self.queue.claim(list(self.handlers))
        if job is None:
            return False
        work = asyncio.ensure_future(self.handlers[job.kind](job))
        keeper = asyncio.create_task(self._keep(job, work))
        try:
            async with asyncio.timeout(self.queue.policy.timeout):
                result = await work
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current and current.cancelling():
                try:
                    await asyncio.shield(self.queue.release(job))
                except Exception:
                    # 放回失败时等租约过期后由别人接手。
                    logger.exception("后台任务 %s 放回队列失败", job.job_id)
                raise
            if keeper.done():
                # 租约已被别人接手。
                logger.warning("后台任务 %s 的租约已失效", job.job_id)
            else:
                await self.queue.fail(job, "CancelledError")
        except Exception as exc:
            logger.exception(
                "后台任务 %s（%s）第 %d 次执行失败", job.job_id, job.kind, job.attempts
            )
            # 与执行日志一致，只记异常类型。
            retry = not isinstance(exc, PermanentJobError)
            await self.queue.fail(job, type(exc).__name__, retry=retry)
        else:
            try:
                await self.queue.succeed(job, result)
            except Exception as exc:
                logger.exception("后台任务 %s 写回结果失败", job.job_id)
                await self.queue.fail(job, type(exc).__name__)
        finally:
            keeper.cancel()
            await asyncio.wait({keeper})
        return True

    async def _keep(self, job: Job, work: asyncio.Future[Any]) -> None:
        lease = self.queue.policy.lease.total_seconds()
        loop = asyncio.get_running_loop()
        renewed = loop.time()
        while True:
            await asyncio.sleep(lease / 3)
            try:
                held = await self.queue.renew(job)
                renewed = loop.time()
            except Exception:
                logger.exception("后台任务 %s 续租失败", job.job_id)
                held = loop.time() - renewed < lease
            if not held:
                work.cancel()
                return
