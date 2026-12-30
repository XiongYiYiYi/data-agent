"""在手算的小数据集上验证语义层的查询结果。"""

import os
import subprocess
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.infra.clock import FakeClock
from app.modules.semantic.compiler import ALL_REGIONS, Scope
from app.modules.semantic.query import QueryError, ScopeError
from app.modules.semantic.service import SemanticService
from app.modules.semantic.templates import render_template
from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[3]

# 本期 12-28 至 12-29，对比期 12-26 至 12-27。
# 订单 1：华东 App 12-28，空气炸锅 300 + T恤 2 件 100
# 订单 2：华东 网页 12-29，T恤 50
# 订单 3：华南 App 12-29，空气炸锅 250
# 订单 4：华东 App 未支付，不计入
# 订单 5：华东 App 12-27，空气炸锅 400（对比期）
FIXTURE = """
INSERT INTO biz.regions VALUES ('east','华东'),('south','华南');
INSERT INTO biz.products VALUES
 (1,'空气炸锅','家电',300,150),(2,'T恤','服饰',50,20),(3,'口红','美妆',100,40);
INSERT INTO biz.orders VALUES
 (1,'east','app','paid','2026-12-28 10:00+08','2026-12-28',400),
 (2,'east','web','paid','2026-12-29 10:00+08','2026-12-29',50),
 (3,'south','app','paid','2026-12-29 10:00+08','2026-12-29',250),
 (4,'east','app','unpaid',NULL,NULL,999),
 (5,'east','app','paid','2026-12-27 10:00+08','2026-12-27',400),
 (6,'east','app','paid','2026-12-20 10:00+08','2026-12-20',100);
INSERT INTO biz.order_items VALUES
 (1,1,'east',1,'app','2026-12-28',1,300,300),
 (2,1,'east',2,'app','2026-12-28',2,100,100),
 (3,2,'east',2,'web','2026-12-29',1,50,50),
 (4,3,'south',1,'app','2026-12-29',1,300,250),
 (5,4,'east',1,'app',NULL,3,999,999),
 (6,5,'east',1,'app','2026-12-27',1,400,400),
 (7,6,'east',3,'app','2026-12-20',1,100,100);
INSERT INTO biz.refunds VALUES
 (1,6,'east',1,'app','completed','2026-12-28 12:00+08','2026-12-28',70),
 (2,7,'east',3,'app','completed','2026-12-29 12:00+08','2026-12-29',35),
 (3,1,'east',1,'app','pending',NULL,NULL,300);
INSERT INTO biz.traffic_daily VALUES
 ('2026-12-28','east','app',60),('2026-12-29','east','web',20),
 ('2026-12-29','south','app',20),('2026-12-29','south','mini_program',50),
 ('2026-12-27','east','app',40);
INSERT INTO biz.ad_spend_daily VALUES
 ('2026-12-28','east','app',100),('2026-12-29','south','app',40);
"""
PERIOD = {"start": "2026-12-28", "end": "2026-12-29"}
CLOCK = FakeClock(datetime(2026, 12, 30, 4, tzinfo=UTC))


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    # 使用独立的临时库，不动开发库里的数据。
    base = make_url(os.environ["DATABASE_URL"])
    admin = base.set(drivername="postgresql").render_as_string(hide_password=False)
    name = f"semantic_test_{uuid4().hex[:8]}"
    url = base.set(database=name).render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"'.encode())
        try:
            subprocess.run(
                ["uv", "run", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"],
                cwd=ROOT,
                env={**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(ROOT / "backend")},
                check=True,
                capture_output=True,
            )
            with psycopg.connect(plain(url)) as test_conn:
                test_conn.execute(FIXTURE.encode())
            yield url
        finally:
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)'.encode())


