"""后台任务队列、巡检入口和新表约束。"""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import errors
from pydantic import SecretStr

from app.infra.db import create_engine, create_read_engines, create_session_factory
from app.infra.settings import Settings
from app.main import create_application
from app.modules.analysis.patrol import PATROL, PatrolService
from app.modules.runtime.jobs import Job, JobPolicy, JobQueue, JobWorker, PermanentJobError
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from tests.db_support import connect_as, plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_auth import PASSWORD
from tests.integration.test_clarify import sql
from tests.integration.test_semantic_query import FIXTURE

pytestmark = pytest.mark.integration


class TickClock:
    def __init__(self) -> None:
        self.at = datetime(2026, 12, 30, 4, tzinfo=UTC)

    def now(self) -> datetime:
        return self.at

    def advance(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)


@pytest.fixture(scope="module")
def shared_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(FIXTURE.encode())
        yield url


@pytest.fixture()
def db_url(shared_url: str) -> str:
    sql(shared_url, "TRUNCATE app.tasks, app.anomalies, app.jobs, app.clock")
    sql(shared_url, "INSERT INTO app.clock VALUES (1, '2026-12-30', 1, NULL, now())")
    return shared_url


@pytest.fixture()
async def queue(db_url: str) -> AsyncIterator[JobQueue]:
    engine = create_engine(Settings(database_url=db_url))
    yield JobQueue(create_session_factory(engine), TickClock())
    await engine.dispose()


def tick(queue: JobQueue, seconds: float) -> None:
    assert isinstance(queue.clock, TickClock)
    queue.clock.advance(seconds)


async def load(queue: JobQueue, job: Job) -> Job:
    found = await queue.get(job.job_id)
    assert found is not None
    return found


async def test_records_initiator_and_scope(queue: JobQueue) -> None:
    seen: list[Job] = []

    async def handler(job: Job) -> dict[str, Any]:
        seen.append(job)
        return {"ok": True}

    job, created = await queue.enqueue("demo", "east", "east", {"n": 1})
    assert created and job.status == "queued"
    worker = JobWorker(queue, {"demo": handler})
    assert await worker.run_once()
    assert not await worker.run_once()
    assert (seen[0].initiator_id, seen[0].scope, seen[0].payload) == ("east", "east", {"n": 1})
    done = await load(queue, job)
    assert (done.status, done.attempts, done.result) == ("succeeded", 1, {"ok": True})
    assert done.locked_until is None and done.finished_at is not None


async def test_dedupe(queue: JobQueue) -> None:
    made = await asyncio.gather(
        *(queue.enqueue("demo", "system", "all", {}, dedupe_key="k") for _ in range(5))
    )
    assert sum(created for _, created in made) == 1
    assert len({job.job_id for job, _ in made}) == 1
    claimed = await queue.claim(["demo"])
    assert claimed and await queue.succeed(claimed, {})
    again, created = await queue.enqueue("demo", "system", "all", {}, dedupe_key="k")
    assert not created and again.job_id == claimed.job_id

    made = await asyncio.gather(
        *(queue.enqueue("solo", "admin", "all", {}, exclusive="v") for _ in range(5))
    )
    assert sum(created for _, created in made) == 1
    claimed = await queue.claim(["solo"])
    assert claimed and await queue.succeed(claimed, {})
    old, created = await queue.enqueue("solo", "admin", "all", {}, exclusive="v")
    assert created
    held = await queue.claim(["solo"])
    new, created = await queue.enqueue("solo", "admin", "all", {"v": 2}, exclusive="v")
    assert created and (await load(queue, old)).last_error == "Superseded"
    assert held and not await queue.succeed(held, {})
    assert (await load(queue, new)).status == "queued"


