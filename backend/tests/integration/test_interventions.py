"""确认任务写入干预事件，推进时钟时由模拟器执行并记录真值。"""

import json
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.errors import InsufficientPrivilege
from sqlalchemy.exc import DBAPIError

from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_session_factory
from app.infra.settings import Settings
from app.infra.simulation import SimulatedData
from app.modules.actions.service import TaskService
from app.modules.runtime.advance import AdvanceError, ClockService
from tests.db_support import connect_as, plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_clarify import sql
from tests.integration.test_clock_advance import no_patrol
from tests.integration.test_jobs import admin, client_for
from tests.simulator_support import gen, load_module, loader
from tests.task_support import act, attribution, create, event_for, post, seed_event

pytestmark = pytest.mark.integration

TODAY = gen.DEFAULT_TODAY
DATA = gen.generate(days=56, scale=0.6)
STOCK, CUT, QUALITY, _ = DATA.anomalies


@pytest.fixture(scope="module")
def shared_url() -> Iterator[str]:
    with temp_database() as url:
        yield url


@pytest.fixture()
def db_url(shared_url: str) -> str:
    with psycopg.connect(plain(shared_url)) as conn:
        loader.load(conn, DATA)
        conn.execute("TRUNCATE app.jobs CASCADE")
    return shared_url


@pytest.fixture()
def client(db_url: str) -> Iterator[TestClient]:
    with client_for(db_url, False) as c:
        login(c, "hq")
        yield c


def events(url: str) -> list[tuple[Any, ...]]:
    return sql(
        url,
        "SELECT task_id, region_id, object_type, object_id, action, params, effective_date"
        " FROM app.intervention_events ORDER BY action",
    )


def truths(url: str) -> list[tuple[Any, ...]]:
    return sql(
        url,
        "SELECT e.action, t.anomaly_id, t.outcome, t.delay_days, t.recovered_on"
        " FROM eval.intervention_truth t JOIN app.intervention_events e USING (event_id)"
        " ORDER BY e.action",
    )


def force(url: str, overrides: Any) -> None:
    sql(url, "UPDATE eval.sim_runs SET overrides = %s", json.dumps(overrides))


def advance(client: TestClient, days: int) -> None:
    admin(client)
    response = post(client, "/api/clock/advance", {"days": days})
    assert response.status_code == 200, response.text
    login(client, "hq")


def test_confirm_writes_one_event(client: TestClient, db_url: str) -> None:
    advance(client, 1)
    task = create(client, event_for(db_url, STOCK))
    other = create(client, event_for(db_url, CUT))
    assert act(client, other, "reject").status_code == 200
    assert act(client, {**task, "version": 9}, "confirm").status_code == 409
    assert events(db_url) == []

    assert act(client, task, "confirm", "same").status_code == 200
    assert act(client, task, "confirm", "same").status_code == 200
    assert act(client, task, "confirm").status_code == 409
    assert events(db_url) == [
        (
            task["id"],
            STOCK.region,
            "product",
            task["objectId"],
            "restock",
            {"quantity": task["params"]["quantity"]},
            TODAY + timedelta(days=1),
        )
    ]


