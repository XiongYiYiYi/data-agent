"""后台任务、异常和行动任务

Revision ID: 0007_jobs
Revises: 0006_feedback
Create Date: 2026-12-30 11:59:28

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_jobs"
down_revision: str | Sequence[str] | None = "0006_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("job_id", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("initiator_id", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_token", sa.String(length=32), nullable=True),
        sa.Column("dedupe_key", sa.String(length=200), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'running') = (locked_until IS NOT NULL) AND (status = "
            "'running') = (lease_token IS NOT NULL)",
            name="ck_jobs_lease",
        ),
        sa.CheckConstraint(
            "scope IN ('all', 'east', 'south', 'north', 'southwest')", name="ck_jobs_scope"
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_jobs_status"
        ),
        sa.CheckConstraint("attempts >= 0 AND max_attempts > 0", name="ck_jobs_attempts"),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint("dedupe_key", name="uq_jobs_dedupe_key"),
        schema="app",
    )
    op.create_index(
        "ix_jobs_kind_created", "jobs", ["kind", "created_at"], unique=False, schema="app"
    )
    op.create_index(
        "ix_jobs_status_run_after", "jobs", ["status", "run_after"], unique=False, schema="app"
    )
    op.create_table(
        "anomalies",
        sa.Column("anomaly_id", sa.String(length=32), nullable=False),
        sa.Column("event_id", sa.String(length=32), nullable=False),
        sa.Column("job_id", sa.String(length=32), nullable=True),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("object_type", sa.String(length=16), nullable=False),
        sa.Column("object_id", sa.String(length=160), nullable=False),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("anomaly_date", sa.Date(), nullable=False),
        sa.Column("baseline", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("current_value", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("impact_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("is_lead", sa.Boolean(), nullable=False),
        sa.Column("cause", sa.String(length=32), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "cause IN ('stockout', 'ad_cut', 'quality_issue', 'campaign_change', 'unknown')",
            name="ck_anomalies_cause",
        ),
        sa.CheckConstraint(
            "object_type IN ('region', 'channel', 'product')", name="ck_anomalies_object"
        ),
        sa.CheckConstraint(
            "region_id IN ('east', 'south', 'north', 'southwest')", name="ck_anomalies_region"
        ),
        sa.CheckConstraint("period_start <= anomaly_date", name="ck_anomalies_period"),
        sa.ForeignKeyConstraint(["job_id"], ["app.jobs.job_id"], name="fk_anomalies_job"),
        sa.PrimaryKeyConstraint("anomaly_id"),
        sa.UniqueConstraint("anomaly_id", "region_id", name="uq_anomalies_region"),
        sa.UniqueConstraint(
            "region_id",
            "object_type",
            "object_id",
            "metric",
            "anomaly_date",
            name="uq_anomalies_object",
        ),
        schema="app",
    )
    op.create_index("ix_anomalies_date", "anomalies", ["anomaly_date"], unique=False, schema="app")
    op.create_index("ix_anomalies_event", "anomalies", ["event_id"], unique=False, schema="app")
    op.create_table(
        "tasks",
        sa.Column("task_id", sa.String(length=32), nullable=False),
        sa.Column("anomaly_id", sa.String(length=32), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("object_id", sa.String(length=160), nullable=False),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("time_window", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('restock', 'adjust_budget', 'investigate_quality')", name="ck_tasks_action"
        ),
        sa.CheckConstraint(
            "region_id IN ('east', 'south', 'north', 'southwest')", name="ck_tasks_region"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'rejected', 'doing', 'checking', 'done')", name="ck_tasks_status"
        ),
        sa.CheckConstraint("attempt IN (0, 1)", name="ck_tasks_attempt"),
        sa.CheckConstraint("version >= 1", name="ck_tasks_version"),
        sa.ForeignKeyConstraint(
            ["anomaly_id", "region_id"],
            ["app.anomalies.anomaly_id", "app.anomalies.region_id"],
            name="fk_tasks_anomaly",
        ),
        sa.PrimaryKeyConstraint("task_id"),
        sa.UniqueConstraint("idempotency_key", name="uq_tasks_idempotency_key"),
        sa.UniqueConstraint(
            "region_id",
            "object_id",
            "metric",
            "action",
            "time_window",
            "attempt",
            name="uq_tasks_object",
        ),
        schema="app",
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON app.jobs, app.anomalies, app.tasks TO app_rw"
    )


def downgrade() -> None:
    for name in ("tasks", "anomalies", "jobs"):
        op.drop_table(name, schema="app")
