"""会话、消息和内容块表。"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Numeric,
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
    # 最近一次成功执行的结构化查询，供追问使用。
    last_query: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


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


RUN_STATUSES = (
    "running",
    "succeeded",
    "interrupted",
    "rejected",
    "forbidden",
    "invalid",
    "failed",
    "cancelled",
)
EVENT_KINDS = ("step", "model", "tool", "query")
EVENT_STATUSES = ("ok", "invalid", "forbidden", "error")
SCOPE_CHECK = "scope IN ('all', 'east', 'south', 'north', 'southwest')"


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class RunRecord(Base):
    """一次执行。澄清前后的两次执行用 (thread_id, turn_id) 串起来。"""

    __tablename__ = "runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["thread_id", "turn_id"],
            ["app.messages.thread_id", "app.messages.message_id"],
            name="fk_runs_turn",
        ),
        # 子表通过复合外键继承范围，不能与所属执行不一致。
        UniqueConstraint("run_id", "scope", name="uq_runs_scope"),
        CheckConstraint(SCOPE_CHECK, name="ck_runs_scope"),
        CheckConstraint(_one_of("status", RUN_STATUSES), name="ck_runs_status"),
        CheckConstraint(
            "status NOT IN ('rejected', 'forbidden') OR reject_reason IS NOT NULL",
            name="ck_runs_reject_reason",
        ),
        CheckConstraint("tokens >= 0 AND cost >= 0 AND duration_ms >= 0", name="ck_runs_usage"),
        Index("ix_runs_user_started", "user_id", "started_at"),
        Index("ix_runs_started", "started_at"),
        Index("ix_runs_turn", "thread_id", "turn_id"),
        {"schema": "app"},
    )

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    # 客户端传来的 runId 可能重复，只用于关联。
    client_run_id: Mapped[str | None] = mapped_column(String(128))
    thread_id: Mapped[str] = mapped_column(String(128))
    turn_id: Mapped[str] = mapped_column(String(128))
    user_id: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(32))
    intent: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    reject_reason: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None]
    tokens: Mapped[int]
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    code_version: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))


class RunEventRecord(Base):
    """执行中的一个步骤或调用。"""

    __tablename__ = "run_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "scope"], ["app.runs.run_id", "app.runs.scope"], name="fk_run_events_run"
        ),
        CheckConstraint(_one_of("kind", EVENT_KINDS), name="ck_run_events_kind"),
        CheckConstraint(_one_of("status", EVENT_STATUSES), name="ck_run_events_status"),
        {"schema": "app"},
    )

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    step_no: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    scope: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))
    duration_ms: Mapped[int]
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)


class QueryResultRecord(Base):
    """一次成功查询的条件、语句和结果。"""

    __tablename__ = "query_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "scope"],
            ["app.runs.run_id", "app.runs.scope"],
            name="fk_query_results_run",
        ),
        {"schema": "app"},
    )

    query_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    scope: Mapped[str] = mapped_column(String(32))
    query_spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    sql_text: Mapped[str] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    data_as_of: Mapped[date] = mapped_column(Date)
    semantic_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


FEEDBACK_RATINGS = ("up", "down")


class FeedbackRecord(Base):
    """对一次执行的赞踩。与执行记录共用元数据，才能用复合外键继承范围。"""

    __tablename__ = "feedback"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "scope"],
            ["app.runs.run_id", "app.runs.scope"],
            name="fk_feedback_run",
        ),
        CheckConstraint(_one_of("rating", FEEDBACK_RATINGS), name="ck_feedback_rating"),
        {"schema": "app"},
    )

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope: Mapped[str] = mapped_column(String(32))
    rating: Mapped[str] = mapped_column(String(8))
    comment: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
