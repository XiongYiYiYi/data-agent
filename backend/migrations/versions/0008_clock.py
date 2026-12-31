"""时钟推进记录和模拟数据的生成参数

Revision ID: 0008_clock
Revises: 0007_jobs
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_clock"
down_revision: str | Sequence[str] | None = "0007_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "clock_advances",
        sa.Column("advance_id", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("initiator_id", sa.String(length=64), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=False),
        sa.Column("from_version", sa.Integer(), nullable=False),
        sa.Column("used_days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'done')", name="ck_clock_advances_status"),
        sa.CheckConstraint("days BETWEEN 1 AND 14", name="ck_clock_advances_days"),
        sa.CheckConstraint("used_days BETWEEN 1 AND 60", name="ck_clock_advances_used"),
        sa.PrimaryKeyConstraint("advance_id"),
        sa.UniqueConstraint("idempotency_key", name="uq_clock_advances_key"),
        sa.UniqueConstraint("from_version", name="uq_clock_advances_version"),
        schema="app",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.clock_advances TO app_rw")
    op.create_table(
        "sim_runs",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("seed", sa.BigInteger(), nullable=False),
        sa.Column("origin_date", sa.Date(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("scale", sa.Double(), nullable=False),
        sa.Column("scenario", sa.String(length=32), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_sim_runs_single_row"),
        sa.PrimaryKeyConstraint("id"),
        schema="eval",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON eval.sim_runs TO eval_rw")


def downgrade() -> None:
    op.drop_table("sim_runs", schema="eval")
    op.drop_table("clock_advances", schema="app")
