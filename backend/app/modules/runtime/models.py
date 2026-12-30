"""会话、消息和内容块表。"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """运行时表基类。"""


class ThreadRecord(Base):
    """会话绑定账号，并记录创建时的数据范围。"""

    __tablename__ = "threads"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('all', 'east', 'south', 'north', 'southwest')", name="ck_threads_scope"
        ),
        {"schema": "app"},
    )

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scope: Mapped[str] = mapped_column(String(32))


class MessageRecord(Base):
    """会话消息。"""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("thread_id", "message_id", name="uq_thread_message"),
        {"schema": "app"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(String(128), ForeignKey("app.threads.id"), index=True)
    message_id: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ContentBlockRecord(Base):
    """自定义内容块。序号保证稳定顺序，编号只在同一会话内唯一。"""

    __tablename__ = "content_blocks"
    __table_args__ = (
        UniqueConstraint("thread_id", "block_id", name="uq_thread_block"),
        ForeignKeyConstraint(
            ["thread_id", "turn_id"],
            ["app.messages.thread_id", "app.messages.message_id"],
            name="fk_content_blocks_turn",
        ),
        {"schema": "app"},
    )

    seq: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    block_id: Mapped[str] = mapped_column(String(160))
    thread_id: Mapped[str] = mapped_column(String(128), ForeignKey("app.threads.id"))
    turn_id: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(256))
    body: Mapped[str] = mapped_column(Text)
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InterruptRecord(Base):
    """当前待恢复的中断。"""

    __tablename__ = "interrupts"
    __table_args__ = {"schema": "app"}

    thread_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("app.threads.id"), primary_key=True
    )
    turn_id: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ClockRecord(Base):
    """统一业务时钟，全表一行。"""

    __tablename__ = "clock"
    __table_args__ = (CheckConstraint("id = 1", name="ck_clock_single_row"), {"schema": "app"})

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    current_date_cn: Mapped[date] = mapped_column(Date)
    version: Mapped[int]
    last_advance_key: Mapped[str | None] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
