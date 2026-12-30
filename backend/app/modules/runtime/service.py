"""会话归属校验和内容块存取。"""

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.content import ContentBlock
from app.modules.runtime.models import (
    ContentBlockRecord,
    InterruptRecord,
    MessageRecord,
    ThreadRecord,
)


class ThreadAccessError(Exception):
    """访问了不属于当前身份的会话。"""


class RuntimeService:
    """会话与内容块服务。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def ensure_thread(self, thread_id: str, owner_id: str, now: datetime) -> None:
        """创建会话或校验归属。"""

        async with self._session_factory() as session:
            thread = await session.get(ThreadRecord, thread_id)
            if thread is None:
                session.add(ThreadRecord(id=thread_id, owner_id=owner_id, created_at=now))
                await session.commit()
                return
            if thread.owner_id != owner_id:
                raise ThreadAccessError("无权访问该会话")

    async def require_owner(self, thread_id: str, owner_id: str) -> None:
        """读取前校验归属。"""

        async with self._session_factory() as session:
            thread = await session.get(ThreadRecord, thread_id)
            if thread is None or thread.owner_id != owner_id:
                raise ThreadAccessError("无权访问该会话")

    async def save_message(
        self,
        thread_id: str,
        message_id: str,
        role: str,
        content: str,
        now: datetime,
    ) -> None:
        """按消息号幂等写入。"""

        async with self._session_factory() as session:
            existing = await session.scalar(
                select(MessageRecord).where(
                    MessageRecord.thread_id == thread_id,
                    MessageRecord.message_id == message_id,
                )
            )
            if existing is None:
                session.add(
                    MessageRecord(
                        thread_id=thread_id,
                        message_id=message_id,
                        role=role,
                        content=content,
                        created_at=now,
                    )
                )
            else:
                existing.content = content
            await session.commit()

    async def save_block(self, thread_id: str, block: ContentBlock, now: datetime) -> None:
        """按内容块编号幂等写入。"""

        async with self._session_factory() as session:
            existing = await session.get(ContentBlockRecord, block.id)
            if existing is None:
                session.add(
                    ContentBlockRecord(
                        id=block.id,
                        thread_id=thread_id,
                        kind=block.kind,
                        title=block.title,
                        body=block.body,
                        extra=block.extra,
                        created_at=now,
                    )
                )
            else:
                existing.kind = block.kind
                existing.title = block.title
                existing.body = block.body
                existing.extra = block.extra
            await session.commit()

    async def save_interrupt(self, thread_id: str, payload: dict[str, Any], now: datetime) -> None:
        """保存待恢复中断。"""

        async with self._session_factory() as session:
            existing = await session.get(InterruptRecord, thread_id)
            if existing is None:
                session.add(InterruptRecord(thread_id=thread_id, payload=payload, updated_at=now))
            else:
                existing.payload = payload
                existing.updated_at = now
            await session.commit()

    async def clear_interrupt(self, thread_id: str) -> None:
        """恢复完成后清除中断。"""

        async with self._session_factory() as session:
            await session.execute(
                delete(InterruptRecord).where(InterruptRecord.thread_id == thread_id)
            )
            await session.commit()

    async def load_thread(self, thread_id: str, owner_id: str) -> dict[str, Any]:
        """读取会话、消息、内容块和待处理中断。尚未创建的会话返回空记录。"""

        async with self._session_factory() as session:
            thread = await session.get(ThreadRecord, thread_id)
            if thread is None:
                return {
                    "threadId": thread_id,
                    "messages": [],
                    "contentBlocks": [],
                    "interrupt": None,
                }
            if thread.owner_id != owner_id:
                raise ThreadAccessError("无权访问该会话")
        async with self._session_factory() as session:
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
                    .order_by(ContentBlockRecord.created_at)
                )
            ).all()
            interrupt = await session.get(InterruptRecord, thread_id)
            return {
                "threadId": thread_id,
                "messages": [
                    {
                        "id": item.message_id,
                        "role": item.role,
                        "content": item.content,
                    }
                    for item in messages
                ],
                "contentBlocks": [
                    {
                        "id": item.id,
                        "kind": item.kind,
                        "title": item.title,
                        "body": item.body,
                        "extra": item.extra,
                    }
                    for item in blocks
                ],
                "interrupt": interrupt.payload if interrupt is not None else None,
            }