async def test_failed_job_frees_dedupe_key(queue: JobQueue) -> None:
    job, _ = await queue.enqueue("demo", "system", "all", {}, dedupe_key="k")
    claimed = await queue.claim(["demo"])
    assert claimed and await queue.fail(claimed, "x", retry=False)
    again, created = await queue.enqueue("demo", "system", "all", {}, dedupe_key="k")
    assert created and again.job_id != job.job_id


async def test_retry_with_backoff(queue: JobQueue) -> None:
    calls = 0

    async def flaky(_: Job) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise RuntimeError("内部细节")
        return {}

    job, _ = await queue.enqueue("demo", "system", "all", {})
    worker = JobWorker(queue, {"demo": flaky})
    await worker.run_once()
    waiting = await load(queue, job)
    assert (waiting.status, waiting.attempts, waiting.last_error) == ("queued", 1, "RuntimeError")
    tick(queue, 4)
    assert not await worker.run_once()
    tick(queue, 1)
    assert await worker.run_once()
    tick(queue, 9)
    assert not await worker.run_once()
    tick(queue, 1)
    assert await worker.run_once()
    done = await load(queue, job)
    assert (done.status, done.attempts, done.last_error) == ("succeeded", 3, None)


async def test_gives_up(queue: JobQueue) -> None:
    async def broken(_: Job) -> dict[str, Any]:
        raise RuntimeError

    async def hopeless(_: Job) -> dict[str, Any]:
        raise PermanentJobError

    worker = JobWorker(queue, {"a": broken, "b": hopeless})
    job, _ = await queue.enqueue("a", "system", "all", {}, max_attempts=2)
    await worker.run_once()
    tick(queue, 60)
    await worker.run_once()
    assert (await load(queue, job)).status == "failed"
    other, _ = await queue.enqueue("b", "system", "all", {})
    await worker.run_once()
    failed = await load(queue, other)
    assert (failed.status, failed.attempts) == ("failed", 1)


async def test_lease_expiry_and_fencing(queue: JobQueue) -> None:
    job, _ = await queue.enqueue("demo", "system", "all", {}, max_attempts=2)
    claims = await asyncio.gather(*(queue.claim(["demo"]) for _ in range(4)))
    (first,) = [c for c in claims if c]
    tick(queue, 50)
    assert await queue.renew(first)
    tick(queue, 50)
    assert await queue.claim(["demo"]) is None
    tick(queue, 10)
    second = await queue.claim(["demo"])
    assert second and second.attempts == 2
    assert not await queue.renew(first)
    assert not await queue.succeed(first, {})
    assert not await queue.fail(first, "x")
    tick(queue, 60)
    assert await queue.claim(["demo"]) is None
    failed = await load(queue, job)
    assert (failed.status, failed.last_error) == ("failed", "LeaseExpired")


async def test_worker_renews_and_stops_when_lease_lost(queue: JobQueue, db_url: str) -> None:
    queue.policy = JobPolicy(lease=timedelta(seconds=0.3))
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow(_: Job) -> dict[str, Any]:
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return {}

    job, _ = await queue.enqueue("demo", "system", "all", {})
    running = asyncio.create_task(JobWorker(queue, {"demo": slow}).run_once())
    await asyncio.wait_for(started.wait(), 5)
    before = (await load(queue, job)).locked_until
    tick(queue, 0.2)
    async with asyncio.timeout(5):
        while (await load(queue, job)).locked_until == before:
            await asyncio.sleep(0.05)
    after = (await load(queue, job)).locked_until
    assert before and after and after > before
    sql(db_url, "UPDATE app.jobs SET lease_token = 'other'")
    assert await asyncio.wait_for(running, 5)
    assert cancelled.is_set()
    assert (await load(queue, job)).lease_token == "other"


