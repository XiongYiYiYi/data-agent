"""行动任务接口：创建、状态流转、幂等、去重和权限。"""

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from fractions import Fraction
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_read_engines, create_session_factory
from app.infra.settings import Settings
from app.modules.actions.service import CreateBody, TaskConflictError, TaskService
from app.modules.identity.catalog import Identity
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from tests.db_support import plain, temp_database
from tests.evidence_support import Scripted, request_for
from tests.integration.conftest import login
from tests.integration.test_agui import new_thread
from tests.integration.test_ask import Turn, app
from tests.integration.test_attribution_flow import attr
from tests.integration.test_clarify import sql
from tests.integration.test_jobs import admin, client_for
from tests.simulator_support import gen, loader
from tests.task_support import (
    act,
    attribution,
    create,
    event_for,
    for_anomaly,
    other_region,
    post,
    seed_event,
    seed_run,
    shifted,
)

pytestmark = pytest.mark.integration

DATA = gen.generate(days=56, scale=0.6)
STOCK, CUT, QUALITY, UNKNOWN = DATA.anomalies
HQ = Identity("hq", "总部", "headquarters")


@pytest.fixture(scope="module")
def shared_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            loader.load(conn, DATA)
        yield url


@pytest.fixture()
def db_url(shared_url: str) -> str:
    sql(shared_url, "TRUNCATE app.tasks, app.anomalies, app.task_requests")
    return shared_url


@pytest.fixture()
def client(db_url: str) -> Iterator[TestClient]:
    with client_for(db_url, False) as c:
        login(c, "hq")
        yield c


def preview(client: TestClient, **params: str) -> Any:
    return client.get("/api/task-candidates", params=params)


def test_create_matches_action(client: TestClient, db_url: str) -> None:
    event = event_for(db_url, STOCK)
    (item,) = preview(client, event_id=event).json()["items"]
    task = create(client, event)
    assert (task["action"], task["metric"], task["days"], task["status"]) == (
        "restock",
        "units_sold",
        7,
        "pending",
    )
    assert task["onset"] == STOCK.start.isoformat() and task["version"] == 1
    assert task["params"] == item["params"] and task["eventId"] == event
    (total,) = sql(
        db_url,
        "SELECT sum(quantity) FROM biz.order_items WHERE region_id = %s AND product_id = %s"
        " AND paid_date >= %s AND paid_date < %s",
        STOCK.region,
        int(STOCK.object_id),
        STOCK.start - timedelta(days=28),
        STOCK.start,
    )[0]
    assert task["params"]["quantity"] == total
    assert task["params"]["normal"] == pytest.approx(total / 4, abs=0.01)

    cut = create(client, event_for(db_url, CUT))
    budgets = sql(
        db_url,
        "SELECT daily_budget FROM biz.ad_budgets WHERE region_id ="
        " %s AND channel = %s ORDER BY effective_from",
        CUT.region,
        CUT.object_id,
    )
    assert (cut["action"], cut["objectId"], cut["metric"]) == (
        "adjust_budget",
        CUT.object_id,
        "visitors",
    )
    assert [cut["params"]["budgetTarget"], cut["params"]["budgetBefore"]] == [
        str(b) for (b,) in budgets
    ]
    assert cut["onset"] == CUT.start.isoformat()

    quality = create(client, event_for(db_url, QUALITY))
    assert (quality["action"], quality["metric"], quality["days"]) == (
        "investigate_quality",
        "refund_rate",
        14,
    )
    assert quality["onset"] == QUALITY.start.isoformat()
    assert len(client.get("/api/tasks").json()["items"]) == 3


def test_no_action_and_bad_input(client: TestClient, db_url: str) -> None:
    for detail in (
        for_anomaly(UNKNOWN),
        attribution("campaign_change", "east", ("channel", "app")),
    ):
        event = seed_event(
            db_url, UNKNOWN.region if detail["cause"] == "unknown" else "east", detail
        )
        found = preview(client, event_id=event).json()
        assert found["items"] == [] and "不生成任务" in found["problem"]
        assert post(client, "/api/tasks", {"eventId": event}).status_code == 409
    # 没有下调记录的渠道。
    event = seed_event(db_url, "east", attribution("ad_cut", "east", ("channel", "web")))
    assert "下调" in preview(client, event_id=event).json()["items"][0]["problem"]
    assert post(client, "/api/tasks", {"eventId": event}).status_code == 409

    event = event_for(db_url, STOCK)
    for body in (
        {},
        {"eventId": event, "runId": "x"},
        {"eventId": event, "action": "adjust_budget"},
        {"eventId": event, "evidenceId": "e9"},
    ):
        assert post(client, "/api/tasks", body).status_code == 422
    assert client.post("/api/tasks", json={"eventId": event}).status_code == 422
    assert preview(client).status_code == 422
    assert sql(db_url, "SELECT count(*) FROM app.tasks") == [(0,)]


