"""干预事件和干预真值

Revision ID: 0010_interventions
Revises: 0009_tasks
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_interventions"
down_revision: str | Sequence[str] | None = "0009_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "intervention_events",
        sa.Column("event_id", sa.String(length=32), nullable=False),
        sa.Column("task_id", sa.String(length=32), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("object_type", sa.String(length=16), nullable=False),
        sa.Column("object_id", sa.String(length=160), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "region_id IN ('east', 'south', 'north', 'southwest')",
            name="ck_intervention_events_region",
        ),
        sa.CheckConstraint(
            "object_type IN ('product', 'channel')", name="ck_intervention_events_object"
        ),
        sa.CheckConstraint(
            "action IN ('restock', 'adjust_budget', 'investigate_quality')",
            name="ck_intervention_events_action",
        ),
        sa.PrimaryKeyConstraint("event_id"),
        sa.UniqueConstraint("task_id", name="uq_intervention_events_task"),
        schema="app",
    )
    op.create_index(
        "ix_intervention_events_date", "intervention_events", ["effective_date"], schema="app"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.intervention_events TO app_rw")
    op.execute("GRANT SELECT ON app.intervention_events TO biz_writer")
    op.add_column(
        "sim_runs",
        sa.Column("overrides", postgresql.JSONB(), nullable=False, server_default="{}"),
        schema="eval",
    )
    op.add_column(
        "sim_runs", sa.Column("applied_overrides", postgresql.JSONB(), nullable=True), schema="eval"
    )
    op.create_table(
        "intervention_truth",
        sa.Column("event_id", sa.String(length=32), nullable=False),
        sa.Column("anomaly_id", sa.Integer(), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("delay_days", sa.Integer(), nullable=False),
        sa.Column("recovered_on", sa.Date(), nullable=True),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('effective', 'delayed', 'ineffective', 'rebound')",
            name="ck_intervention_truth_outcome",
        ),
        sa.PrimaryKeyConstraint("event_id"),
        schema="eval",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON eval.intervention_truth TO eval_rw")


def downgrade() -> None:
    op.drop_table("intervention_truth", schema="eval")
    op.drop_column("sim_runs", "applied_overrides", schema="eval")
    op.drop_column("sim_runs", "overrides", schema="eval")
    op.drop_table("intervention_events", schema="app")
