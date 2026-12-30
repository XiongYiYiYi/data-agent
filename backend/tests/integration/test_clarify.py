"""澄清的中断、恢复、取消，检查点对账，以及运行生命周期。"""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import psycopg
import pytest
from ag_ui.core import RunErrorEvent, RunFinishedEvent
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent import ask as flow
from app.agent.ask import TurnError
from app.api.sanitize import parse_run_input
from app.core.model import ChatMessage, ModelError, ModelReply
from app.infra.model import FakeChatModel
from app.infra.settings import Settings
from app.main import create_application
from app.modules.identity.catalog import SESSION_COOKIE, Identity
from app.modules.identity.service import AuthService
from app.modules.runtime import runlog
from app.modules.runtime.runlog import RunRecorder
from app.modules.runtime.service import RuntimeService
from tests.db_support import plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_agui import (
    ask,
    finished,
    history,
    interrupt_id_of,
    new_thread,
    parse_sse,
    post_agui,
    resume,
)
from tests.integration.test_ask import WIDE, Turn, app, one, q
from tests.integration.test_semantic_query import CLOCK, FIXTURE, PERIOD

pytestmark = pytest.mark.integration

HQ = Identity("hq", "总部", "headquarters")


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(FIXTURE.encode())
        yield url


def clarify(**draft: Any) -> dict[str, Any]:
    return {
        "intent": "clarify",
        "message": "要看哪个指标？",
        "options": ["gmv", "paid_orders"],
        "query": {"time_range": PERIOD, **draft},
    }


def choose(thread: str, iid: str, metric: str = "gmv") -> dict[str, Any]:
    return resume(thread, iid, {"metric": metric})


def cancel(thread: str, iid: str) -> dict[str, Any]:
    payload = resume(thread, iid)
    payload["resume"] = [{"interruptId": iid, "status": "cancelled"}]
    return payload


def send(client: TestClient, payload: dict[str, Any]) -> list[dict[str, Any]]:
    response = client.post("/api/ask", json=payload)
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


def status(client: TestClient, payload: dict[str, Any]) -> int:
    return client.post("/api/ask", json=payload).status_code


def blocks(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {e["value"]["kind"]: e["value"] for e in events if e["type"] == "CUSTOM"}


def run_of(client: TestClient, payload: dict[str, Any]) -> dict[str, Any]:
    (item,) = client.get("/api/runs", params={"client_run_id": payload["runId"]}).json()["items"]
    return client.get(f"/api/runs/{item['runId']}").json()


def sql(url: str, statement: str, *args: Any) -> list[tuple[Any, ...]]:
    with psycopg.connect(plain(url), autocommit=True) as conn:
        cursor = conn.execute(statement.encode(), args)
        return cursor.fetchall() if cursor.description else []


def checkpoints(url: str, thread: str) -> int:
    return sql(
        url, "SELECT count(*) FROM checkpoint.checkpoints WHERE thread_id = %s", f"ask/{thread}"
    )[0][0]


def pause(client: TestClient, thread: str) -> str:
    return interrupt_id_of(send(client, ask(thread, "看看情况")))


def fail_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*args: Any, **kw: Any) -> Any:
        raise RuntimeError("落库失败")

    monkeypatch.setattr(RuntimeService, "commit_turn", broken)