def test_choose_candidate(client: TestClient, db_url: str) -> None:
    detail = for_anomaly(STOCK)
    first = detail["evidence"][0]
    second = {**first, "id": "e2", "scope": {**first["scope"], "product": "电热水壶"}}
    detail["evidence"].append(second)
    detail["cited"].append("e2")
    event = seed_event(db_url, STOCK.region, detail)
    assert len(preview(client, event_id=event).json()["items"]) == 2
    assert create(client, event, evidenceId="e2")["objectId"] == "电热水壶"
    assert create(client, event)["objectId"] == first["scope"]["product"]


def test_lifecycle_and_idempotency(client: TestClient, db_url: str) -> None:
    event = event_for(db_url, STOCK)
    made = post(client, "/api/tasks", {"eventId": event}, "c1")
    task = made.json()
    assert post(client, "/api/tasks", {"eventId": event}, "c1").json() == task
    assert post(client, "/api/tasks", {"eventId": "other"}, "c1").status_code == 409

    assert act(client, {**task, "version": 2}, "confirm").status_code == 409
    done = act(client, task, "confirm", "d1", reason="同意")
    assert done.status_code == 200
    now = done.json()
    assert (now["status"], now["version"]) == ("doing", 2)
    assert now["pre"] == {"start": "2026-12-23", "end": "2026-12-29"}
    assert (
        now["post"] == {"start": "2026-12-30", "end": "2027-01-05"} and now["due"] == "2027-01-06"
    )
    assert [h["status"] for h in now["history"]] == ["pending", "doing"]
    assert now["history"][1]["note"] == "同意" and now["history"][1]["day"] == "2026-12-30"

    assert act(client, task, "confirm", "d1", reason="同意").json() == now
    assert act(client, task, "reject", "d1").status_code == 409
    assert act(client, task, "confirm").status_code == 409
    assert act(client, now, "reject").status_code == 409
    assert post(client, "/api/tasks", {"eventId": event}, "c1").json() == task

    other = create(client, event_for(db_url, CUT))
    rejected = act(client, other, "reject").json()
    assert rejected["status"] == "rejected" and rejected["post"] is None
    assert act(client, rejected, "confirm").status_code == 409
    listed = client.get("/api/tasks", params={"status": "rejected"}).json()["items"]
    assert [t["id"] for t in listed] == [other["id"]]


def test_archive(client: TestClient, db_url: str) -> None:
    task = act(client, create(client, event_for(db_url, STOCK)), "confirm").json()
    admin(client)
    assert act(client, task, "archive", note="好").status_code == 409
    sql(db_url, "UPDATE app.tasks SET status = 'done'")
    login(client, "hq")
    assert act(client, task, "archive", note="好").status_code == 403
    admin(client)
    assert act(client, task, "archive").status_code == 422
    assert act(client, task, "archive", note="  ").status_code == 422
    assert act(client, task, "archive", note="好", verdict="effective").status_code == 422
    archived = act(client, task, "archive", note="同意结论").json()
    assert archived["status"] == "archived" and archived["history"][-1]["note"] == "同意结论"


def test_dedupe(client: TestClient, db_url: str) -> None:
    event = event_for(db_url, STOCK)
    task = create(client, event)
    again = post(client, "/api/tasks", {"eventId": event})
    assert again.status_code == 409 and again.json()["taskId"] == task["id"]
    (item,) = preview(client, event_id=event).json()["items"]
    assert item["existingTaskId"] == task["id"]
    # 同一对象换一种动作、或从工作台创建，同样去重。
    name = task["objectId"]
    run = seed_run(db_url, "hq", attribution("quality_issue", STOCK.region, ("product", name)))
    assert post(client, "/api/tasks", {"runId": run}).json()["taskId"] == task["id"]
    earlier = event_for(db_url, STOCK, **shifted(-10))
    assert post(client, "/api/tasks", {"eventId": earlier}).status_code == 409

    act(client, task, "reject")
    overlap = event_for(db_url, STOCK, **shifted(-6))
    assert post(client, "/api/tasks", {"eventId": overlap}).status_code == 409
    assert create(client, earlier)["status"] == "pending"