async def test_timeout_and_shutdown(queue: JobQueue) -> None:
    queue.policy = JobPolicy(timeout=0.1)
    started = asyncio.Event()

    async def slow(_: Job) -> dict[str, Any]:
        started.set()
        await asyncio.sleep(30)
        return {}

    job, _ = await queue.enqueue("demo", "system", "all", {})
    worker = JobWorker(queue, {"demo": slow})
    await worker.run_once()
    assert (await load(queue, job)).last_error == "TimeoutError"

    queue.policy = JobPolicy()
    tick(queue, 10)
    started.clear()
    worker.wake()
    await asyncio.wait_for(started.wait(), 5)
    await worker.stop()
    released = await load(queue, job)
    assert (released.status, released.attempts) == ("queued", 1)


async def test_patrol_follows_job_scope(db_url: str) -> None:
    settings = Settings(database_url=db_url)
    engine = create_engine(settings)
    readers = create_read_engines(settings)
    sessions = create_session_factory(engine)
    clock = TickClock()
    runtime = RuntimeService(sessions, sessions)
    queue = JobQueue(sessions, clock)
    patrol = PatrolService(queue, runtime, ScopedQueries(readers, runtime.business_date, clock))
    worker = JobWorker(queue, {PATROL: patrol.run})
    payload = {"trigger": "manual", "start": "2026-12-23", "end": "2026-12-29"}
    try:
        job, _ = await queue.enqueue(PATROL, "admin", "east", {**payload, "clock_version": 1})
        await worker.run_once()
        done = await load(queue, job)
        assert done.status == "succeeded" and done.result
        assert done.result["regions"] == ["east"]

        stale, _ = await queue.enqueue(PATROL, "admin", "all", {**payload, "clock_version": 0})
        await worker.run_once()
        assert (await load(queue, stale)).status == "failed"
    finally:
        for e in (engine, *readers.values()):
            await e.dispose()


def client_for(url: str, auto: bool) -> TestClient:
    settings = Settings(
        database_url=url,
        checkpoint_database_url=plain(url),
        admin_password=SecretStr(PASSWORD),
        patrol_on_startup=auto,
    )
    return TestClient(create_application(settings=settings))


def wait_done(client: TestClient) -> dict[str, Any]:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        patrol = client.get("/api/patrols/latest").json()["patrol"]
        if patrol and patrol["status"] in ("succeeded", "failed"):
            return patrol
        time.sleep(0.1)
    raise AssertionError("巡检没有结束")


def admin(client: TestClient) -> None:
    assert client.post("/api/auth/admin", json={"password": PASSWORD}).status_code == 200


def test_auto_patrol_once_per_clock_version(db_url: str) -> None:
    with client_for(db_url, True) as client:
        admin(client)
        first = wait_done(client)
        assert first["status"] == "succeeded"
        assert (first["trigger"], first["initiatorId"], first["scope"]) == (
            "auto",
            "system",
            "all",
        )
        assert (first["start"], first["end"]) == ("2026-12-23", "2026-12-29")
        assert first["result"]["regions"] == ["east", "south"]
    with client_for(db_url, True) as client:
        admin(client)
        assert wait_done(client)["jobId"] == first["jobId"]
    # 旧版本遗留的任务不能挡住新版本的巡检。
    sql(
        db_url,
        "INSERT INTO app.jobs (job_id, kind, initiator_id, scope, payload, status,"
        " attempts, max_attempts, run_after, created_at)"
        " SELECT 'stale', kind, 'admin', 'all', payload, 'queued', 0, 3,"
        " now() + interval '1 day', now() FROM app.jobs",
    )
    sql(db_url, "UPDATE app.clock SET version = 2")
    with client_for(db_url, True) as client:
        admin(client)
        latest = wait_done(client)
        assert latest["jobId"] not in (first["jobId"], "stale")
        assert latest["status"] == "succeeded"
    assert sql(db_url, "SELECT count(*) FROM app.jobs") == [(3,)]


