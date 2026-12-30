"""回答反馈

Revision ID: 0006_feedback
Revises: 0005_last_query
Create Date: 2026-12-30 09:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_feedback"
down_revision: str | Sequence[str] | None = "0005_last_query"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "feedback",
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("rating", sa.String(length=8), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("rating IN ('up', 'down')", name="ck_feedback_rating"),
        sa.ForeignKeyConstraint(
            ["run_id", "scope"], ["app.runs.run_id", "app.runs.scope"], name="fk_feedback_run"
        ),
        sa.PrimaryKeyConstraint("run_id", "user_id"),
        schema="app",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.feedback TO app_rw")


def downgrade() -> None:
    op.drop_table("feedback", schema="app")
