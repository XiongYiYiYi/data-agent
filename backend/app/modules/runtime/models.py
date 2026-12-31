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
    text,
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
    # 质量闭环发布的配置版本，未发布过时为空。
    config_version: Mapped[str | None] = mapped_column(String(64))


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


REGION_CHECK = "region_id IN ('east', 'south', 'north', 'southwest')"
JOB_STATUSES = ("queued", "running", "succeeded", "failed")
ANOMALY_OBJECTS = ("region", "channel", "product")
CAUSES = ("stockout", "ad_cut", "quality_issue", "campaign_change", "unknown")
TASK_ACTIONS = ("restock", "adjust_budget", "investigate_quality")
TASK_STATUSES = ("pending", "rejected", "doing", "checking", "done", "archived")


class JobRecord(Base):
    """后台任务。执行时只使用这里记录的数据范围。"""

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_jobs_dedupe_key"),
        CheckConstraint(SCOPE_CHECK, name="ck_jobs_scope"),
        CheckConstraint(_one_of("status", JOB_STATUSES), name="ck_jobs_status"),
        CheckConstraint("attempts >= 0 AND max_attempts > 0", name="ck_jobs_attempts"),
        CheckConstraint(
            "(status = 'running') = (locked_until IS NOT NULL)"
            " AND (status = 'running') = (lease_token IS NOT NULL)",
            name="ck_jobs_lease",
        ),
        Index("ix_jobs_status_run_after", "status", "run_after"),
        Index("ix_jobs_kind_created", "kind", "created_at"),
        {"schema": "app"},
    )

    job_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    kind: Mapped[str] = mapped_column(String(64))
    initiator_id: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int]
    max_attempts: Mapped[int]
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 每次领取换一个令牌，租约过期的执行者无法再写回结果。
    lease_token: Mapped[str | None] = mapped_column(String(32))
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AnomalyRecord(Base):
    """巡检发现的一个触发项。同一事件的触发项共用 event_id。"""

    __tablename__ = "anomalies"
    __table_args__ = (
        UniqueConstraint(
            "region_id",
            "object_type",
            "object_id",
            "metric",
            "anomaly_date",
            name="uq_anomalies_object",
        ),
        UniqueConstraint("anomaly_id", "region_id", name="uq_anomalies_region"),
        CheckConstraint(REGION_CHECK, name="ck_anomalies_region"),
        CheckConstraint(_one_of("object_type", ANOMALY_OBJECTS), name="ck_anomalies_object"),
        CheckConstraint(_one_of("cause", CAUSES), name="ck_anomalies_cause"),
        CheckConstraint("period_start <= anomaly_date", name="ck_anomalies_period"),
        Index("ix_anomalies_event", "event_id"),
        Index("ix_anomalies_date", "anomaly_date"),
        {"schema": "app"},
    )

    anomaly_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(32))
    job_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("app.jobs.job_id", name="fk_anomalies_job")
    )
    region_id: Mapped[str] = mapped_column(String(32))
    object_type: Mapped[str] = mapped_column(String(16))
    object_id: Mapped[str] = mapped_column(String(160))
    metric: Mapped[str] = mapped_column(String(64))
    period_start: Mapped[date] = mapped_column(Date)
    # 检测窗口的最后一天。
    anomaly_date: Mapped[date] = mapped_column(Date)
    baseline: Mapped[Decimal] = mapped_column(Numeric(20, 6))
    current_value: Mapped[Decimal] = mapped_column(Numeric(20, 6))
    impact_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    is_lead: Mapped[bool]
    cause: Mapped[str | None] = mapped_column(String(32))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaskRecord(Base):
    """行动任务。来自巡检异常或工作台的一次归因。"""

    __tablename__ = "tasks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["anomaly_id", "region_id"],
            ["app.anomalies.anomaly_id", "app.anomalies.region_id"],
            name="fk_tasks_anomaly",
        ),
        UniqueConstraint(
            "region_id",
            "object_id",
            "metric",
            "action",
            "time_window",
            "attempt",
            name="uq_tasks_object",
        ),
        UniqueConstraint("idempotency_key", name="uq_tasks_idempotency_key"),
        CheckConstraint(REGION_CHECK, name="ck_tasks_region"),
        CheckConstraint(_one_of("action", TASK_ACTIONS), name="ck_tasks_action"),
        CheckConstraint(_one_of("status", TASK_STATUSES), name="ck_tasks_status"),
        CheckConstraint("attempt IN (0, 1)", name="ck_tasks_attempt"),
        CheckConstraint("version >= 1", name="ck_tasks_version"),
        Index("ix_tasks_object", "region_id", "object_id"),
        {"schema": "app"},
    )

    task_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    anomaly_id: Mapped[str | None] = mapped_column(String(32))
    region_id: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[str] = mapped_column(String(160))
    metric: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    # 形如 2026-12-23/2026-12-29。
    time_window: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int]
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    attempt: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_run_id: Mapped[str | None] = mapped_column(String(32))
    event_id: Mapped[str | None] = mapped_column(String(32))
    parent_id: Mapped[str | None] = mapped_column(String(32))
    onset: Mapped[date | None] = mapped_column(Date)
    confirmed_on: Mapped[date | None] = mapped_column(Date)
    # 创建时保存的参数和依据。
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")


