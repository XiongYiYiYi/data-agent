"""效果验证结果

Revision ID: 0011_effects
Revises: 0010_interventions
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_effects"
down_revision: str | Sequence[str] | None = "0010_interventions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "effect_checks",
        sa.Column("task_id", sa.String(length=32), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("window_days", sa.Integer(), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=True),
        sa.Column("diff_in_diff", sa.Numeric(), nullable=True),
        sa.Column("control_object_ids", postgresql.JSONB(), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("checked_on", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "region_id IN ('east', 'south', 'north', 'southwest')",
            name="ck_effect_checks_region",
        ),
        sa.CheckConstraint(
            "verdict IN ('effective', 'ineffective', 'inconclusive')",
            name="ck_effect_checks_verdict",
        ),
        sa.CheckConstraint(
            "(verdict = 'inconclusive') = (diff_in_diff IS NULL)"
            " AND (verdict = 'inconclusive') = (reason IS NOT NULL)",
            name="ck_effect_checks_result",
        ),
        sa.PrimaryKeyConstraint("task_id"),
        schema="app",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.effect_checks TO app_rw")


def downgrade() -> None:
    op.drop_table("effect_checks", schema="app")
