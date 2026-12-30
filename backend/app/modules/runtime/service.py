"""会话归属校验和内容块存取。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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


class ThreadSnapshot(ApiModel):
    """从数据库读出的会话历史。"""

    thread_id: str
    messages: list[ThreadMessage]
    content_blocks: list[StoredContentBlock]
    interrupt: ThreadInterrupt | None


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
                    {"key": f"thread-run:{thread_id}"},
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

    async def save_block(
        self, thread_id: str, turn_id: str, block: ContentBlock, now: datetime
    ) -> StoredContentBlock:
        """在同一会话内按内容块编号幂等写入，重复写入保留原序号。"""

        values = {
            "kind": block.kind,
            "title": block.title,
            "body": block.body,
            "extra": block.extra,
        }
        async with self._session_factory() as session:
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
            stored = _stored_block(record)
            await session.commit()
        return stored

    async def last_query(self, thread_id: str, owner_id: str, scope: str) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            thread = _check_access(await session.get(ThreadRecord, thread_id), owner_id, scope)
            return thread.last_query

    async def save_last_query(self, thread_id: str, query: dict[str, Any]) -> None:
        """调用方须已校验归属并持有会话锁。"""

        async with self._session_factory() as session:
            await session.execute(
                update(ThreadRecord).where(ThreadRecord.id == thread_id).values(last_query=query)
            )
            await session.commit()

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
            )
