"""失败案例

Revision ID: 0012_failure_cases
Revises: 0011_effects
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_failure_cases"
down_revision: str | Sequence[str] | None = "0011_effects"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "failure_cases",
        sa.Column("case_id", sa.String(length=32), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("occurrences", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("confirmed_cause", sa.String(length=32), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("fail_count", sa.Integer(), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("history", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "source IN ('down', 'rejected', 'invalid', 'failed')",
            name="ck_failure_cases_source",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'drafting', 'backlog', 'fixed', 'manual', 'closed')",
            name="ck_failure_cases_status",
        ),
        sa.CheckConstraint(
            "confirmed_cause IN ('missing_synonym', 'missing_template', 'needs_code',"
            " 'out_of_scope', 'not_issue')",
            name="ck_failure_cases_cause",
        ),
        sa.CheckConstraint("occurrences >= 1 AND fail_count >= 0", name="ck_failure_cases_counts"),
        sa.ForeignKeyConstraint(
            ["run_id", "scope"],
            ["app.runs.run_id", "app.runs.scope"],
            name="fk_failure_cases_run",
        ),
        sa.PrimaryKeyConstraint("case_id"),
        schema="app",
    )
    op.create_index(
        "uq_failure_cases_open",
        "failure_cases",
        ["scope", "fingerprint"],
        unique=True,
        schema="app",
        postgresql_where=sa.text("status <> 'fixed'"),
    )
    op.create_table(
        "failure_occurrences",
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("case_id", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["app.failure_cases.case_id"]),
        sa.PrimaryKeyConstraint("run_id"),
        schema="app",
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON app.failure_cases, app.failure_occurrences"
        " TO app_rw"
    )


def downgrade() -> None:
    op.drop_table("failure_occurrences", schema="app")
    op.drop_table("failure_cases", schema="app")