def plain(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


@pytest.fixture()
async def service(db_url: str) -> AsyncIterator[SemanticService]:
    engine = create_async_engine(db_url)
    yield SemanticService(engine, CLOCK)
    await engine.dispose()


async def run(service: SemanticService, scope: Scope = ALL_REGIONS, **kw: Any):
    return await service.run({"time_range": PERIOD, **kw}, scope)


async def test_all_metrics_totals(service: SemanticService) -> None:
    result = await run(service, metrics=list(service.catalog.metrics))
    row = result.rows[0]
    assert row["gmv"] == 700
    assert row["paid_orders"] == 3
    assert row["units_sold"] == 5
    assert round(row["aov"], 2) == Decimal("233.33")
    assert row["visitors"] == 150
    assert row["conversion_rate"] == Decimal("0.02")
    assert row["refund_amount"] == 105
    assert row["refund_rate"] == Decimal("0.15")
    assert row["ad_spend"] == 140
    assert row["ad_roi"] == 5


async def test_split_by_channel_across_sources(service: SemanticService) -> None:
    result = await run(
        service,
        metrics=["gmv", "conversion_rate", "ad_roi"],
        dimensions=["channel"],
        order_by=[{"field": "gmv", "direction": "desc"}],
    )
    rows = {r["channel"]: r for r in result.rows}
    assert [r["channel"] for r in result.rows] == ["App", "网页", "小程序"]
    assert rows["App"]["gmv"] == 650 and rows["App"]["conversion_rate"] == Decimal("0.025")
    assert round(rows["App"]["ad_roi"], 4) == Decimal("4.6429")
    assert rows["网页"]["conversion_rate"] == Decimal("0.05") and rows["网页"]["ad_roi"] is None
    # 只有流量没有订单的渠道：GMV 和转化率为 0。
    assert rows["小程序"]["gmv"] == 0 and rows["小程序"]["conversion_rate"] == 0


async def test_split_by_category(service: SemanticService) -> None:
    result = await run(service, metrics=["paid_orders", "refund_rate"], dimensions=["category"])
    rows = {r["category"]: r for r in result.rows}
    assert rows["家电"]["paid_orders"] == 2
    assert round(rows["家电"]["refund_rate"], 4) == Decimal("0.1273")  # 70 / 550
    assert rows["服饰"]["paid_orders"] == 2 and rows["服饰"]["refund_rate"] == 0
    # 只有退款没有成交的品类。
    assert rows["美妆"]["paid_orders"] == 0 and rows["美妆"]["refund_rate"] is None


async def test_compare_previous_period(service: SemanticService) -> None:
    result = await run(
        service,
        metrics=["gmv", "conversion_rate"],
        dimensions=["region"],
        compare="previous_period",
    )
    east, south = result.rows
    assert (east["region"], east["gmv"], east["gmv__previous"]) == ("华东", 450, 400)
    assert east["gmv__change"] == Decimal("0.125")
    assert (
        east["conversion_rate__previous"] == Decimal("0.025")
        and east["conversion_rate__change"] == 0
    )
    assert south["gmv__previous"] == 0 and south["gmv__change"] is None
    assert south["conversion_rate__previous"] is None

    daily = await run(service, metrics=["gmv"], dimensions=["time"], compare="previous_period")
    assert [(r["time"], r["gmv"], r["gmv__previous"]) for r in daily.rows] == [
        (date(2026, 12, 28), 400, 0),
        (date(2026, 12, 29), 300, 400),
    ]


async def test_grain_filter_and_limit(service: SemanticService) -> None:
    weekly = await run(
        service,
        metrics=["gmv"],
        dimensions=["time"],
        time_grain="week",
        time_range={"start": "2026-12-20", "end": "2026-12-29"},
        filters=[{"dimension": "channel", "op": "in", "value": ["App"]}],
    )
    assert [(r["time"], r["gmv"]) for r in weekly.rows] == [
        (date(2026, 12, 14), 100),
        (date(2026, 12, 21), 400),
        (date(2026, 12, 28), 650),
    ]
    top = await run(service, metrics=["gmv"], dimensions=["product"], limit=1)
    assert top.truncated and top.rows == [{"product": "空气炸锅", "gmv": 550}]
    empty = await run(
        service, metrics=["gmv", "aov"], time_range={"start": "2026-11-01", "end": "2026-11-02"}
    )
    assert empty.rows == [{"gmv": 0, "aov": None}]


async def test_compare_keeps_vanished_groups(service: SemanticService) -> None:
    # 12-29 对比 12-28：华东 App 在本期没有成交。
    day = {"start": "2026-12-29", "end": "2026-12-29"}
    result = await run(
        service,
        metrics=["gmv", "aov"],
        dimensions=["region", "channel"],
        time_range=day,
        compare="previous_period",
    )
    assert [(r["region"], r["channel"], r["gmv"], r["gmv__previous"]) for r in result.rows] == [
        ("华南", "App", 250, 0),
        ("华东", "网页", 50, 0),
        ("华东", "App", 0, 400),
    ]
    gone = result.rows[2]
    assert gone["gmv__change"] == -1 and gone["aov"] is None and gone["aov__previous"] == 400


async def test_compare_aligns_partial_buckets(service: SemanticService) -> None:
    # 本期 12-25（周五）至 12-29，对比期 12-20 至 12-24，平移 5 天后都落在 12-21 这一周。
    weekly = await run(
        service,
        metrics=["gmv"],
        dimensions=["time"],
        time_grain="week",
        time_range={"start": "2026-12-25", "end": "2026-12-29"},
        compare="previous_period",
    )
    assert [(r["time"], r["gmv"], r["gmv__previous"]) for r in weekly.rows] == [
        (date(2026, 12, 21), 400, 100),
        (date(2026, 12, 28), 700, 0),
    ]
    # 本期 11-25 至 12-29 共 35 天，对比期 10-21 至 11-24 没有数据。
    monthly = await run(
        service,
        metrics=["gmv"],
        dimensions=["time"],
        time_grain="month",
        time_range={"start": "2026-11-25", "end": "2026-12-29"},
        compare="previous_period",
    )
    assert [(r["time"], r["gmv"], r["gmv__previous"]) for r in monthly.rows] == [
        (date(2026, 11, 1), 0, 0),
        (date(2026, 12, 1), 1200, 0),
    ]


async def test_trend_fills_gaps_and_keeps_latest(service: SemanticService) -> None:
    result = await run(
        service,
        metrics=["gmv"],
        dimensions=["time"],
        time_range={"start": "2026-12-20", "end": "2026-12-29"},
        limit=4,
    )
    assert result.truncated
    assert [(r["time"].day, r["gmv"]) for r in result.rows] == [
        (26, 0),
        (27, 400),
        (28, 400),
        (29, 300),
    ]


async def test_same_name_products_stay_separate(service: SemanticService, db_url: str) -> None:
    with psycopg.connect(plain(db_url), autocommit=True) as conn:
        conn.execute("UPDATE biz.products SET name = '空气炸锅' WHERE product_id = 2")
        try:
            result = await run(service, metrics=["gmv"], dimensions=["product"])
            assert result.rows == [
                {"product": "空气炸锅 (#1)", "gmv": 550},
                {"product": "空气炸锅 (#2)", "gmv": 150},
            ]
        finally:
            conn.execute("UPDATE biz.products SET name = 'T恤' WHERE product_id = 2")


async def test_scope_and_unknown_values(service: SemanticService) -> None:
    east = Scope("华东")
    assert (await run(service, east, metrics=["gmv"])).rows == [{"gmv": 450}]
    assert await service.dimension_values("region", east) == ["华东"]
    with pytest.raises(QueryError):
        await run(service, Scope("east"), metrics=["gmv"])
    scoped = await run(
        service,
        Scope("华南"),
        metrics=["gmv", "visitors", "refund_amount", "ad_spend"],
        compare="previous_period",
    )
    row = scoped.rows[0]
    assert (row["gmv"], row["visitors"], row["refund_amount"], row["ad_spend"]) == (250, 70, 0, 40)
    assert row["gmv__previous"] == row["visitors__previous"] == 0
    with pytest.raises(ScopeError):
        await service.run(render_template(service.catalog, "region_compare"), east)
    with pytest.raises(QueryError, match="东北"):
        await run(service, metrics=["gmv"], filters=[{"dimension": "region", "value": "东北"}])


async def test_matches_independent_sql_on_simulated_data(
    service: SemanticService, db_url: str
) -> None:
    try:
        with psycopg.connect(plain(db_url)) as conn:
            loader.load(conn, gen.generate(days=42, scale=0.3))
            expected = dict(
                conn.execute(
                    "SELECT r.name, SUM(o.paid_amount) FROM biz.orders o JOIN biz.regions r"
                    " USING (region_id) WHERE o.status = 'paid'"
                    " AND o.paid_date BETWEEN '2026-12-23' AND '2026-12-29' GROUP BY 1"
                ).fetchall()
            )
        result = await service.run(render_template(service.catalog, "region_compare"), ALL_REGIONS)
        assert expected and {r["region"]: r["gmv"] for r in result.rows} == expected
        for key in service.catalog.templates:
            assert (await service.run(render_template(service.catalog, key), ALL_REGIONS)).rows
    finally:
        # 恢复手算数据，避免影响其他用例。
        with psycopg.connect(plain(db_url)) as conn:
            conn.execute("TRUNCATE biz.regions, biz.products CASCADE")
            conn.execute(FIXTURE.encode())


async def test_compare_month_buckets_across_boundary(service: SemanticService, db_url: str) -> None:
    # 本期 11-28 至 12-29 共 32 天。10-30 平移到 12-01，10-28 平移到 11-29。
    with psycopg.connect(plain(db_url), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO biz.traffic_daily VALUES"
            " ('2026-10-28','east','app',7),('2026-10-30','east','app',11)"
        )
        try:
            monthly = await run(
                service,
                metrics=["visitors"],
                dimensions=["time"],
                time_grain="month",
                time_range={"start": "2026-11-28", "end": "2026-12-29"},
                compare="previous_period",
            )
        finally:
            conn.execute("DELETE FROM biz.traffic_daily WHERE stat_date < '2026-11-01'")
    assert [(r["time"], r["visitors"], r["visitors__previous"]) for r in monthly.rows] == [
        (date(2026, 11, 1), 0, 7),
        (date(2026, 12, 1), 190, 11),
    ]
