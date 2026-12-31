"""回归发布

Revision ID: 0014_releases
Revises: 0013_change_drafts
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_releases"
down_revision: str | Sequence[str] | None = "0013_change_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "runs", sa.Column("config_version", sa.String(length=64), nullable=True), schema="app"
    )
    op.create_table(
        "releases",
        sa.Column("release_id", sa.String(length=32), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("draft_id", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'merged', 'failed', 'error', 'reverted')",
            name="ck_releases_status",
        ),
        sa.CheckConstraint("kind IN ('change', 'revert')", name="ck_releases_kind"),
        sa.ForeignKeyConstraint(["draft_id"], ["app.change_drafts.draft_id"]),
        sa.PrimaryKeyConstraint("release_id"),
        sa.UniqueConstraint("seq"),
        schema="app",
    )
    op.create_index("ix_app_releases_draft_id", "releases", ["draft_id"], schema="app")
    op.create_index(
        "uq_releases_running",
        "releases",
        ["status"],
        unique=True,
        schema="app",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.releases TO app_rw")


def downgrade() -> None:
    op.drop_table("releases", schema="app")
    op.drop_column("runs", "config_version", schema="app")
