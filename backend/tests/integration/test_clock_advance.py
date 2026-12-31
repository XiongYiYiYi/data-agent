"""时钟推进接口、并发、幂等和中断恢复。"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_session_factory
from app.infra.settings import Settings
from app.infra.simulation import SimulatedData
from app.modules.runtime.advance import AdvanceError, ClockService
from tests.db_support import connect_as, plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_clarify import sql
from tests.integration.test_jobs import admin, client_for, wait_done
from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration

TODAY = gen.DEFAULT_TODAY
DATA = gen.generate(seed=7, days=42, scale=0.2)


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
async def parts(db_url: str) -> AsyncIterator[tuple[Any, SimulatedData]]:
    settings = Settings(database_url=db_url)
    engine = create_engine(settings)
    yield create_session_factory(engine), SimulatedData(settings)
    await engine.dispose()


async def no_patrol() -> str | None:
    return None


def push(client: TestClient, days: Any, key: str = "k1") -> Any:
    return client.post("/api/clock/advance", json={"days": days}, headers={"Idempotency-Key": key})


def snapshot(url: str) -> dict[str, set[tuple[Any, ...]]]:
    return {
        name: set(sql(url, f"SELECT * FROM {name}"))
        for name in gen.COLUMNS
        if name.startswith("biz.")
    }


def clock_of(url: str) -> tuple[Any, ...]:
    return sql(url, "SELECT current_date_cn, version FROM app.clock")[0]


def test_admin_only_and_validation(db_url: str) -> None:
    before = clock_of(db_url)
    with client_for(db_url, False) as client:
        assert push(client, 1).status_code == 401
        assert client.get("/api/clock").status_code == 401
        for who in ("hq", "east"):
            login(client, who)
            assert push(client, 1).status_code == 403
            assert client.get("/api/clock").status_code == 403
        admin(client)
        for bad in (0, 15, -1, 1.5, "3"):
            assert push(client, bad).status_code == 422
        assert client.post("/api/clock/advance", json={"days": 1}).status_code == 422
        state = client.get("/api/clock").json()
        assert (state["today"], state["usedDays"], state["remainingDays"]) == (
            TODAY.isoformat(),
            0,
            60,
        )
        assert state["lastDate"] == (TODAY + timedelta(days=60)).isoformat()
    assert clock_of(db_url) == before


def test_advance_appends_and_patrols(db_url: str) -> None:
    old = snapshot(db_url)
    _, version = clock_of(db_url)
    with client_for(db_url, False) as client:
        admin(client)
        first = push(client, 2)
        assert first.status_code == 200, first.text
        body = first.json()
        assert (body["fromDate"], body["toDate"], body["usedDays"]) == (
            "2026-12-30",
            "2027-01-01",
            2,
        )
        assert body["initiatorId"] == "admin"
        assert clock_of(db_url) == (date(2027, 1, 1), version + 1)
        assert push(client, 2).json() == body
        assert push(client, 3).status_code == 409
        assert clock_of(db_url) == (date(2027, 1, 1), version + 1)

        patrol = wait_done(client)
        assert patrol["jobId"] == body["patrolJobId"]
        assert (patrol["trigger"], patrol["status"]) == ("auto", "succeeded")
        assert (patrol["start"], patrol["end"]) == ("2026-12-25", "2026-12-31")
        state = client.get("/api/clock").json()
        assert state["history"] == [body] and state["remainingDays"] == 58

    new = snapshot(db_url)
    for name, rows in old.items():
        assert rows <= new[name], name
    assert len(new["biz.traffic_daily"]) == len(old["biz.traffic_daily"]) + 24
    assert len(new["biz.orders"]) > len(old["biz.orders"])
    assert sql(db_url, "SELECT max(paid_date) FROM biz.orders") == [(date(2026, 12, 31),)]
    assert sql(db_url, "SELECT last_advance_key FROM app.clock") == [("k1",)]


async def test_concurrent_and_replay(db_url: str, parts: tuple[Any, SimulatedData]) -> None:
    sessions, data = parts
    # 两个实例模拟两个进程。
    a, b = (ClockService(sessions, SystemClock(), data, no_patrol) for _ in range(2))
    same = await asyncio.gather(a.advance("admin", 1, "x"), b.advance("admin", 1, "x"))
    assert same[0] == same[1]
    both = await asyncio.gather(a.advance("admin", 1, "y"), b.advance("admin", 2, "z"))
    assert sorted(r.used_days for r in both)[-1] == 4
    assert clock_of(db_url)[0] == TODAY + timedelta(days=4)
    assert await a.advance("admin", 1, "x") == same[0]


async def test_total_limit_and_reload(db_url: str, parts: tuple[Any, SimulatedData]) -> None:
    sessions, data = parts

    async def skip(*_: Any) -> None:
        return None

    fake = ClockService(sessions, SystemClock(), skip, no_patrol)
    for i in range(4):
        await fake.advance("admin", 14, f"s{i}")
    with pytest.raises(AdvanceError, match="还剩 4 天"):
        await fake.advance("admin", 5, "over")
    assert (await fake.advance("admin", 4, "last")).used_days == 60
    with pytest.raises(AdvanceError):
        await fake.advance("admin", 1, "more")
    assert (await fake.advance("admin", 4, "last")).used_days == 60

    with psycopg.connect(plain(db_url)) as conn:
        loader.load(conn, DATA)
    real = ClockService(sessions, SystemClock(), data, no_patrol)
    assert (await real.state()).used_days == 0
    assert (await real.advance("admin", 1, "last")).to_date == TODAY + timedelta(days=1)


async def test_resume_after_crash(db_url: str, parts: tuple[Any, SimulatedData]) -> None:
    sessions, data = parts

    async def crash(start: date, until: date, version: int) -> None:
        await data(start, until, version)
        raise RuntimeError("写入数据后中断")

    broken = ClockService(sessions, SystemClock(), crash, no_patrol)
    with pytest.raises(RuntimeError):
        await broken.advance("admin", 2, "c1")
    assert clock_of(db_url)[0] == TODAY
    written = snapshot(db_url)

    service = ClockService(sessions, SystemClock(), data, no_patrol)
    assert await service.resume()
    assert not await service.resume()
    assert clock_of(db_url)[0] == TODAY + timedelta(days=2)
    assert snapshot(db_url) == written
    assert (await service.advance("admin", 2, "c1")).used_days == 2

    # 下一次推进也会先补完中断的那次。
    with pytest.raises(RuntimeError):
        await broken.advance("admin", 1, "c2")
    assert (await service.advance("admin", 1, "c3")).used_days == 4


async def test_steps_give_same_data(db_url: str, parts: tuple[Any, SimulatedData]) -> None:
    sessions, data = parts
    service = ClockService(sessions, SystemClock(), data, no_patrol)
    await service.advance("admin", 3, "a")
    once = snapshot(db_url)
    with psycopg.connect(plain(db_url)) as conn:
        loader.load(conn, DATA)
    # 旧库没有记录生成参数时从数据反推。
    sql(db_url, "DELETE FROM eval.sim_runs")
    await service.advance("admin", 1, "a")
    await service.advance("admin", 2, "b")
    assert snapshot(db_url) == once
    with connect_as(db_url, "eval_rw") as conn:
        assert conn.execute("SELECT seed, days FROM eval.sim_runs").fetchall() == [(7, 42)]


async def test_foreign_data_is_refused(db_url: str, parts: tuple[Any, SimulatedData]) -> None:
    sessions, data = parts
    sql(db_url, "DELETE FROM eval.sim_runs")
    sql(db_url, "UPDATE biz.traffic_daily SET visitors = visitors + 1")
    service = ClockService(sessions, SystemClock(), data, no_patrol)
    with pytest.raises(AdvanceError):
        await service.advance("admin", 1, "a")
    assert sql(db_url, "SELECT count(*) FROM app.clock_advances") == [(0,)]
    assert clock_of(db_url)[0] == TODAY


async def test_missed_patrol_is_retried(db_url: str, parts: tuple[Any, SimulatedData]) -> None:
    sessions, data = parts
    calls: list[int] = []

    async def flaky() -> str | None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("登记失败")
        return "job-1"

    service = ClockService(sessions, SystemClock(), data, flaky)
    first = await service.advance("admin", 1, "p1")
    assert first.patrol_job_id is None and clock_of(db_url)[0] == first.to_date
    assert await service.resume()
    assert not await service.resume()
    assert (await service.advance("admin", 1, "p1")).patrol_job_id == "job-1"
    assert len(calls) == 2
