"""用各数据库角色直连，验证行级安全、列级授权和只读限制。"""

from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege, ReadOnlySqlTransaction

from app.infra.clock import FakeClock
from app.infra.db import (
    DB_ROLES,
    READ_ROLES,
    create_engine,
    create_read_engines,
    create_session_factory,
    ensure_restricted,
)
from app.infra.settings import Settings
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.identity.service import AuthService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.compiler import ALL_REGIONS
from app.modules.semantic.query import ScopeError
from app.modules.semantic.service import SemanticService
from tests.db_support import connect_as, migrate, plain, temp_database
from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration

TABLES = (
    "regions",
    "orders",
    "order_items",
    "refunds",
    "traffic_daily",
    "ad_spend_daily",
    "ad_budgets",
    "inventory_daily",
    "campaigns",
    "quality_feedback",
)
WEEK = {"preset": "last_7_days"}


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            loader.load(conn, gen.generate(days=42, scale=0.5))
        yield url


def column(conn: psycopg.Connection[Any], query: str) -> set[Any]:
    return {row[0] for row in conn.execute(query.encode()).fetchall()}


def assert_isolated(conn: psycopg.Connection[Any], region: str) -> None:
    for table in TABLES:
        assert column(conn, f"SELECT DISTINCT region_id FROM biz.{table}") == {region}, table


def test_roles_are_restricted(db_url: str) -> None:
    with psycopg.connect(plain(db_url)) as conn:
        rows = conn.execute(
            "SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb"
            " FROM pg_roles WHERE rolname = ANY(%s)",
            (list(DB_ROLES),),
        ).fetchall()
        assert rows == [(False,)] * len(DB_ROLES)
        members = conn.execute(
            "SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member"
            " WHERE r.rolname = ANY(%s)",
            (list(DB_ROLES),),
        ).fetchall()
        assert members == []
        unprotected = column(
            conn,
            "SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE nspname = 'biz' AND relkind = 'r' AND relname <> 'schema_marker'"
            " AND NOT (relrowsecurity AND relforcerowsecurity)",
        )
        assert unprotected == set()


@pytest.mark.parametrize("region", list(REGIONS))
def test_region_role_sees_only_own_rows(db_url: str, region: str) -> None:
    with connect_as(db_url, READ_ROLES[region]) as conn:
        assert_isolated(conn, region)


def test_isolation_check_fails_without_rls(db_url: str) -> None:
    # 反向对照：关掉行级安全后，同一条检查必须失败。
    with psycopg.connect(plain(db_url), autocommit=True) as admin:
        admin.execute("ALTER TABLE biz.orders DISABLE ROW LEVEL SECURITY")
        try:
            with connect_as(db_url, "ro_east") as conn, pytest.raises(AssertionError):
                assert_isolated(conn, "east")
        finally:
            admin.execute("ALTER TABLE biz.orders ENABLE ROW LEVEL SECURITY")


def test_hq_sees_all_and_default_is_deny(db_url: str) -> None:
    with connect_as(db_url, "ro_hq") as conn:
        for table in TABLES:
            assert column(conn, f"SELECT DISTINCT region_id FROM biz.{table}") == set(REGIONS)
    with psycopg.connect(plain(db_url)) as conn:
        conn.execute("CREATE ROLE no_policy_probe")
        conn.execute("GRANT USAGE ON SCHEMA biz TO no_policy_probe")
        conn.execute("GRANT SELECT ON biz.orders TO no_policy_probe")
        conn.execute("SET LOCAL ROLE no_policy_probe")
        assert column(conn, "SELECT count(*) FROM biz.orders") == {0}
        conn.rollback()


def test_cost_is_hidden_from_regions(db_url: str) -> None:
    with connect_as(db_url, "ro_hq") as conn:
        total = column(conn, "SELECT count(*) FROM biz.v_product_costs")
        assert total != {0}
    with connect_as(db_url, "ro_east") as conn:
        assert column(conn, "SELECT count(*) FROM biz.v_products") == total
        for query in (
            "SELECT unit_cost FROM biz.products",
            "SELECT * FROM biz.products",
            "SELECT * FROM biz.v_product_costs",
        ):
            with pytest.raises(InsufficientPrivilege):
                conn.execute(query.encode())


