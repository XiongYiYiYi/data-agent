"""业务数据和评测数据的表定义。"""

from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class BizBase(DeclarativeBase):
    """业务数据。"""


class EvalBase(DeclarativeBase):
    """评测数据。"""


class BizSchemaMarker(BizBase):
    """业务 schema 占位。"""

    __tablename__ = "schema_marker"
    __table_args__ = {"schema": "biz"}

    id: Mapped[int] = mapped_column(primary_key=True)
    note: Mapped[str] = mapped_column(String(64))


class EvalSchemaMarker(EvalBase):
    """评测 schema 占位。"""

    __tablename__ = "schema_marker"
    __table_args__ = {"schema": "eval"}

    id: Mapped[int] = mapped_column(primary_key=True)
    note: Mapped[str] = mapped_column(String(64))


# 以下为问数切片的业务表和评测真值表，设计见 docs/data-model.md。
# 只通过 SQL 读写，因此用 Core 表定义。

MONEY = Numeric(14, 2)
CHANNEL_CHECK = "channel IN ('app', 'mini_program', 'web')"


def _col(name: str, type_: Any, **kw: Any) -> Column[Any]:
    kw.setdefault("nullable", False)
    return Column(name, type_, **kw)


def _pk(name: str, type_: Any = BigInteger, **kw: Any) -> Column[Any]:
    return Column(name, type_, primary_key=True, autoincrement=False, **kw)


def _region(primary_key: bool = False) -> Column[Any]:
    return Column(
        "region_id",
        String(32),
        ForeignKey("biz.regions.region_id"),
        primary_key=primary_key,
        nullable=False,
    )


def _product(nullable: bool = False, primary_key: bool = False) -> Column[Any]:
    return Column(
        "product_id",
        Integer,
        ForeignKey("biz.products.product_id"),
        primary_key=primary_key,
        nullable=nullable,
    )


def _biz(name: str, *items: Any) -> Table:
    return Table(name, BizBase.metadata, *items, schema="biz")


regions = _biz("regions", _pk("region_id", String(32)), _col("name", String(32), unique=True))

products = _biz(
    "products",
    _pk("product_id", Integer),
    _col("name", String(128)),
    _col("category", String(64)),
    _col("list_price", MONEY),
    _col("unit_cost", MONEY),
    CheckConstraint("list_price > 0 AND unit_cost >= 0", name="ck_products_price"),
)

orders = _biz(
    "orders",
    _pk("order_id"),
    _region(),
    _col("channel", String(16)),
    _col("status", String(16)),
    _col("paid_at", DateTime(timezone=True), nullable=True),
    _col("paid_date", Date, nullable=True),
    _col("paid_amount", MONEY),
    UniqueConstraint("order_id", "region_id", name="uq_orders_region"),
    CheckConstraint(CHANNEL_CHECK, name="ck_orders_channel"),
    CheckConstraint(
        "(status = 'paid' AND paid_at IS NOT NULL AND paid_date IS NOT NULL)"
        " OR (status = 'unpaid' AND paid_at IS NULL AND paid_date IS NULL)",
        name="ck_orders_status",
    ),
    CheckConstraint("paid_amount >= 0", name="ck_orders_amount"),
    Index("ix_orders_region_date", "region_id", "paid_date"),
)

order_items = _biz(
    "order_items",
    _pk("order_item_id"),
    _col("order_id", BigInteger),
    _region(),
    _product(),
    _col("channel", String(16)),
    _col("paid_date", Date, nullable=True),
    _col("quantity", Integer),
    _col("gross_amount", MONEY),
    _col("paid_amount", MONEY),
    ForeignKeyConstraint(
        ["order_id", "region_id"],
        ["biz.orders.order_id", "biz.orders.region_id"],
        name="fk_order_items_order",
    ),
    UniqueConstraint("order_id", "product_id", name="uq_order_items_product"),
    UniqueConstraint("order_item_id", "region_id", name="uq_order_items_region"),
    CheckConstraint(CHANNEL_CHECK, name="ck_order_items_channel"),
    CheckConstraint(
        "quantity > 0 AND gross_amount > 0 AND paid_amount >= 0", name="ck_order_items_amount"
    ),
    Index("ix_order_items_region_date", "region_id", "paid_date"),
)

refunds = _biz(
    "refunds",
    _pk("refund_id"),
    _col("order_item_id", BigInteger),
    _region(),
    _product(),
    _col("channel", String(16)),
    _col("status", String(16)),
    _col("completed_at", DateTime(timezone=True), nullable=True),
    _col("completed_date", Date, nullable=True),
    _col("refund_amount", MONEY),
    ForeignKeyConstraint(
        ["order_item_id", "region_id"],
        ["biz.order_items.order_item_id", "biz.order_items.region_id"],
        name="fk_refunds_item",
    ),
    CheckConstraint(CHANNEL_CHECK, name="ck_refunds_channel"),
    CheckConstraint(
        "(status = 'completed' AND completed_at IS NOT NULL AND completed_date IS NOT NULL)"
        " OR (status = 'pending' AND completed_at IS NULL AND completed_date IS NULL)",
        name="ck_refunds_status",
    ),
    CheckConstraint("refund_amount > 0", name="ck_refunds_amount"),
    Index("ix_refunds_region_date", "region_id", "completed_date"),
)

