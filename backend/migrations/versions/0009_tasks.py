"""任务状态流转、幂等请求和灌数时间

Revision ID: 0009_tasks
Revises: 0008_clock
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_tasks"
down_revision: str | Sequence[str] | None = "0008_clock"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("tasks", "anomaly_id", nullable=True, schema="app")
    op.drop_constraint("ck_tasks_status", "tasks", schema="app")
    op.create_check_constraint(
        "ck_tasks_status",
        "tasks",
        "status IN ('pending', 'rejected', 'doing', 'checking', 'done', 'archived')",
        schema="app",
    )
    op.add_column("tasks", sa.Column("source_run_id", sa.String(length=32)), schema="app")
    op.add_column("tasks", sa.Column("event_id", sa.String(length=32)), schema="app")
    op.add_column("tasks", sa.Column("parent_id", sa.String(length=32)), schema="app")
    op.add_column("tasks", sa.Column("onset", sa.Date()), schema="app")
    op.add_column("tasks", sa.Column("confirmed_on", sa.Date()), schema="app")
    op.add_column(
        "tasks",
        sa.Column("detail", postgresql.JSONB(), nullable=False, server_default="{}"),
        schema="app",
    )
    op.add_column(
        "tasks",
        sa.Column("history", postgresql.JSONB(), nullable=False, server_default="[]"),
        schema="app",
    )
    op.create_index("ix_tasks_object", "tasks", ["region_id", "object_id"], schema="app")
    op.create_table(
        "task_requests",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("response", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "idempotency_key"),
        schema="app",
    )
    op.create_table(
        "data_loads",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_data_loads_single_row"),
        sa.PrimaryKeyConstraint("id"),
        schema="app",
    )
    # 已有数据的库不知道灌数时间，此前的归因结果一律视为过期。
    op.execute("INSERT INTO app.data_loads SELECT 1, clock_timestamp() FROM app.clock")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON app.task_requests, app.data_loads TO app_rw"
    )


def downgrade() -> None:
    op.drop_table("data_loads", schema="app")
    op.drop_table("task_requests", schema="app")
    op.drop_index("ix_tasks_object", table_name="tasks", schema="app")
    for name in ("history", "detail", "confirmed_on", "onset", "parent_id", "event_id"):
        op.drop_column("tasks", name, schema="app")
    op.drop_column("tasks", "source_run_id", schema="app")
    op.execute("DELETE FROM app.tasks WHERE anomaly_id IS NULL")
    op.execute("UPDATE app.tasks SET status = 'done' WHERE status = 'archived'")
    op.drop_constraint("ck_tasks_status", "tasks", schema="app")
    op.create_check_constraint(
        "ck_tasks_status",
        "tasks",
        "status IN ('pending', 'rejected', 'doing', 'checking', 'done')",
        schema="app",
    )
    op.alter_column("tasks", "anomaly_id", nullable=False, schema="app")
