"""执行日志的记录和读取权限。"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from app.agent.recorded_query import recorded_query
from app.infra.clock import FakeClock, SystemClock
from app.infra.db import create_engine, create_read_engines, create_session_factory
from app.infra.model import FakeModelClient
from app.infra.settings import Settings
from app.main import create_application
from app.modules.identity.catalog import Identity
from app.modules.runtime import runlog
from app.modules.runtime.runlog import Reader, RunLog, RunRecorder, Versions
from app.modules.runtime.service import RuntimeService, ThreadAccessError
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import semantic_version
from app.modules.semantic.query import QueryError, ScopeError
from tests.db_support import plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_agui import ask, interrupt_id_of, new_thread, post_agui, resume
from tests.integration.test_auth import PASSWORD, app_client
from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration

VERSIONS = Versions("abc123", "p1", "fake")
EAST = Identity("east", "华东", "region", "east")
HQ = Identity("hq", "总部", "headquarters")
WEEK = {"preset": "last_7_days"}


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            loader.load(conn, gen.generate(days=42, scale=0.2))
        yield url


class Env:
    def __init__(self, url: str) -> None:
        settings = Settings(database_url=url)
        self.engine = create_engine(settings)
        self.engines = create_read_engines(settings)
        factory = create_session_factory(self.engine)
        self.runtime = RuntimeService(factory, factory)
        self.log = RunLog(factory, SystemClock(), VERSIONS)
        self.queries = ScopedQueries(self.engines, self.runtime.business_date, FakeClock())

    async def start(self, who: Identity) -> tuple[str, RunRecorder]:
        thread = uuid4().hex
        now = SystemClock().now()
        await self.runtime.ensure_thread(thread, who.id, who.scope, now)
        await self.runtime.add_user_message(thread, "u1", "上周 GMV", now)
        recorder = await self.log.start(thread, "u1", who.id, who.scope)
        assert recorder is not None
        return thread, recorder


@pytest.fixture()
async def env(db_url: str) -> AsyncIterator[Env]:
    with psycopg.connect(plain(db_url)) as conn:
        conn.execute("TRUNCATE app.threads CASCADE")
    env = Env(db_url)
    yield env
    for engine in (env.engine, *env.engines.values()):
        await engine.dispose()


async def test_records_run_steps_and_query(env: Env) -> None:
    _, rec = await env.start(EAST)
    rec.set_intent("ask")
    async with rec.step("model", "parse") as step:
        rec.add_usage(120, Decimal("0.0015"))
        rec.add_usage(30, Decimal("0.0005"))
        step.detail["attempt"] = 1
    with pytest.raises(QueryError):
        await recorded_query(env.queries, rec, EAST, {"metrics": ["nope\x00"], "time_range": WEEK})
    query_id, result = await recorded_query(
        env.queries, rec, EAST, {"metrics": ["gmv", "aov"], "time_range": WEEK}
    )
    await rec.finish("succeeded")

    run = await env.log.get_run(Reader("east", "east"), rec.run_id)
    assert (run.question, run.intent, run.status) == ("上周 GMV", "ask", "succeeded")
    assert (run.tokens, run.cost) == (150, Decimal("0.002"))
    assert (run.code_version, run.prompt_version, run.model) == ("abc123", "p1", "fake")
    assert run.duration_ms is not None
    assert [(e.step_no, e.kind, e.status) for e in run.events] == [
        (1, "model", "ok"),
        (2, "query", "invalid"),
        (3, "query", "ok"),
    ]
    assert run.events[1].detail["code"] == "unknown_metric"
    assert run.events[2].detail["query_id"] == query_id

    stored = await env.log.get_query(Reader("east", "east"), query_id)
    assert stored == run.queries[0]
    assert stored.data_as_of == gen.DEFAULT_TODAY - timedelta(days=1)
    assert stored.semantic_version == semantic_version()
    assert stored.query_spec["time_range"]["end"] == str(stored.data_as_of)
    assert stored.query_spec["filters"] == [{"dimension": "region", "op": "in", "value": ["华东"]}]
    assert Decimal(stored.result["rows"][0]["aov"]) == result.rows[0]["aov"]
    assert stored.sql_text == result.sql


async def test_rejection_and_errors(env: Env) -> None:
    reader = Reader("east", "east")
    _, rec = await env.start(EAST)
    with pytest.raises(ScopeError) as info:
        await recorded_query(
            env.queries,
            rec,
            EAST,
            {"metrics": ["gmv"], "dimensions": ["region"], "time_range": WEEK},
        )
    with pytest.raises(ValueError):
        rec.set_outcome("forbidden")
    with pytest.raises(ValueError):
        await recorded_query(env.queries, rec, HQ, {"metrics": ["gmv"], "time_range": WEEK})
    rec.set_outcome("forbidden", info.value.message)
    await rec.finish("succeeded")
    await rec.finish("failed")
    run = await env.log.get_run(reader, rec.run_id)
    assert run.status == "forbidden" and run.reject_reason == info.value.message
    assert [e.status for e in run.events] == ["forbidden"] and run.queries == []

    thread, rec = await env.start(EAST)
    with pytest.raises(RuntimeError):
        async with rec.step("tool", "boom"):
            raise RuntimeError("内部细节")
    # 同一会话再次开始时，遗留的运行中记录记为失败。
    again = await env.log.start(thread, "u1", "east", "east")
    assert again is not None
    run = await env.log.get_run(reader, rec.run_id)
    assert run.status == "failed" and run.events[0].detail == {"error": "RuntimeError"}
    with pytest.raises(ThreadAccessError):
        await env.log.start(thread, "u1", "hq", "all")


async def test_read_permissions_and_paging(env: Env) -> None:
    _, mine = await env.start(EAST)
    _, other = await env.start(HQ)
    query_id, _ = await recorded_query(
        env.queries, other, HQ, {"metrics": ["gmv"], "time_range": WEEK}
    )
    await other.finish("succeeded")

    east = Reader("east", "east")
    page = await env.log.list_runs(east)
    assert page.total == 1 and [r.run_id for r in page.items] == [mine.run_id]
    for reader in (east, Reader("south", "all")):
        with pytest.raises(ThreadAccessError):
            await env.log.get_run(reader, other.run_id)
        with pytest.raises(ThreadAccessError):
            await env.log.get_query(reader, query_id)
    # 权限收窄后看不到原先范围更大的记录。
    narrowed = Reader("hq", "east")
    assert (await env.log.list_runs(narrowed)).total == 0
    with pytest.raises(ThreadAccessError):
        await env.log.get_query(narrowed, query_id)

    admin = Reader("admin", "all", all_users=True)
    first = await env.log.list_runs(admin, page=1, page_size=1)
    second = await env.log.list_runs(admin, page=2, page_size=1)
    assert first.total == 2
    assert [first.items[0].run_id, second.items[0].run_id] == [other.run_id, mine.run_id]
    assert (await env.log.list_runs(admin, status="running")).total == 1
    assert (await env.log.get_query(admin, query_id)).scope == "all"


async def test_cancelled_step_is_error(env: Env) -> None:
    _, rec = await env.start(EAST)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05), rec.step("model", "slow"):
            await asyncio.sleep(5)
    run = await env.log.get_run(Reader("east", "east"), rec.run_id)
    assert run.events[0].status == "error"


async def test_log_failures(env: Env, db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runlog, "WRITE_TIMEOUT", 0.3)
    thread, rec = await env.start(EAST)
    with psycopg.connect(plain(db_url)) as blocker:
        blocker.execute("LOCK TABLE app.runs, app.run_events IN EXCLUSIVE MODE")
        async with asyncio.timeout(10):
            assert await env.log.start(thread, "u1", "east", "east") is None
            await rec.event("step", "blocked", "ok", 1)
            await rec.finish("succeeded")
        blocker.rollback()
        blocker.execute("REVOKE INSERT ON app.query_results FROM app_rw")
    try:
        with pytest.raises(DBAPIError):
            await recorded_query(env.queries, rec, EAST, {"metrics": ["gmv"], "time_range": WEEK})
    finally:
        with psycopg.connect(plain(db_url)) as conn:
            conn.execute("GRANT INSERT ON app.query_results TO app_rw")
    run = await env.log.get_run(Reader("east", "east"), rec.run_id)
    assert run.status == "running" and [e.status for e in run.events] == ["error"]


def test_api_works_without_log(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runlog, "WRITE_TIMEOUT", 0)
    login(client, "hq")
    thread = new_thread()
    interrupt_id_of(post_agui(client, ask(thread)))
    assert runs_of(client, thread) == []


def runs_of(client: TestClient, thread: str) -> list[dict]:
    items = client.get("/api/runs", params={"thread_id": thread}).json()["items"]
    return items


def test_api_records_runs(client: TestClient) -> None:
    assert client.get("/api/runs").status_code == 401
    login(client, "east")
    thread = new_thread()
    first = ask(thread, "记录这次提问")
    pending = interrupt_id_of(post_agui(client, first))
    post_agui(client, resume(thread, pending))

    done, paused = runs_of(client, thread)
    assert (paused["status"], done["status"]) == ("interrupted", "succeeded")
    assert paused["turnId"] == done["turnId"] == "u1"
    found = client.get("/api/runs", params={"client_run_id": first["runId"]}).json()["items"]
    assert [r["runId"] for r in found] == [paused["runId"]]
    assert done["question"] == "记录这次提问" and done["scope"] == "east"
    assert done["model"] == "fake" and done["codeVersion"]
    detail = client.get(f"/api/runs/{paused['runId']}").json()
    assert "ingest" in [e["name"] for e in detail["events"]]
    detail = client.get(f"/api/runs/{done['runId']}").json()
    assert "finish" in [e["name"] for e in detail["events"]]
    assert client.get("/api/runs", params={"page_size": 1000}).status_code == 422

    login(client, "hq")
    assert runs_of(client, thread) == []
    assert client.get(f"/api/runs/{done['runId']}").status_code == 403
    assert client.get("/api/query-results/missing").status_code == 403

    with app_client(PASSWORD) as admin:
        admin.post("/api/auth/admin", json={"password": PASSWORD})
        assert len(runs_of(admin, thread)) == 2
        assert admin.get(f"/api/runs/{done['runId']}").status_code == 200


class BrokenModel(FakeModelClient):
    async def complete(self, prompt: str) -> str:
        raise RuntimeError("内部细节")


def test_api_records_failure() -> None:
    with TestClient(create_application(model=BrokenModel())) as client:
        login(client, "hq")
        thread = new_thread()
        post_agui(client, ask(thread))
        (run,) = runs_of(client, thread)
        assert run["status"] == "failed"
        assert "内部细节" not in client.get(f"/api/runs/{run['runId']}").text