def test_clarify_and_resume_across_restart(db_url: str) -> None:
    thread = new_thread()
    east = {"dimension": "region", "op": "eq", "value": "华东"}
    with app(db_url, FakeChatModel([clarify(filters=[east])])) as client:
        first = ask(thread, "华东情况如何")
        events = send(client, first)
        iid = interrupt_id_of(events)
        schema = finished(events)["outcome"]["interrupts"][0]["responseSchema"]
        assert [o["const"] for o in schema["properties"]["metric"]["oneOf"]] == [
            "gmv",
            "paid_orders",
        ]
        block = blocks(events)["clarification"]
        assert block["extra"]["interruptId"] == iid
        stored = history(client, thread)
        assert stored["interrupt"]["interrupts"][0]["id"] == iid
        assert "checkpoint" not in json.dumps(stored) and "checkpoint" not in json.dumps(events)
        assert run_of(client, first)["status"] == "interrupted"
        assert status(client, ask(thread, "GMV", "u2")) == 409
    assert checkpoints(db_url, thread) > 0

    model = FakeChatModel()
    with app(db_url, model) as client:
        second = choose(thread, iid)
        events = send(client, second)
        assert "outcome" not in finished(events)
        assert "华东：GMV为 450.00元" in blocks(events)["conclusion"]["body"]
        assert blocks(events)["conclusion"]["turnId"] == "u1"
        run = run_of(client, second)
        assert run["status"] == "succeeded" and run["question"] == "华东情况如何"
        stored = history(client, thread)
        assert stored["interrupt"] is None and stored["running"] is False
        assert stored["lastRun"]["runId"] == run["runId"]
        assert [b["kind"] for b in stored["contentBlocks"]] == [
            "clarification",
            "table",
            "evidence",
            "conclusion",
        ]
        assert status(client, second) == 409
    assert model.calls == [] and checkpoints(db_url, thread) == 0
    ((last,),) = sql(db_url, "SELECT last_query FROM app.threads WHERE id = %s", thread)
    assert last["metrics"] == ["gmv"]