def test_manual_patrol_admin_only(db_url: str) -> None:
    assert Settings.model_fields["patrol_on_startup"].default is False
    with client_for(db_url, False) as client:
        assert client.post("/api/patrols").status_code == 401
        for who in ("hq", "east"):
            login(client, who)
            assert client.post("/api/patrols").status_code == 403
            assert client.get("/api/patrols/latest").status_code == 403
        admin(client)
        assert client.get("/api/patrols/latest").json() == {"patrol": None}
        assert sql(db_url, "SELECT count(*) FROM app.jobs") == [(0,)]

        # 请求体里的范围和发起人不生效。
        response = client.post("/api/patrols", json={"scope": "east", "initiatorId": "hq"})
        assert response.status_code == 202 and response.json()["created"]
        done = wait_done(client)
        assert (done["trigger"], done["initiatorId"], done["scope"]) == ("manual", "admin", "all")
        assert done["status"] == "succeeded"

        sql(
            db_url,
            "INSERT INTO app.jobs (job_id, kind, initiator_id, scope, payload, status,"
            " attempts, max_attempts, run_after, created_at)"
            " SELECT 'busy', kind, 'admin', 'all', payload, 'queued', 0, 3,"
            " now() + interval '1 day', now() FROM app.jobs",
        )
        again = client.post("/api/patrols").json()
        assert not again["created"] and again["patrol"]["jobId"] == "busy"

        sql(db_url, "DELETE FROM app.clock")
        assert client.post("/api/patrols").status_code == 409


def test_leftover_job_resumes_only_when_enabled(db_url: str) -> None:
    sql(
        db_url,
        "INSERT INTO app.jobs (job_id, kind, initiator_id, scope, payload, status,"
        " attempts, max_attempts, run_after, created_at) VALUES ('left', 'patrol', 'admin',"
        " 'all', %s, 'queued', 0, 3, now(), now())",
        '{"trigger": "manual", "start": "2026-12-23", "end": "2026-12-29", "clock_version": 1}',
    )
    with client_for(db_url, False) as client:
        admin(client)
        time.sleep(0.3)
        assert client.get("/api/patrols/latest").json()["patrol"]["status"] == "queued"
    with client_for(db_url, True) as client:
        admin(client)
        done = wait_done(client)
        assert (done["jobId"], done["status"]) == ("left", "succeeded")


ANOMALY = (
    "INSERT INTO app.anomalies (anomaly_id, event_id, region_id, object_type, object_id,"
    " metric, period_start, anomaly_date, baseline, current_value, impact_amount, is_lead,"
    " evidence, created_at) VALUES (%s, 'e1', 'east', 'product', '口红', 'gmv',"
    " '2026-12-23', '2026-12-29', 40000, 20000, 20000, true, '{}', now())"
)
TASK = (
    "INSERT INTO app.tasks (task_id, anomaly_id, region_id, object_id, metric, action,"
    " time_window, status, version, idempotency_key, attempt, created_at, updated_at)"
    " VALUES (%s, 'a1', %s, '口红', 'gmv', 'restock',"
    " '2026-12-23/2026-12-29', 'pending', 1, %s, %s, now(), now())"
)


def test_table_constraints(db_url: str) -> None:
    with connect_as(db_url, "app_rw") as conn:
        conn.execute(ANOMALY.encode(), ("a1",))
        conn.execute(TASK.encode(), ("t1", "east", "k1", 0))
        conn.execute(TASK.encode(), ("t2", "east", "k2", 1))
        for query, params, error in (
            (ANOMALY, ("a2",), errors.UniqueViolation),
            (TASK, ("t3", "east", "k3", 0), errors.UniqueViolation),
            (TASK, ("t3", "east", "k3", 2), errors.CheckViolation),
            (TASK, ("t3", "south", "k3", 0), errors.ForeignKeyViolation),
        ):
            with pytest.raises(error):
                conn.execute(query.encode(), params)
    for role in ("ro_hq", "ro_east"):
        with connect_as(db_url, role) as conn:
            for table in ("jobs", "anomalies", "tasks"):
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(f"SELECT * FROM app.{table}".encode())
