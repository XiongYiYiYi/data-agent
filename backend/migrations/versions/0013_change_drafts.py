"""变更草稿

Revision ID: 0013_change_drafts
Revises: 0012_failure_cases
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_change_drafts"
down_revision: str | Sequence[str] | None = "0012_failure_cases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "change_drafts",
        sa.Column("draft_id", sa.String(length=32), nullable=False),
        sa.Column("case_id", sa.String(length=32), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("change", postgresql.JSONB(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("base_version", sa.String(length=64), nullable=False),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('invalid', 'pending', 'rejected', 'approved', 'failed', 'merged',"
            " 'reverted')",
            name="ck_change_drafts_status",
        ),
        sa.ForeignKeyConstraint(["case_id"], ["app.failure_cases.case_id"]),
        sa.PrimaryKeyConstraint("draft_id"),
        sa.UniqueConstraint("case_id", "seq", name="uq_change_drafts_seq"),
        schema="app",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.change_drafts TO app_rw")


def downgrade() -> None:
    op.drop_table("change_drafts", schema="app")