def test_permissions(client: TestClient, db_url: str) -> None:
    event = event_for(db_url, STOCK)
    task = create(client, event)
    run = seed_run(db_url, "hq", for_anomaly(CUT))

    login(client, other_region(STOCK.region))
    assert client.get("/api/tasks").json()["items"] == []
    hidden = client.get(f"/api/tasks/{task['id']}")
    missing = client.get("/api/tasks/nothing")
    assert hidden.status_code == missing.status_code == 403 and hidden.json() == missing.json()
    for op in ("confirm", "reject"):
        assert act(client, task, op).status_code == 403
        assert act(client, {"id": "nothing", "version": 1}, op).status_code == 403
    assert preview(client, event_id=event).status_code == 403
    assert post(client, "/api/tasks", {"eventId": event}).status_code == 403

    # 只能使用本人的归因结果，管理员也不例外。
    admin(client)
    assert post(client, "/api/tasks", {"runId": run}).status_code == 403
    assert preview(client, run_id=run).status_code == 403
    assert client.get(f"/api/tasks/{task['id']}").status_code == 200

    login(client, STOCK.region)
    assert [t["id"] for t in client.get("/api/tasks").json()["items"]] == [task["id"]]
    assert act(client, task, "confirm").json()["status"] == "doing"

    login(client, "hq")
    mine = post(client, "/api/tasks", {"runId": run}).json()
    assert mine["runId"] == run and mine["eventId"] is None
    login(client, CUT.region)
    assert client.get(f"/api/tasks/{mine['id']}").json()["runId"] is None
    own = seed_run(db_url, QUALITY.region, for_anomaly(QUALITY), QUALITY.region)
    login(client, QUALITY.region)
    assert post(client, "/api/tasks", {"runId": own}).status_code == 201
    client.post("/api/auth/logout")
    assert client.get("/api/tasks").status_code == 401


def test_stale_run_and_clock_limit(client: TestClient, db_url: str) -> None:
    run = seed_run(db_url, "hq", for_anomaly(STOCK))
    sql(
        db_url,
        "UPDATE app.runs SET started_at = started_at - interval '1 day' WHERE run_id = %s",
        run,
    )
    assert post(client, "/api/tasks", {"runId": run}).status_code == 409

    task = create(client, event_for(db_url, QUALITY))
    insert = (
        "INSERT INTO app.clock_advances (advance_id, idempotency_key, initiator_id, days,"
        " from_date, to_date, from_version, used_days, status, result, created_at, finished_at)"
        " VALUES (%s, %s, 'admin', %s, '2026-10-01', '2026-10-02',"
        " %s, 1, %s, '{}', now(), now())"
    )
    try:
        sql(db_url, insert, "busy", "busy", 1, -1, "pending")
        assert act(client, task, "confirm").status_code == 409
        sql(db_url, "DELETE FROM app.clock_advances")
        for i, days in enumerate((14, 14, 14, 5)):
            sql(db_url, insert, f"a{i}", f"a{i}", days, -10 - i, "done")
        assert client.get("/api/tasks").json()["remainingDays"] == 13
        late = act(client, task, "confirm")
        assert late.status_code == 409 and "13 天" in late.json()["detail"]
        sql(db_url, "UPDATE app.clock_advances SET days = 4 WHERE advance_id = 'a3'")
        assert act(client, task, "confirm").status_code == 200
    finally:
        sql(db_url, "DELETE FROM app.clock_advances")


async def test_concurrent_writes(db_url: str) -> None:
    settings = Settings(database_url=db_url)
    engine, readers = create_engine(settings), create_read_engines(settings)
    sessions = create_session_factory(engine)
    runtime = RuntimeService(sessions, sessions)
    service = TaskService(
        sessions, ScopedQueries(readers, runtime.business_date, SystemClock()), SystemClock()
    )
    try:
        body = CreateBody(event_id=event_for(db_url, STOCK))
        a, b = await asyncio.gather(
            service.create(HQ, body, "same"), service.create(HQ, body, "same")
        )
        assert a == b
        results = await asyncio.gather(
            service.decide(HQ, a.id, "confirm", 1, None, "x"),
            service.decide(HQ, a.id, "reject", 1, None, "y"),
            return_exceptions=True,
        )
        assert sum(isinstance(r, TaskConflictError) for r in results) == 1

        body = CreateBody(event_id=event_for(db_url, CUT))
        made = await asyncio.gather(
            *(service.create(HQ, body, k) for k in ("m", "n")), return_exceptions=True
        )
        assert sum(isinstance(r, TaskConflictError) for r in made) == 1
    finally:
        for e in (engine, *readers.values()):
            await e.dispose()


