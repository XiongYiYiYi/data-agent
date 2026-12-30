"""骨架：分 schema 创建应用表，并写入两个测试身份。

Revision ID: 0001_skeleton
Revises:
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_skeleton"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS biz")
    op.execute("CREATE SCHEMA IF NOT EXISTS app")
    op.execute("CREATE SCHEMA IF NOT EXISTS eval")
    op.execute("CREATE SCHEMA IF NOT EXISTS checkpoint")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "users",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        schema="app",
    )
    op.create_table(
        "threads",
        sa.Column("id", sa.String(length=128), primary_key=True),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="app",
    )
    op.create_index("ix_app_threads_owner_id", "threads", ["owner_id"], schema="app")
    op.create_table(
        "messages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("message_id", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["thread_id"], ["app.threads.id"]),
        sa.UniqueConstraint("thread_id", "message_id", name="uq_thread_message"),
        schema="app",
    )
    op.create_index("ix_app_messages_thread_id", "messages", ["thread_id"], schema="app")
    op.create_table(
        "content_blocks",
        sa.Column("seq", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("block_id", sa.String(length=160), nullable=False),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("turn_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("extra", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["thread_id"], ["app.threads.id"]),
        sa.ForeignKeyConstraint(
            ["thread_id", "turn_id"],
            ["app.messages.thread_id", "app.messages.message_id"],
            name="fk_content_blocks_turn",
        ),
        sa.UniqueConstraint("thread_id", "block_id", name="uq_thread_block"),
        schema="app",
    )
    op.create_table(
        "interrupts",
        sa.Column("thread_id", sa.String(length=128), primary_key=True),
        sa.Column("turn_id", sa.String(length=128), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["thread_id"], ["app.threads.id"]),
        schema="app",
    )
    op.create_table(
        "schema_marker",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("note", sa.String(length=64), nullable=False),
        schema="biz",
    )
    op.create_table(
        "schema_marker",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("note", sa.String(length=64), nullable=False),
        schema="eval",
    )
    op.execute(
        "INSERT INTO app.users (id, display_name, role) VALUES "
        "('hq', '总部测试账号', 'headquarters'), "
        "('east', '华东测试账号', 'region')"
    )
    op.execute("INSERT INTO biz.schema_marker (id, note) VALUES (1, 'biz')")
    op.execute("INSERT INTO eval.schema_marker (id, note) VALUES (1, 'eval')")


def downgrade() -> None:
    op.drop_table("interrupts", schema="app")
    op.drop_table("content_blocks", schema="app")
    op.drop_table("messages", schema="app")
    op.drop_table("threads", schema="app")
    op.drop_table("users", schema="app")
    op.drop_table("schema_marker", schema="eval")
    op.drop_table("schema_marker", schema="biz")
