"""模拟数据：业务表、评测真值和业务时钟

Revision ID: 0002_sim_data
Revises: 0001_skeleton
Create Date: 2026-12-30

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_sim_data"
down_revision: str | Sequence[str] | None = "0001_skeleton"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "clock",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("current_date_cn", sa.Date(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("last_advance_key", sa.String(length=128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_clock_single_row"),
        sa.PrimaryKeyConstraint("id"),
        schema="app",
    )
    op.create_table(
        "products",
        sa.Column("product_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("list_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("unit_cost", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.CheckConstraint("list_price > 0 AND unit_cost >= 0", name="ck_products_price"),
        sa.PrimaryKeyConstraint("product_id"),
        schema="biz",
    )
    op.create_table(
        "regions",
        sa.Column("region_id", sa.String(length=32), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("region_id"),
        sa.UniqueConstraint("name"),
        schema="biz",
    )
    op.create_table(
        "ad_budgets",
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("channel", sa.String(length=16), autoincrement=False, nullable=False),
        sa.Column("effective_from", sa.Date(), autoincrement=False, nullable=False),
        sa.Column("daily_budget", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.CheckConstraint(
            "channel IN ('app', 'mini_program', 'web')", name="ck_ad_budgets_channel"
        ),
        sa.CheckConstraint("daily_budget >= 0", name="ck_ad_budgets_amount"),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("region_id", "channel", "effective_from"),
        schema="biz",
    )
    op.create_table(
        "ad_spend_daily",
        sa.Column("stat_date", sa.Date(), autoincrement=False, nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("channel", sa.String(length=16), autoincrement=False, nullable=False),
        sa.Column("spend_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.CheckConstraint("channel IN ('app', 'mini_program', 'web')", name="ck_ad_spend_channel"),
        sa.CheckConstraint("spend_amount >= 0", name="ck_ad_spend_amount"),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("stat_date", "region_id", "channel"),
        schema="biz",
    )
    op.create_index(
        "ix_ad_spend_region_date",
        "ad_spend_daily",
        ["region_id", "stat_date"],
        unique=False,
        schema="biz",
    )
    op.create_table(
        "campaigns",
        sa.Column("campaign_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("campaign_group", sa.String(length=64), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=True),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("product_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "channel IN ('app', 'mini_program', 'web')", name="ck_campaigns_channel"
        ),
        sa.CheckConstraint("end_date >= start_date", name="ck_campaigns_dates"),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["biz.products.product_id"],
        ),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("campaign_id"),
        schema="biz",
    )
    op.create_index(
        "ix_campaigns_region_date",
        "campaigns",
        ["region_id", "start_date"],
        unique=False,
        schema="biz",
    )
    op.create_table(
        "inventory_daily",
        sa.Column("stat_date", sa.Date(), autoincrement=False, nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("on_hand_qty", sa.Integer(), nullable=False),
        sa.Column("inbound_qty", sa.Integer(), nullable=False),
        sa.CheckConstraint("on_hand_qty >= 0 AND inbound_qty >= 0", name="ck_inventory_qty"),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["biz.products.product_id"],
        ),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("stat_date", "region_id", "product_id"),
        schema="biz",
    )
    op.create_index(
        "ix_inventory_region_date",
        "inventory_daily",
        ["region_id", "stat_date"],
        unique=False,
        schema="biz",
    )
    op.create_table(
        "orders",
        sa.Column("order_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_date", sa.Date(), nullable=True),
        sa.Column("paid_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.CheckConstraint(
            "(status = 'paid' AND paid_at IS NOT NULL AND paid_date IS NOT NULL) "
            "OR (status = 'unpaid' AND paid_at IS NULL AND paid_date IS NULL)",
            name="ck_orders_status",
        ),
        sa.CheckConstraint("channel IN ('app', 'mini_program', 'web')", name="ck_orders_channel"),
        sa.CheckConstraint("paid_amount >= 0", name="ck_orders_amount"),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("order_id"),
        sa.UniqueConstraint("order_id", "region_id", name="uq_orders_region"),
        schema="biz",
    )
    op.create_index(
        "ix_orders_region_date", "orders", ["region_id", "paid_date"], unique=False, schema="biz"
    )
    op.create_table(
        "traffic_daily",
        sa.Column("stat_date", sa.Date(), autoincrement=False, nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("channel", sa.String(length=16), autoincrement=False, nullable=False),
        sa.Column("visitors", sa.Integer(), nullable=False),
        sa.CheckConstraint("channel IN ('app', 'mini_program', 'web')", name="ck_traffic_channel"),
        sa.CheckConstraint("visitors >= 0", name="ck_traffic_visitors"),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("stat_date", "region_id", "channel"),
        schema="biz",
    )
    op.create_index(
        "ix_traffic_region_date",
        "traffic_daily",
        ["region_id", "stat_date"],
        unique=False,
        schema="biz",
    )
    op.create_table(
        "order_items",
        sa.Column("order_item_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("paid_date", sa.Date(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("gross_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("paid_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.CheckConstraint(
            "channel IN ('app', 'mini_program', 'web')", name="ck_order_items_channel"
        ),
        sa.CheckConstraint(
            "quantity > 0 AND gross_amount > 0 AND paid_amount >= 0", name="ck_order_items_amount"
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "region_id"],
            ["biz.orders.order_id", "biz.orders.region_id"],
            name="fk_order_items_order",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["biz.products.product_id"],
        ),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("order_item_id"),
        sa.UniqueConstraint("order_id", "product_id", name="uq_order_items_product"),
        sa.UniqueConstraint("order_item_id", "region_id", name="uq_order_items_region"),
        schema="biz",
    )
    op.create_index(
        "ix_order_items_region_date",
        "order_items",
        ["region_id", "paid_date"],
        unique=False,
        schema="biz",
    )
    op.create_table(
        "quality_feedback",
        sa.Column("feedback_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("order_item_id", sa.BigInteger(), nullable=True),
        sa.Column("feedback_date", sa.Date(), nullable=False),
        sa.Column("issue_type", sa.String(length=32), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_feedback_rating"),
        sa.ForeignKeyConstraint(
            ["order_item_id", "region_id"],
            ["biz.order_items.order_item_id", "biz.order_items.region_id"],
            name="fk_feedback_item",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["biz.products.product_id"],
        ),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("feedback_id"),
        schema="biz",
    )
    op.create_index(
        "ix_feedback_region_date",
        "quality_feedback",
        ["region_id", "feedback_date"],
        unique=False,
        schema="biz",
    )
    op.create_table(
        "refunds",
        sa.Column("refund_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("order_item_id", sa.BigInteger(), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_date", sa.Date(), nullable=True),
        sa.Column("refund_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.CheckConstraint(
            "(status = 'completed' AND completed_at IS NOT NULL AND completed_date IS NOT NULL) "
            "OR (status = 'pending' AND completed_at IS NULL AND completed_date IS NULL)",
            name="ck_refunds_status",
        ),
        sa.CheckConstraint("channel IN ('app', 'mini_program', 'web')", name="ck_refunds_channel"),
        sa.CheckConstraint("refund_amount > 0", name="ck_refunds_amount"),
        sa.ForeignKeyConstraint(
            ["order_item_id", "region_id"],
            ["biz.order_items.order_item_id", "biz.order_items.region_id"],
            name="fk_refunds_item",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["biz.products.product_id"],
        ),
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["biz.regions.region_id"],
        ),
        sa.PrimaryKeyConstraint("refund_id"),
        schema="biz",
    )
    op.create_index(
        "ix_refunds_region_date",
        "refunds",
        ["region_id", "completed_date"],
        unique=False,
        schema="biz",
    )
    op.create_table(
        "ground_truth",
        sa.Column("anomaly_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("seed", sa.BigInteger(), nullable=False),
        sa.Column("anomaly_type", sa.String(length=32), nullable=False),
        sa.Column("region_id", sa.String(length=32), nullable=False),
        sa.Column("object_type", sa.String(length=16), nullable=False),
        sa.Column("object_id", sa.String(length=64), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("anomaly_id"),
        schema="eval",
    )


def downgrade() -> None:
    op.drop_table("ground_truth", schema="eval")
    op.drop_index("ix_refunds_region_date", table_name="refunds", schema="biz")
    op.drop_table("refunds", schema="biz")
    op.drop_index("ix_feedback_region_date", table_name="quality_feedback", schema="biz")
    op.drop_table("quality_feedback", schema="biz")
    op.drop_index("ix_order_items_region_date", table_name="order_items", schema="biz")
    op.drop_table("order_items", schema="biz")
    op.drop_index("ix_traffic_region_date", table_name="traffic_daily", schema="biz")
    op.drop_table("traffic_daily", schema="biz")
    op.drop_index("ix_orders_region_date", table_name="orders", schema="biz")
    op.drop_table("orders", schema="biz")
    op.drop_index("ix_inventory_region_date", table_name="inventory_daily", schema="biz")
    op.drop_table("inventory_daily", schema="biz")
    op.drop_index("ix_campaigns_region_date", table_name="campaigns", schema="biz")
    op.drop_table("campaigns", schema="biz")
    op.drop_index("ix_ad_spend_region_date", table_name="ad_spend_daily", schema="biz")
    op.drop_table("ad_spend_daily", schema="biz")
    op.drop_table("ad_budgets", schema="biz")
    op.drop_table("regions", schema="biz")
    op.drop_table("products", schema="biz")
    op.drop_table("clock", schema="app")