def test_from_real_attribution_and_advance() -> None:
    request = request_for(STOCK)
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            loader.load(conn, DATA)
        with app(url, Scripted(parse=[attr(request.metric, **request.filters)])) as client:
            turn = Turn(client, new_thread(), "为什么", "u1")
            run = turn.blocks["conclusion"]["extra"]["runId"]
            made = post(client, "/api/tasks", {"runId": run})
            assert made.status_code == 201, made.text
            task = act(client, made.json(), "confirm").json()
            assert task["action"] == "restock" and "断货" in task["evidence"]
            login(client, STOCK.region)
            # 只分析本区域时保留贡献占比。
            assert client.get(f"/api/tasks/{task['id']}").json()["evidence"] == task["evidence"]
        with client_for(url, False) as client:
            admin(client)
            assert post(client, "/api/clock/advance", {"days": 1}).status_code == 200
            now = client.get(f"/api/tasks/{task['id']}").json()
            assert (now["status"], now["version"]) == ("checking", 3)
            assert now["history"][-1]["day"] == "2026-12-31"


def test_dedupe_covers_observation(client: TestClient, db_url: str) -> None:
    task = create(client, event_for(db_url, STOCK, **shifted(-14)))
    act(client, task, "confirm")
    sql(db_url, "UPDATE app.tasks SET status = 'done', confirmed_on = '2026-12-17'")
    # 观察期到 12-23，与新窗口重叠一天。
    event = event_for(db_url, STOCK)
    assert post(client, "/api/tasks", {"eventId": event}).json()["taskId"] == task["id"]
    sql(db_url, "UPDATE app.tasks SET confirmed_on = '2026-12-16'")
    assert create(client, event)["status"] == "pending"


def test_normal_excludes_known_anomalies(client: TestClient, db_url: str) -> None:
    first, last = CUT.start - timedelta(days=28), CUT.start - timedelta(days=1)
    daily = dict(
        sql(
            db_url,
            "SELECT stat_date, visitors FROM biz.traffic_daily WHERE region_id = %s"
            " AND channel = %s AND stat_date BETWEEN %s AND %s",
            CUT.region,
            CUT.object_id,
            first,
            last,
        )
    )
    event = event_for(db_url, CUT)
    (item,) = preview(client, event_id=event).json()["items"]
    assert item["params"]["normal"] == pytest.approx(sum(daily.values()) / 4, abs=0.01)

    old = seed_event(db_url, CUT.region, attribution("unknown", CUT.region, start=first, end=first))
    sql(
        db_url,
        "UPDATE app.anomalies SET object_type = 'channel', object_id = %s WHERE anomaly_id = %s",
        CUT.object_id,
        old,
    )
    same = [v for d, v in daily.items() if d.weekday() == first.weekday() and d != first]
    rest = sum(v for d, v in daily.items() if d.weekday() != first.weekday())
    expected = Fraction(rest, 4) + Fraction(sum(same), 3)
    task = create(client, event)
    (exact,) = sql(db_url, "SELECT detail->'exact' FROM app.tasks WHERE task_id = %s", task["id"])[
        0
    ]
    assert Fraction(exact["normal"]) == expected and exact["excluded"] == [first.isoformat()]

    # 数据开始后不久的窗口没有足够的基期。
    early = event_for(db_url, STOCK, **shifted(-45))
    refused = post(client, "/api/tasks", {"eventId": early})
    assert refused.status_code == 409 and "正常水平" in refused.json()["detail"]


def test_cross_region_share_hidden_from_region(db_url: str) -> None:
    name = request_for(STOCK).filters["product"]
    with app(db_url, Scripted(parse=[attr("gmv", product=name)])) as client:
        turn = Turn(client, new_thread(), "为什么", "u1")
        task = post(client, "/api/tasks", {"runId": turn.run["runId"]}).json()
        assert "贡献占比" in task["evidence"]
        assert task["basis"]["scope"].startswith("全部区域") and task["basis"]["metric"] == "GMV"
        assert any(f[0] == "贡献占比" for f in task["basis"]["facts"])
        login(client, STOCK.region)
        seen = client.get(f"/api/tasks/{task['id']}").json()
        assert "断货" in seen["evidence"] and "贡献占比" not in seen["evidence"]
        assert seen["basis"]["facts"] and all(f[0] != "贡献占比" for f in seen["basis"]["facts"])
