"""模拟数据写入真实 PostgreSQL。"""

import os
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration


@pytest.fixture()
def conn() -> Iterator[psycopg.Connection[Any]]:
    url = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
    # 结束后回滚，不影响开发库里已有的数据。
    with psycopg.connect(url) as connection:
        yield connection
        connection.rollback()


def scalar(conn: psycopg.Connection[Any], query: Any) -> Any:
    row = conn.execute(query).fetchone()
    assert row is not None
    return row[0]


def test_load_is_complete_and_repeatable(conn: psycopg.Connection[Any]) -> None:
    data = gen.generate(days=42, scale=0.2)
    loader.load(conn, data)
    version = scalar(conn, "SELECT version FROM app.clock")
    loader.load(conn, data)

    assert not loader.is_empty(conn)
    for name, rows in data.tables.items():
        assert scalar(conn, f"SELECT count(*) FROM {name}") == len(rows)
    assert scalar(conn, "SELECT current_date_cn FROM app.clock") == data.today
    assert scalar(conn, "SELECT version FROM app.clock") == version + 1
    assert scalar(conn, "SELECT sum(paid_amount) FROM biz.orders") == scalar(
        conn, "SELECT sum(paid_amount) FROM biz.order_items"
    )
    assert (
        scalar(
            conn,
            "SELECT params->>'traffic_factor' FROM eval.ground_truth WHERE anomaly_type = 'ad_cut'",
        )
        == "0.6"
    )


def test_constraints_reject_bad_rows(conn: psycopg.Connection[Any]) -> None:
    loader.load(conn, gen.generate(days=42, scale=0.2))
    with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
        conn.execute(
            "UPDATE biz.order_items SET region_id = CASE region_id WHEN 'east' THEN 'south'"
            " ELSE 'east' END WHERE order_item_id = 1"
        )
    with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
        conn.execute("UPDATE biz.orders SET status = 'paid', paid_date = NULL WHERE order_id = 1")