def test_read_role_cannot_write_or_escalate(db_url: str) -> None:
    with connect_as(db_url, "ro_east") as conn:
        assert column(conn, "SHOW statement_timeout") == {"10s"}
        with pytest.raises(ReadOnlySqlTransaction):
            conn.execute("DELETE FROM biz.orders")
        # 即使在会话里关掉只读，也没有写权限。
        conn.execute("SET default_transaction_read_only = off")
        for query in (
            "DELETE FROM biz.orders",
            "ALTER TABLE biz.orders DISABLE ROW LEVEL SECURITY",
            "SET ROLE ro_hq",
            "CREATE TEMP TABLE t (i int)",
            "SELECT lo_from_bytea(0, 'x')",
            "SELECT * FROM biz.schema_marker",
            "SELECT * FROM app.users",
            "SELECT * FROM eval.ground_truth",
        ):
            with pytest.raises(InsufficientPrivilege):
                conn.execute(query.encode())


def test_other_roles_are_separated(db_url: str) -> None:
    denied = {
        "app_rw": ["SELECT * FROM biz.orders", "SELECT * FROM eval.ground_truth"],
        "biz_writer": ["SELECT * FROM app.users", "UPDATE app.clock SET version = 0"],
        "eval_rw": ["SELECT * FROM biz.orders", "SELECT * FROM app.users"],
    }
    for role, queries in denied.items():
        with connect_as(db_url, role) as conn:
            for query in queries:
                with pytest.raises(InsufficientPrivilege):
                    conn.execute(query.encode())
    with connect_as(db_url, "biz_writer") as conn:
        assert column(conn, "SELECT region_id FROM biz.regions") == set(REGIONS)
        assert conn.execute("UPDATE biz.ad_budgets SET daily_budget = daily_budget").rowcount > 0
    with connect_as(db_url, "eval_rw") as conn:
        assert column(conn, "SELECT count(*) FROM eval.ground_truth") != {0}


async def test_queries_follow_identity(db_url: str) -> None:
    engines = create_read_engines(Settings(database_url=db_url))
    today = gen.DEFAULT_TODAY - timedelta(days=3)

    async def business_date() -> date:
        return today

    queries = ScopedQueries(engines, business_date, FakeClock())
    east = Identity("east", "华东", "region", "east")
    hq = Identity("hq", "总部", "headquarters")
    try:
        for engine in engines.values():
            await ensure_restricted(engine)
        assert await queries.dimension_values(east, "region") == ["华东"]
        assert len(await queries.dimension_values(hq, "region")) == 4
        with pytest.raises(ScopeError):
            await queries.run(
                east, {"metrics": ["gmv"], "dimensions": ["region"], "time_range": WEEK}
            )

        # 区域角色只有部分列的权限，全部指标和维度都要能查。
        for dims, metrics in (
            (["time", "channel"], ["gmv", "aov", "conversion_rate", "refund_rate", "ad_roi"]),
            (["category", "product"], ["gmv", "units_sold", "refund_rate"]),
        ):
            spec = {"metrics": metrics, "dimensions": dims, "time_range": WEEK}
            mine = await queries.run(east, {**spec, "compare": "previous_period"})
            theirs = await queries.run(
                hq,
                {
                    **spec,
                    "compare": "previous_period",
                    "filters": [{"dimension": "region", "value": "华东"}],
                },
            )
            assert mine.rows and mine.rows == theirs.rows
            assert mine.plan.period.end == today - timedelta(days=1)

        # 即使应用层漏掉范围检查，数据库也只给出本区域。
        leaked = await SemanticService(engines["east"], FakeClock()).run(
            {"metrics": ["gmv"], "dimensions": ["region"], "time_range": WEEK}, ALL_REGIONS
        )
        assert [row["region"] for row in leaked.rows] == ["华东"]
    finally:
        for engine in engines.values():
            await engine.dispose()


async def test_migration_round_trip_with_threads() -> None:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(
                "INSERT INTO app.users (id, display_name, role, password_hash)"
                " VALUES ('admin', '管理员', 'admin', 'x')"
            )
            conn.execute(
                "INSERT INTO app.threads VALUES ('t1', 'south', now(), 'south'),"
                " ('t2', 'admin', now(), 'all')"
            )
        migrate(url, "downgrade", "0002_sim_data")
        migrate(url, "upgrade", "head")
        with psycopg.connect(plain(url)) as conn:
            rows = conn.execute("SELECT id, scope FROM app.threads ORDER BY id").fetchall()
            assert rows == [("t1", "south"), ("t2", "all")]
        engine = create_engine(Settings(database_url=url))
        auth = AuthService(create_session_factory(engine), FakeClock())
        await auth.configure_admin("round-trip-password")
        identity, _ = await auth.login_admin("round-trip-password")
        assert identity.is_admin
        await engine.dispose()