class ClockAdvanceRecord(Base):
    """一次时钟推进。先登记为 pending，数据追加完成后与时钟一起提交。"""

    __tablename__ = "clock_advances"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_clock_advances_key"),
        UniqueConstraint("from_version", name="uq_clock_advances_version"),
        CheckConstraint(_one_of("status", ("pending", "done")), name="ck_clock_advances_status"),
        CheckConstraint("days BETWEEN 1 AND 14", name="ck_clock_advances_days"),
        CheckConstraint("used_days BETWEEN 1 AND 60", name="ck_clock_advances_used"),
        {"schema": "app"},
    )

    advance_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    initiator_id: Mapped[str] = mapped_column(String(64))
    days: Mapped[int]
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date] = mapped_column(Date)
    from_version: Mapped[int]
    # 本次完成后累计推进的天数。
    used_days: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaskRequestRecord(Base):
    """任务写操作的首次结果，供同一幂等键重放。"""

    __tablename__ = "task_requests"
    __table_args__ = {"schema": "app"}

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    region_id: Mapped[str] = mapped_column(String(32))
    response: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DataLoadRecord(Base):
    """最近一次灌入业务数据的真实时间。"""

    __tablename__ = "data_loads"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_data_loads_single_row"),
        {"schema": "app"},
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InterventionRecord(Base):
    """已确认的干预，是后端交给模拟器的唯一输入。"""

    __tablename__ = "intervention_events"
    __table_args__ = (
        UniqueConstraint("task_id", name="uq_intervention_events_task"),
        CheckConstraint(REGION_CHECK, name="ck_intervention_events_region"),
        CheckConstraint(
            _one_of("object_type", ("product", "channel")), name="ck_intervention_events_object"
        ),
        CheckConstraint(_one_of("action", TASK_ACTIONS), name="ck_intervention_events_action"),
        Index("ix_intervention_events_date", "effective_date"),
        {"schema": "app"},
    )

    event_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(32))
    region_id: Mapped[str] = mapped_column(String(32))
    object_type: Mapped[str] = mapped_column(String(16))
    object_id: Mapped[str] = mapped_column(String(160))
    action: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    effective_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EffectCheckRecord(Base):
    """一个任务的效果验证结果，出结果后只追加审核信息。"""

    __tablename__ = "effect_checks"
    __table_args__ = (
        CheckConstraint(REGION_CHECK, name="ck_effect_checks_region"),
        CheckConstraint(
            _one_of("verdict", ("effective", "ineffective", "inconclusive")),
            name="ck_effect_checks_verdict",
        ),
        CheckConstraint(
            "(verdict = 'inconclusive') = (diff_in_diff IS NULL)"
            " AND (verdict = 'inconclusive') = (reason IS NOT NULL)",
            name="ck_effect_checks_result",
        ),
        {"schema": "app"},
    )

    task_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    region_id: Mapped[str] = mapped_column(String(32))
    window_days: Mapped[int]
    verdict: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(16))
    diff_in_diff: Mapped[Decimal | None] = mapped_column(Numeric)
    control_object_ids: Mapped[list[str]] = mapped_column(JSONB)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)
    checked_on: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str | None] = mapped_column(String(64))
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


