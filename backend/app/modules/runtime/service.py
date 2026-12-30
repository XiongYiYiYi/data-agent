"""会话归属校验和内容块存取。"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.content import ApiModel, ContentBlock, StoredContentBlock
from app.modules.runtime.models import (
    ClockRecord,
    ContentBlockRecord,
    InterruptRecord,
    MessageRecord,
    RunRecord,
    ThreadRecord,
)

# 单个进程同时进行的运行上限，持锁连接池按此配置。
MAX_CONCURRENT_RUNS = 10


class ThreadAccessError(Exception):
    """访问了不属于当前身份的会话。"""


class ThreadBusyError(Exception):
    """同一会话已有运行在进行。"""


class TooManyRunsError(Exception):
    """同时进行的运行已达上限。"""


class DuplicateMessageError(Exception):
    """消息号已存在，首版不支持编辑和重新生成。"""


class ThreadMessage(ApiModel):
    """会话里的一条消息。"""

    id: str
    role: Literal["user", "assistant"]
    content: str


class PendingInterrupt(ApiModel):
    """一个待恢复的 AG-UI 中断。"""

    id: str
    reason: str
    message: str | None = None
    response_schema: dict[str, Any] | None = None


class ThreadInterrupt(ApiModel):
    """会话当前等待恢复的中断及其所属轮次。"""

    turn_id: str
    interrupts: list[PendingInterrupt]


class ThreadRun(ApiModel):
    """会话最近一次执行的状态。"""

    run_id: str
    client_run_id: str | None
    turn_id: str
    status: str
    reason: str | None


class ThreadSnapshot(ApiModel):
    """从数据库读出的会话历史。"""

    thread_id: str
    messages: list[ThreadMessage]
    content_blocks: list[StoredContentBlock]
    interrupt: ThreadInterrupt | None
    running: bool = False
    last_run: ThreadRun | None = None


@dataclass(frozen=True)
class StoredInterrupt:
    """待恢复的中断，附带只在服务端使用的恢复信息。"""

    interrupt: ThreadInterrupt
    internal: dict[str, Any] | None = None


def _lock_key(thread_id: str) -> str:
    return f"thread-run:{thread_id}"


# 只查看锁表，不去抢锁，避免读取会话时挡住新的运行。
_LOCK_HELD = text(
    "SELECT EXISTS (SELECT 1 FROM pg_locks, (SELECT hashtextextended(:key, 0) AS k) h"
    " WHERE locktype = 'advisory' AND granted AND objsubid = 1"
    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    " AND classid::bigint = ((h.k >> 32) & 4294967295)"
    " AND objid::bigint = (h.k & 4294967295))"
)


def _stored_block(record: ContentBlockRecord) -> StoredContentBlock:
    return StoredContentBlock.model_validate(
        {
            "id": record.block_id,
            "seq": record.seq,
            "turn_id": record.turn_id,
            "kind": record.kind,
            "title": record.title,
            "body": record.body,
            "extra": record.extra,
        }
    )


def _interrupt(record: InterruptRecord) -> ThreadInterrupt:
    return ThreadInterrupt.model_validate({**record.payload, "turn_id": record.turn_id})


def _check_access(
    thread: ThreadRecord | None, owner_id: str, scope: str, any_owner: bool = False
) -> ThreadRecord:
    """校验归属，并确认会话产生时的范围没有超出当前权限。"""

    if (
        thread is None
        or (thread.owner_id != owner_id and not any_owner)
        or scope not in ("all", thread.scope)
    ):
        raise ThreadAccessError("无权访问该会话")
    return thread


class RuntimeService:
    """会话与内容块服务。"""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        lock_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self._session_factory = session_factory
        # 持锁使用独立连接池，不会挤占落库所需的连接。
        self._lock_factory = lock_factory
        self._active_runs = 0

    async def business_date(self) -> date | None:
        """读取业务时钟的日期，尚未初始化时为空。"""

        async with self._session_factory() as session:
            return await session.scalar(select(ClockRecord.current_date_cn))

    async def business_clock(self) -> tuple[date, int] | None:
        """业务日期和时钟版本。重新灌数或推进时钟都会增加版本。"""

        async with self._session_factory() as session:
            row = await session.get(ClockRecord, 1)
            return (row.current_date_cn, row.version) if row else None

    async def ensure_thread(self, thread_id: str, owner_id: str, scope: str, now: datetime) -> None:
        """创建会话或校验归属。"""

        async with self._session_factory() as session:
            await session.execute(
                insert(ThreadRecord)
                .values(id=thread_id, owner_id=owner_id, scope=scope, created_at=now)
                .on_conflict_do_nothing(index_elements=[ThreadRecord.id])
            )
            thread = await session.get(ThreadRecord, thread_id)
            await session.commit()
        _check_access(thread, owner_id, scope)

    async def require_owner(self, thread_id: str, owner_id: str, scope: str) -> None:
        """恢复前校验归属，会话不存在同样拒绝。"""

        async with self._session_factory() as session:
            _check_access(await session.get(ThreadRecord, thread_id), owner_id, scope)

    @asynccontextmanager
    async def run_lock(self, thread_id: str) -> AsyncIterator[None]:
        """用事务级咨询锁保证同一会话只有一个运行，进程退出时自动释放。"""

        if self._active_runs >= MAX_CONCURRENT_RUNS:
            raise TooManyRunsError("当前运行的会话过多，请稍后再试")
        self._active_runs += 1
        try:
            async with self._lock_factory() as session:
                locked = await session.scalar(
                    text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": _lock_key(thread_id)},
                )
                if not locked:
                    raise ThreadBusyError("该会话正在运行，请稍后再试")
                try:
                    yield
                finally:
                    await session.rollback()
        finally:
            self._active_runs -= 1

    async def add_user_message(
        self, thread_id: str, message_id: str, content: str, now: datetime
    ) -> None:
        """写入新一轮的用户消息，重复的消息号被拒绝。"""

        async with self._session_factory() as session:
            inserted = await session.scalar(
                insert(MessageRecord)
                .values(
                    thread_id=thread_id,
                    message_id=message_id,
                    role="user",
                    content=content,
                    created_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_thread_message")
                .returning(MessageRecord.id)
            )
            await session.commit()
        if inserted is None:
            raise DuplicateMessageError("消息号已存在，不支持编辑或重新生成")

    async def drop_message(self, thread_id: str, message_id: str) -> None:
        """撤回尚未执行的消息，让客户端可以用同一消息号重试。"""

        async with self._session_factory() as session:
            await session.execute(
                delete(MessageRecord).where(
                    MessageRecord.thread_id == thread_id, MessageRecord.message_id == message_id
                )
            )
            await session.commit()

    @staticmethod
    async def _save_block(
        session: AsyncSession, thread_id: str, turn_id: str, block: ContentBlock, now: datetime
    ) -> StoredContentBlock:
        values = {
            "kind": block.kind,
            "title": block.title,
            "body": block.body,
            "extra": block.extra,
        }
        record = await session.scalar(
            insert(ContentBlockRecord)
            .values(
                thread_id=thread_id,
                block_id=block.id,
                turn_id=turn_id,
                created_at=now,
                **values,
            )
            .on_conflict_do_update(constraint="uq_thread_block", set_=values)
            .returning(ContentBlockRecord)
        )
        assert record is not None
        return _stored_block(record)

    async def save_block(
        self, thread_id: str, turn_id: str, block: ContentBlock, now: datetime
    ) -> StoredContentBlock:
        """在同一会话内按内容块编号幂等写入，重复写入保留原序号。"""

        async with self._session_factory() as session:
            stored = await self._save_block(session, thread_id, turn_id, block, now)
            await session.commit()
        return stored

    async def commit_turn(
        self,
        thread_id: str,
        turn_id: str,
        blocks: Sequence[ContentBlock],
        now: datetime,
        *,
        pause: StoredInterrupt | None = None,
        last_query: dict[str, Any] | None = None,
    ) -> list[StoredContentBlock]:
        """在一个事务里写入本轮内容块、中断状态和上一轮查询。pause 为空时清除中断。"""

        async with self._session_factory() as session:
            stored = [await self._save_block(session, thread_id, turn_id, b, now) for b in blocks]
            await session.execute(
                delete(InterruptRecord).where(InterruptRecord.thread_id == thread_id)
            )
            if pause is not None:
                payload: dict[str, Any] = {
                    "interrupts": [
                        item.model_dump(by_alias=True, exclude_none=True)
                        for item in pause.interrupt.interrupts
                    ],
                    "internal": pause.internal,
                }
                session.add(
                    InterruptRecord(
                        thread_id=thread_id, turn_id=turn_id, payload=payload, updated_at=now
                    )
                )
            if last_query is not None:
                await session.execute(
                    update(ThreadRecord)
                    .where(ThreadRecord.id == thread_id)
                    .values(last_query=last_query)
                )
            await session.commit()
        return stored

    async def has_blocks(self, thread_id: str, ids: Sequence[str]) -> bool:
        async with self._session_factory() as session:
            found = await session.scalar(
                select(ContentBlockRecord.seq)
                .where(
                    ContentBlockRecord.thread_id == thread_id,
                    ContentBlockRecord.block_id.in_(ids),
                )
                .limit(1)
            )
        return found is not None

    async def last_query(self, thread_id: str, owner_id: str, scope: str) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            thread = _check_access(await session.get(ThreadRecord, thread_id), owner_id, scope)
            return thread.last_query

    async def stored_interrupt(self, thread_id: str) -> StoredInterrupt | None:
        async with self._session_factory() as session:
            record = await session.get(InterruptRecord, thread_id)
            if record is None:
                return None
            return StoredInterrupt(_interrupt(record), record.payload.get("internal"))

    async def get_interrupt(self, thread_id: str) -> ThreadInterrupt | None:
        """读取待恢复中断。"""

        async with self._session_factory() as session:
            record = await session.get(InterruptRecord, thread_id)
            return _interrupt(record) if record is not None else None

    async def save_interrupt(
        self, thread_id: str, interrupt: ThreadInterrupt, now: datetime
    ) -> None:
        """保存待恢复中断。"""

        payload = {
            "interrupts": [
                item.model_dump(by_alias=True, exclude_none=True) for item in interrupt.interrupts
            ]
        }
        async with self._session_factory() as session:
            await session.merge(
                InterruptRecord(
                    thread_id=thread_id,
                    turn_id=interrupt.turn_id,
                    payload=payload,
                    updated_at=now,
                )
            )
            await session.commit()

    async def clear_interrupt(self, thread_id: str) -> None:
        """恢复成功后清除中断。"""

        async with self._session_factory() as session:
            await session.execute(
                delete(InterruptRecord).where(InterruptRecord.thread_id == thread_id)
            )
            await session.commit()

    async def load_thread(
        self, thread_id: str, owner_id: str, scope: str, any_owner: bool = False
    ) -> ThreadSnapshot:
        """读取会话、消息、内容块和待处理中断。尚未创建的会话返回空记录。

        any_owner 只给管理员的只读查看使用。
        """

        async with self._session_factory() as session:
            thread = await session.get(ThreadRecord, thread_id)
            if thread is None:
                return ThreadSnapshot(
                    thread_id=thread_id, messages=[], content_blocks=[], interrupt=None
                )
            _check_access(thread, owner_id, scope, any_owner)
            latest = (
                select(RunRecord)
                .where(RunRecord.thread_id == thread_id)
                .order_by(RunRecord.started_at.desc(), RunRecord.run_id)
                .limit(1)
                .execution_options(populate_existing=True)
            )
            before = await session.scalar(latest)
            was_running = before.run_id if before and before.status == "running" else None
            # 先看是否在运行，再读内容，保证读到“未运行”时内容已是最终结果。
            running = bool(await session.scalar(_LOCK_HELD, {"key": _lock_key(thread_id)}))
            last = await session.scalar(latest)
            last_run = None
            if last is not None and scope in ("all", last.scope):
                # 没有持锁却仍是运行中，说明进程中途退出。
                stale = last.status == "running" and not running and last.run_id == was_running
                if last.status == "running" and not stale:
                    running = True
                last_run = ThreadRun(
                    run_id=last.run_id,
                    client_run_id=last.client_run_id,
                    turn_id=last.turn_id,
                    status="failed" if stale else last.status,
                    reason=last.reject_reason,
                )
            messages = (
                await session.scalars(
                    select(MessageRecord)
                    .where(MessageRecord.thread_id == thread_id)
                    .order_by(MessageRecord.id)
                )
            ).all()
            blocks = (
                await session.scalars(
                    select(ContentBlockRecord)
                    .where(ContentBlockRecord.thread_id == thread_id)
                    .order_by(ContentBlockRecord.seq)
                )
            ).all()
            interrupt = await session.get(InterruptRecord, thread_id)
            return ThreadSnapshot(
                thread_id=thread_id,
                messages=[
                    ThreadMessage.model_validate(
                        {"id": item.message_id, "role": item.role, "content": item.content}
                    )
                    for item in messages
                ],
                content_blocks=[_stored_block(item) for item in blocks],
                interrupt=_interrupt(interrupt) if interrupt is not None else None,
                running=running,
                last_run=last_run,
            )
