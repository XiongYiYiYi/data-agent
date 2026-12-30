"""执行日志

Revision ID: 0004_run_log
Revises: 0003_auth
Create Date: 2026-12-30 07:57:29.930788

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_run_log"
down_revision: str | Sequence[str] | None = "0003_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "runs",
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("client_run_id", sa.String(length=128), nullable=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("turn_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("intent", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("cost", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("code_version", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.CheckConstraint(
            "scope IN ('all', 'east', 'south', 'north', 'southwest')", name="ck_runs_scope"
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'interrupted', "
            "'rejected', 'forbidden', 'invalid', 'failed', 'cancelled')",
            name="ck_runs_status",
        ),
        sa.CheckConstraint(
            "status NOT IN ('rejected', 'forbidden') OR reject_reason IS NOT NULL",
            name="ck_runs_reject_reason",
        ),
        sa.CheckConstraint("tokens >= 0 AND cost >= 0 AND duration_ms >= 0", name="ck_runs_usage"),
        sa.ForeignKeyConstraint(
            ["thread_id", "turn_id"],
            ["app.messages.thread_id", "app.messages.message_id"],
            name="fk_runs_turn",
        ),
        sa.PrimaryKeyConstraint("run_id"),
        sa.UniqueConstraint("run_id", "scope", name="uq_runs_scope"),
        schema="app",
    )
    op.create_index("ix_runs_started", "runs", ["started_at"], unique=False, schema="app")
    op.create_index("ix_runs_turn", "runs", ["thread_id", "turn_id"], unique=False, schema="app")
    op.create_index(
        "ix_runs_user_started", "runs", ["user_id", "started_at"], unique=False, schema="app"
    )
    op.create_table(
        "query_results",
        sa.Column("query_id", sa.String(length=32), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("query_spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sql_text", sa.Text(), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("data_as_of", sa.Date(), nullable=False),
        sa.Column("semantic_version", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id", "scope"], ["app.runs.run_id", "app.runs.scope"], name="fk_query_results_run"
        ),
        sa.PrimaryKeyConstraint("query_id"),
        schema="app",
    )
    op.create_index(
        op.f("ix_app_query_results_run_id"), "query_results", ["run_id"], unique=False, schema="app"
    )
    op.create_table(
        "run_events",
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("step_no", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("kind IN ('step', 'model', 'tool', 'query')", name="ck_run_events_kind"),
        sa.CheckConstraint(
            "status IN ('ok', 'invalid', 'forbidden', 'error')", name="ck_run_events_status"
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "scope"], ["app.runs.run_id", "app.runs.scope"], name="fk_run_events_run"
        ),
        sa.PrimaryKeyConstraint("run_id", "step_no"),
        schema="app",
    )

    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON app.runs, app.run_events,"
        " app.query_results TO app_rw"
    )


def downgrade() -> None:
    op.drop_table("run_events", schema="app")
    op.drop_index(op.f("ix_app_query_results_run_id"), table_name="query_results", schema="app")
    op.drop_table("query_results", schema="app")
    op.drop_index("ix_runs_user_started", table_name="runs", schema="app")
    op.drop_index("ix_runs_turn", table_name="runs", schema="app")
    op.drop_index("ix_runs_started", table_name="runs", schema="app")
    op.drop_table("runs", schema="app")