def test_resume_revalidates(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    with app(db_url, FakeChatModel([clarify()])) as client:
        iid = pause(client, thread)
        assert status(client, choose(thread, iid, "aov")) == 422
        assert status(client, resume(thread, iid, {})) == 422
        assert status(client, choose(thread, "other")) == 409
        assert client.post("/api/agui", json=choose(thread, iid)).status_code == 409
        with monkeypatch.context() as patch:
            patch.setattr(flow, "compatible", lambda *a: False)
            assert status(client, choose(thread, iid)) == 422
        with monkeypatch.context() as patch:

            async def other(self: Any, token: str | None) -> Identity:
                return Identity("east", "华东", "region", "east")

            patch.setattr(AuthService, "resolve", other)
            assert status(client, choose(thread, iid)) == 403
            assert status(client, cancel(thread, iid)) == 403
        client.post("/api/auth/logout")
        assert status(client, choose(thread, iid)) == 401
        login(client, "hq")
        assert history(client, thread)["interrupt"]["interrupts"][0]["id"] == iid
        assert "conclusion" in blocks(send(client, choose(thread, iid)))

        legacy = new_thread()
        old = interrupt_id_of(post_agui(client, ask(legacy)))
        assert status(client, choose(legacy, old)) == 409
        assert status(client, cancel(legacy, old)) == 409
        assert history(client, legacy)["interrupt"] is not None


def test_resume_after_scope_change(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    with app(db_url, FakeChatModel([clarify()])) as client:
        login(client, "east")
        iid = pause(client, thread)

        async def widened(self: Any, token: str | None) -> Identity:
            return Identity("east", "华东", "headquarters")

        monkeypatch.setattr(AuthService, "resolve", widened)
        assert status(client, choose(thread, iid)) == 403
        assert finished(send(client, cancel(thread, iid)))["outcome"]["type"] == "cancelled"


def test_clarify_checks_scope(db_url: str) -> None:
    south = {"dimension": "region", "value": "华南"}
    turn, _ = one(db_url, [clarify(filters=[south])], user="east")
    assert turn.run["status"] == "forbidden" and "clarification" not in turn.blocks


def test_cancel(db_url: str) -> None:
    thread = new_thread()
    model = FakeChatModel([clarify(), q()])
    with app(db_url, model) as client:
        iid = pause(client, thread)
        payload = cancel(thread, iid)
        events = send(client, payload)
        assert finished(events)["outcome"]["type"] == "cancelled"
        assert blocks(events)["notice"]["extra"]["code"] == "cancelled"
        run = run_of(client, payload)
        assert run["status"] == "cancelled" and run["queries"] == []
        assert history(client, thread)["interrupt"] is None
        assert checkpoints(db_url, thread) == 0
        assert status(client, choose(thread, iid)) == 409
        assert Turn(client, thread, "GMV", "u2").run["status"] == "succeeded"


def test_retry_uses_new_choice(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    # 条件有误时恢复后要重新解析，借此制造恢复途中的失败。
    model = FakeChatModel([clarify(limit=0), ModelError("HTTP 500"), q(), q()])
    with app(db_url, model) as client:
        iid = pause(client, thread)
        failed = send(client, choose(thread, iid, "gmv"))
        assert failed[-1]["type"] == "RUN_ERROR" and failed[-1]["code"] == "model_error"
        assert blocks(failed) == {}
        stored = history(client, thread)
        assert stored["interrupt"]["interrupts"][0]["id"] == iid
        assert (stored["lastRun"]["status"], stored["lastRun"]["reason"]) == (
            "failed",
            "model_error",
        )
        assert len(stored["contentBlocks"]) == 1

        with monkeypatch.context() as patch:
            fail_commit(patch)
            assert send(client, choose(thread, iid, "gmv"))[-1]["type"] == "RUN_ERROR"
        retry = choose(thread, iid, "paid_orders")
        events = send(client, retry)
        assert "支付订单数" in blocks(events)["conclusion"]["body"]
        assert run_of(client, retry)["queries"][0]["querySpec"]["metrics"] == ["paid_orders"]


def test_backfill_after_failed_commit(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    model = FakeChatModel([q(), clarify(), q()])
    with app(db_url, model) as client:
        with monkeypatch.context() as patch:
            fail_commit(patch)
            events = send(client, ask(thread, "GMV"))
            assert events[-1]["type"] == "RUN_ERROR" and blocks(events) == {}
            assert history(client, thread)["contentBlocks"] == []

        iid = interrupt_id_of(send(client, ask(thread, "看看情况", "u2")))
        stored = history(client, thread)["contentBlocks"]
        assert [b["turnId"] for b in stored] == ["u1", "u1", "u1", "u2"]

        with monkeypatch.context() as patch:
            fail_commit(patch)
            assert send(client, choose(thread, iid))[-1]["type"] == "RUN_ERROR"
        assert history(client, thread)["interrupt"] is not None
        retry = choose(thread, iid)
        events = send(client, retry)
        assert "700.00元" in blocks(events)["conclusion"]["body"]
        run = run_of(client, retry)
        assert run["status"] == "succeeded" and [e["name"] for e in run["events"]] == ["backfill"]
        assert history(client, thread)["interrupt"] is None
        assert Turn(client, thread, "GMV", "u3").run["status"] == "succeeded"
        assert len(history(client, thread)["contentBlocks"]) == 10


def test_lost_interrupt_does_not_leak(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    with app(db_url, FakeChatModel([clarify(), q(), clarify()])) as client:
        with monkeypatch.context() as patch:
            fail_commit(patch)
            assert send(client, ask(thread, "看看情况"))[-1]["type"] == "RUN_ERROR"
        assert checkpoints(db_url, thread) > 0
        turn = Turn(client, thread, "GMV", "u2")
        assert "outcome" not in turn.events[-1] and "conclusion" in turn.blocks

        iid = interrupt_id_of(send(client, ask(thread, "看看情况", "u3")))
        sql(db_url, "DELETE FROM checkpoint.checkpoints WHERE thread_id = %s", f"ask/{thread}")
        assert status(client, choose(thread, iid)) == 409
        stored = history(client, thread)
        assert stored["interrupt"] is None
        assert stored["contentBlocks"][-1]["extra"]["code"] == "expired"


def test_unstarted_resume_keeps_interrupt(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    with app(db_url, FakeChatModel([clarify()])) as client:
        iid = pause(client, thread)
        with monkeypatch.context() as patch:
            patch.setattr(runlog, "WRITE_TIMEOUT", 0)
            assert status(client, choose(thread, iid)) == 503
            assert status(client, cancel(thread, iid)) == 503
        stored = history(client, thread)
        assert stored["interrupt"] is not None and len(stored["messages"]) == 1
        assert "conclusion" in blocks(send(client, choose(thread, iid)))


def test_incomplete_draft_reparses_with_choice(db_url: str) -> None:
    thread = new_thread()
    bare = {"intent": "clarify", "options": ["gmv", "aov"], "query": {"dimensions": ["channel"]}}
    model = FakeChatModel([bare, bare, q(metrics=["gmv"])])
    with app(db_url, model) as client:
        iid = pause(client, thread)
        payload = choose(thread, iid, "aov")
        send(client, payload)
        assert run_of(client, payload)["queries"][0]["querySpec"]["metrics"] == ["aov"]
    assert "(aov)" in model.calls[1][-1].content
    assert '"dimensions":["channel"]' in model.calls[1][-1].content


def test_resume_without_result_keeps_interrupt(db_url: str) -> None:
    thread = new_thread()
    model = FakeChatModel([clarify(limit=0), {"intent": "unsupported", "message": "不支持"}, q()])
    with app(db_url, model) as client:
        iid = pause(client, thread)
        events = send(client, choose(thread, iid))
        assert events[-1]["type"] == "RUN_ERROR" and events[-1]["code"] == "no_result"
        assert history(client, thread)["interrupt"] is not None
        assert "conclusion" in blocks(send(client, choose(thread, iid, "paid_orders")))


def test_reading_thread_backfills(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    with app(db_url, FakeChatModel([q()])) as client:
        with monkeypatch.context() as patch:
            fail_commit(patch)
            assert send(client, ask(thread, "GMV"))[-1]["type"] == "RUN_ERROR"
        stored = history(client, thread)
        assert not stored["running"]
        assert [b["kind"] for b in stored["contentBlocks"]] == ["table", "evidence", "conclusion"]
        assert checkpoints(db_url, thread) == 0


def test_model_picks_facts(db_url: str) -> None:
    turn, _ = one(db_url, [q(**WIDE), {"facts": ["f2"]}])
    assert turn.body("conclusion").endswith("支付订单数最高的是 华东，为 2单。")
    turn, _ = one(db_url, [q(**WIDE), {"text": "GMV 为 999 元"}])
    assert turn.run["status"] == "succeeded" and "999" not in turn.body("conclusion")
    (check,) = [e for e in turn.run["events"] if e["name"] == "check_numbers"]
    assert check["detail"]["source"] == "fallback"


class Gate(FakeChatModel):
    def __init__(self) -> None:
        super().__init__(lambda _: q())
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply:
        self.entered.set()
        await self.release.wait()
        return await super().chat(messages)


def build(url: str, model: Any) -> FastAPI:
    settings = Settings(database_url=url, checkpoint_database_url=plain(url))
    return create_application(clock=CLOCK, settings=settings, chat_model=model)


@asynccontextmanager
async def running(application: FastAPI) -> AsyncIterator[Any]:
    async with application.router.lifespan_context(application):
        yield application.state.turns


async def test_shutdown_waits_for_runs(db_url: str) -> None:
    gate, thread = Gate(), new_thread()
    async with running(build(db_url, gate)) as turns:
        await turns.start_ask(parse_run_input(ask(thread, "GMV")), HQ)
        await gate.entered.wait()
        snapshot = await turns._runtime.load_thread(thread, "hq", "all")
        assert snapshot.running and snapshot.last_run.status == "running"
        asyncio.get_running_loop().call_later(0.2, gate.release.set)
    assert sql(db_url, "SELECT status FROM app.runs WHERE thread_id = %s", thread) == [
        ("succeeded",)
    ]
    assert sql(db_url, "SELECT count(*) FROM app.content_blocks WHERE thread_id = %s", thread) == [
        (3,)
    ]


async def test_shutdown_cancels_late_runs(db_url: str) -> None:
    gate, thread = Gate(), new_thread()
    async with running(build(db_url, gate)) as turns:
        turns.grace = 0.1
        await turns.start_ask(parse_run_input(ask(thread, "GMV")), HQ)
        await gate.entered.wait()
        await turns.drain()
        with pytest.raises(TurnError) as info:
            await turns.start_ask(parse_run_input(ask(new_thread(), "GMV")), HQ)
        assert info.value.status == 503
        snapshot = await turns._runtime.load_thread(thread, "hq", "all")
        assert not snapshot.running and snapshot.last_run.status == "failed"


async def test_stale_run_is_not_running(db_url: str) -> None:
    thread = new_thread()
    async with running(build(db_url, FakeChatModel())) as turns:
        runtime = turns._runtime
        await runtime.ensure_thread(thread, "hq", "all", CLOCK.now())
        await runtime.add_user_message(thread, "u1", "GMV", CLOCK.now())
        await turns._run_log.start(thread, "u1", "hq", "all")
        snapshot = await runtime.load_thread(thread, "hq", "all")
        assert not snapshot.running and snapshot.last_run.status == "failed"


async def test_lock_released_before_terminal_event(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = new_thread()
    order: list[str] = []
    finish = RunRecorder.finish

    async def slow_finish(self: RunRecorder, final: Any) -> None:
        await asyncio.sleep(0.05)
        await finish(self, final)
        order.append("finish")

    monkeypatch.setattr(RunRecorder, "finish", slow_finish)
    lock = RuntimeService.run_lock

    @asynccontextmanager
    async def slow_lock(self: RuntimeService, key: str) -> AsyncIterator[None]:
        async with lock(self, key):
            yield
            await asyncio.sleep(0.05)
        order.append("unlock")

    monkeypatch.setattr(RuntimeService, "run_lock", slow_lock)
    model = FakeChatModel([q(), RuntimeError("意外")])
    async with running(build(db_url, model)) as turns:
        for mid, kind in (("u1", RunFinishedEvent), ("u2", RunErrorEvent)):
            order.clear()
            events = await turns.start_ask(parse_run_input(ask(thread, "GMV", mid)), HQ)
            async for event in events:
                if isinstance(event, RunFinishedEvent | RunErrorEvent):
                    assert isinstance(event, kind)
                    order.append("terminal")
                    # 收到结束事件时锁已释放，日志也已写完。
                    async with lock(turns._runtime, thread):
                        pass
                    assert (
                        sql(
                            db_url,
                            "SELECT status FROM app.runs WHERE thread_id = %s AND turn_id = %s",
                            thread,
                            mid,
                        )[0][0]
                        != "running"
                    )
            assert order == ["finish", "unlock", "terminal"]


async def test_client_disconnect_keeps_run(db_url: str) -> None:
    gate, thread = Gate(), new_thread()
    application = build(db_url, gate)

    async def call(path: str, body: dict[str, Any], cookie: str = "", drop: bool = False):
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        inbox.put_nowait({"type": "http.request", "body": json.dumps(body).encode()})
        sent: list[dict[str, Any]] = []

        async def emit(message: Any) -> None:
            sent.append(message)
            if drop and message["type"] == "http.response.body" and message.get("body"):
                inbox.put_nowait({"type": "http.disconnect"})

        headers = [(b"content-type", b"application/json"), (b"cookie", cookie.encode())]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": headers,
            "scheme": "http",
            "server": ("test", 80),
            "client": ("test", 1),
        }
        await asyncio.wait_for(application(scope, inbox.get, emit), 10)
        return sent

    async with running(application) as turns:
        sent = await call("/api/auth/demo", {"identity_id": "hq"})
        cookie = dict(sent[0]["headers"])[b"set-cookie"].decode().split(";")[0]
        assert cookie.startswith(SESSION_COOKIE)
        sent = await call("/api/ask", ask(thread, "GMV"), cookie, drop=True)
        assert sent[0]["status"] == 200
        assert b"RUN_FINISHED" not in b"".join(m.get("body", b"") for m in sent)
        await gate.entered.wait()
        assert (await turns._runtime.load_thread(thread, "hq", "all")).running
        gate.release.set()
        await turns.drain()
        snapshot = await turns._runtime.load_thread(thread, "hq", "all")
        assert not snapshot.running and snapshot.last_run.status == "succeeded"
        assert [b.kind for b in snapshot.content_blocks] == ["table", "evidence", "conclusion"]


def test_tie_beyond_limit(db_url: str) -> None:
    turn, _ = one(db_url, [q(metrics=["paid_orders"], dimensions=["product"], limit=1)])
    assert turn.blocks["table"]["extra"]["truncated"]
    assert "最高" not in turn.body("conclusion") and "2单" in turn.body("conclusion")
