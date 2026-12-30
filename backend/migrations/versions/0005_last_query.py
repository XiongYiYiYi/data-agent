"""会话保存上一轮查询

Revision ID: 0005_last_query
Revises: 0004_run_log
Create Date: 2026-12-30 08:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_last_query"
down_revision: str | Sequence[str] | None = "0004_run_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "threads",
        sa.Column("last_query", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="app",
    )


def downgrade() -> None:
    op.drop_column("threads", "last_query", schema="app")