def test_event_and_status_share_transaction(
    client: TestClient, db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = create(client, event_for(db_url, STOCK))
    # 事件写入失败时，任务状态不变。
    sql(db_url, "ALTER TABLE app.intervention_events ADD CONSTRAINT boom CHECK (false)")
    try:
        with pytest.raises(DBAPIError):
            act(client, task, "confirm")
    finally:
        sql(db_url, "ALTER TABLE app.intervention_events DROP CONSTRAINT boom")
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "pending"

    # 同一事务里后面的步骤失败时，事件也不留下。
    def fail(*_: Any) -> None:
        raise RuntimeError("写入失败")

    monkeypatch.setattr(TaskService, "_remember", fail)
    with pytest.raises(RuntimeError):
        act(client, task, "confirm")
    assert events(db_url) == []
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "pending"


def test_advance_applies_events(client: TestClient, db_url: str) -> None:
    force(
        db_url,
        {
            "stockout": {"outcome": "effective"},
            "ad_cut": {"outcome": "delayed", "delay": 3},
            "quality_issue": {"outcome": "rebound"},
        },
    )
    tasks = [create(client, event_for(db_url, a)) for a in (STOCK, CUT, QUALITY)]
    stray = attribution("quality_issue", STOCK.region, ("product", "电热水壶"))
    tasks.append(create(client, seed_event(db_url, STOCK.region, stray)))
    for t in tasks:
        assert act(client, t, "confirm").status_code == 200
    assert truths(db_url) == []
    assert sorted((e[4], e[5]) for e in events(db_url)) == [
        ("adjust_budget", {"budgetTarget": tasks[1]["params"]["budgetTarget"]}),
        ("investigate_quality", {}),
        ("investigate_quality", {}),
        ("restock", {"quantity": tasks[0]["params"]["quantity"]}),
    ]

    advance(client, 2)
    inbound = sql(
        db_url,
        "SELECT inbound_qty FROM biz.inventory_daily WHERE stat_date = %s"
        " AND region_id = %s AND product_id = %s",
        TODAY,
        STOCK.region,
        int(STOCK.object_id),
    )
    assert inbound == [(tasks[0]["params"]["quantity"],)]
    budget = sql(
        db_url,
        "SELECT region_id, channel, daily_budget FROM biz.ad_budgets WHERE effective_from = %s",
        TODAY,
    )
    assert budget == [(CUT.region, CUT.object_id, Decimal(tasks[1]["params"]["budgetTarget"]))]
    found = truths(db_url)
    assert found[0] == ("adjust_budget", 2, "delayed", 3, TODAY + timedelta(days=3))
    assert set(found[1:3]) == {
        ("investigate_quality", 3, "rebound", 0, None),
        ("investigate_quality", None, "ineffective", 0, None),
    }
    assert found[3] == ("restock", 1, "effective", 0, TODAY)

    advance(client, 1)
    assert truths(db_url) == found
    with psycopg.connect(plain(db_url)) as conn:
        loader.load(conn, DATA)
    assert events(db_url) == []
    assert sql(db_url, "SELECT count(*) FROM eval.intervention_truth") == [(0,)]
    assert sql(db_url, "SELECT overrides FROM eval.sim_runs") == [({},)]


class BrokenCommit:
    """模拟业务数据提交失败。"""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)

    def commit(self) -> None:
        raise RuntimeError("提交失败")


async def test_truth_survives_crash_and_bad_overrides(client: TestClient, db_url: str) -> None:
    act(client, create(client, event_for(db_url, STOCK)), "confirm")
    settings = Settings(database_url=db_url)
    engine = create_engine(settings)
    sessions, data = create_session_factory(engine), SimulatedData(settings)

    async def crash(start: Any, until: Any, version: int) -> None:
        with psycopg.connect(plain(db_url)) as biz, psycopg.connect(plain(db_url)) as truth:
            load_module("extend").append(BrokenCommit(biz), truth, start, until, version)

    try:
        service = ClockService(sessions, SystemClock(), data, no_patrol)
        for bad in ({"stockout": {"outcome": "nope"}}, []):
            force(db_url, bad)
            with pytest.raises(AdvanceError):
                await service.advance("admin", 1, "a")
        assert sql(db_url, "SELECT count(*) FROM app.clock_advances") == [(0,)]
        force(db_url, {})
        with pytest.raises(RuntimeError):
            await ClockService(sessions, SystemClock(), crash, no_patrol).advance("admin", 1, "b")
        # 真值先于业务数据提交。
        assert len(truths(db_url)) == 1
        assert sql(db_url, "SELECT max(stat_date) FROM biz.traffic_daily")[0][0] < TODAY
        assert await service.resume()
        assert len(truths(db_url)) == 1
        force(db_url, {"stockout": {"outcome": "effective"}})
        with pytest.raises(AdvanceError, match="overrides"):
            await service.advance("admin", 1, "c")
    finally:
        await engine.dispose()


def test_truth_only_in_eval(db_url: str) -> None:
    denied = {
        "app_rw": ["SELECT * FROM eval.intervention_truth"],
        "biz_writer": [
            "SELECT * FROM eval.intervention_truth",
            "DELETE FROM app.intervention_events",
        ],
        "ro_hq": ["SELECT * FROM app.intervention_events", "SELECT * FROM eval.intervention_truth"],
    }
    for role, queries in denied.items():
        with connect_as(db_url, role) as conn:
            for query in queries:
                with pytest.raises(InsufficientPrivilege):
                    conn.execute(query.encode())
    with connect_as(db_url, "biz_writer") as conn:
        conn.execute("SELECT * FROM app.intervention_events")
    with connect_as(db_url, "eval_rw") as conn:
        conn.execute("SELECT * FROM eval.intervention_truth")