FAILURE_SOURCES = ("down", "rejected", "invalid", "failed")
FAILURE_CAUSES = ("missing_synonym", "missing_template", "needs_code", "out_of_scope", "not_issue")
FAILURE_STATUSES = ("pending", "drafting", "backlog", "fixed", "manual", "closed")


class FailureCaseRecord(Base):
    """一个失败案例，同一范围内的相同问题合并在一起。"""

    __tablename__ = "failure_cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "scope"],
            ["app.runs.run_id", "app.runs.scope"],
            name="fk_failure_cases_run",
        ),
        CheckConstraint(_one_of("source", FAILURE_SOURCES), name="ck_failure_cases_source"),
        CheckConstraint(_one_of("status", FAILURE_STATUSES), name="ck_failure_cases_status"),
        CheckConstraint(_one_of("confirmed_cause", FAILURE_CAUSES), name="ck_failure_cases_cause"),
        CheckConstraint("occurrences >= 1 AND fail_count >= 0", name="ck_failure_cases_counts"),
        # 收集时按问题加锁去重。回滚后同一问题可能有两条未修复的案例，所以不设唯一约束。
        Index("ix_failure_cases_key", "scope", "fingerprint"),
        {"schema": "app"},
    )

    case_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(32))
    user_id: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    question: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64))
    occurrences: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    confirmed_cause: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    fail_count: Mapped[int]
    # 当时的回答、反馈和执行版本。
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FailureOccurrenceRecord(Base):
    """案例的一次出现。执行编号作主键，保证同一次执行只计一次。"""

    __tablename__ = "failure_occurrences"
    __table_args__ = {"schema": "app"}

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(32), ForeignKey("app.failure_cases.case_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


DRAFT_STATUSES = ("invalid", "pending", "rejected", "approved", "failed", "merged", "reverted")


class ChangeDraftRecord(Base):
    """针对一个失败案例起草的配置变更。"""

    __tablename__ = "change_drafts"
    __table_args__ = (
        CheckConstraint(_one_of("status", DRAFT_STATUSES), name="ck_change_drafts_status"),
        UniqueConstraint("case_id", "seq", name="uq_change_drafts_seq"),
        {"schema": "app"},
    )

    draft_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(32), ForeignKey("app.failure_cases.case_id"))
    seq: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    # 写入回归集的提问，批准前可以改写。
    question: Mapped[str] = mapped_column(Text)
    change: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    reason: Mapped[str] = mapped_column(Text)
    # 校验项、试跑结果、回归期望和失败原因。
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)
    base_version: Mapped[str] = mapped_column(String(64))
    decision_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


RELEASE_STATUSES = ("running", "merged", "failed", "error", "reverted")


class ReleaseRecord(Base):
    """一次发布或回滚，对应一个 PR。"""

    __tablename__ = "releases"
    __table_args__ = (
        CheckConstraint(_one_of("status", RELEASE_STATUSES), name="ck_releases_status"),
        CheckConstraint("kind IN ('change', 'revert')", name="ck_releases_kind"),
        # 同一时间只有一个 PR 在进行。
        Index(
            "uq_releases_running",
            "status",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        {"schema": "app"},
    )

    release_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    draft_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("app.change_drafts.draft_id"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(16))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    # PR 信息、文件差异、回归结果和错误。
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