traffic_daily = _biz(
    "traffic_daily",
    _pk("stat_date", Date),
    _region(primary_key=True),
    _pk("channel", String(16)),
    _col("visitors", Integer),
    CheckConstraint(CHANNEL_CHECK, name="ck_traffic_channel"),
    CheckConstraint("visitors >= 0", name="ck_traffic_visitors"),
    Index("ix_traffic_region_date", "region_id", "stat_date"),
)

ad_spend_daily = _biz(
    "ad_spend_daily",
    _pk("stat_date", Date),
    _region(primary_key=True),
    _pk("channel", String(16)),
    _col("spend_amount", MONEY),
    CheckConstraint(CHANNEL_CHECK, name="ck_ad_spend_channel"),
    CheckConstraint("spend_amount >= 0", name="ck_ad_spend_amount"),
    Index("ix_ad_spend_region_date", "region_id", "stat_date"),
)

ad_budgets = _biz(
    "ad_budgets",
    _region(primary_key=True),
    _pk("channel", String(16)),
    _pk("effective_from", Date),
    _col("daily_budget", MONEY),
    CheckConstraint(CHANNEL_CHECK, name="ck_ad_budgets_channel"),
    CheckConstraint("daily_budget >= 0", name="ck_ad_budgets_amount"),
)

inventory_daily = _biz(
    "inventory_daily",
    _pk("stat_date", Date),
    _region(primary_key=True),
    _product(primary_key=True),
    _col("on_hand_qty", Integer),
    _col("inbound_qty", Integer),
    CheckConstraint("on_hand_qty >= 0 AND inbound_qty >= 0", name="ck_inventory_qty"),
    Index("ix_inventory_region_date", "region_id", "stat_date"),
)

campaigns = _biz(
    "campaigns",
    _pk("campaign_id", Integer),
    _col("campaign_group", String(64)),
    _region(),
    _col("name", String(128)),
    _col("kind", String(32)),
    _col("start_date", Date),
    _col("end_date", Date),
    _col("channel", String(16), nullable=True),
    _col("category", String(64), nullable=True),
    _product(nullable=True),
    CheckConstraint(CHANNEL_CHECK, name="ck_campaigns_channel"),
    CheckConstraint("end_date >= start_date", name="ck_campaigns_dates"),
    Index("ix_campaigns_region_date", "region_id", "start_date"),
)

quality_feedback = _biz(
    "quality_feedback",
    _pk("feedback_id"),
    _region(),
    _product(),
    _col("order_item_id", BigInteger, nullable=True),
    _col("feedback_date", Date),
    _col("issue_type", String(32)),
    _col("rating", Integer),
    _col("content", Text),
    ForeignKeyConstraint(
        ["order_item_id", "region_id"],
        ["biz.order_items.order_item_id", "biz.order_items.region_id"],
        name="fk_feedback_item",
    ),
    CheckConstraint("rating BETWEEN 1 AND 5", name="ck_feedback_rating"),
    Index("ix_feedback_region_date", "region_id", "feedback_date"),
)

ground_truth = Table(
    "ground_truth",
    EvalBase.metadata,
    _pk("anomaly_id", Integer),
    _col("seed", BigInteger),
    _col("anomaly_type", String(32)),
    _col("region_id", String(32)),
    _col("object_type", String(16)),
    _col("object_id", String(64)),
    _col("start_date", Date),
    _col("end_date", Date),
    _col("params", JSONB),
    schema="eval",
)

sim_runs = Table(
    "sim_runs",
    EvalBase.metadata,
    _pk("id", Integer),
    _col("seed", BigInteger),
    _col("origin_date", Date),
    _col("days", Integer),
    _col("scale", Double),
    _col("scenario", String(32)),
    _col("overrides", JSONB, server_default="{}"),
    _col("applied_overrides", JSONB, nullable=True),
    CheckConstraint("id = 1", name="ck_sim_runs_single_row"),
    schema="eval",
)

intervention_truth = Table(
    "intervention_truth",
    EvalBase.metadata,
    _pk("event_id", String(32)),
    _col("anomaly_id", Integer, nullable=True),
    _col("outcome", String(16)),
    _col("delay_days", Integer),
    _col("recovered_on", Date, nullable=True),
    _col("params", JSONB),
    CheckConstraint(
        "outcome IN ('effective', 'delayed', 'ineffective', 'rebound')",
        name="ck_intervention_truth_outcome",
    ),
    schema="eval",
)
