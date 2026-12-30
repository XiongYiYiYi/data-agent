"""工作台接口：会话列表、执行概况、停止、反馈，以及演示模型。"""

import asyncio
from collections.abc import Iterator, Sequence
from typing import Any

import psycopg
import pytest
from ag_ui.core import CustomEvent, RunFinishedCancelledOutcome, RunFinishedEvent

from app.agent import ask as flow
from app.agent.ask import TurnError
from app.api.sanitize import parse_run_input
from app.core.model import ChatMessage, ModelReply
from app.infra.demo_model import ERROR_WORD, SLOW_WORD, DemoChatModel
from app.infra.model import FakeChatModel
from app.modules.identity.catalog import Identity
from app.modules.runtime.service import ThreadAccessError
from tests.db_support import plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_agui import ask, history, new_thread, post_agui
from tests.integration.test_ask import WIDE, Turn, app, one, q
from tests.integration.test_clarify import (
    HQ,
    Gate,
    build,
    checkpoints,
    choose,
    clarify,
    pause,
    run_of,
    running,
    send,
    sql,
)
from tests.integration.test_semantic_query import CLOCK, FIXTURE

pytestmark = pytest.mark.integration

EAST = Identity("east", "华东", "region", "east")
ADMIN = Identity("admin", "管理员", "admin")


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(FIXTURE.encode())
        yield url


async def collect(events: Any) -> list[Any]:
    async with asyncio.timeout(10):
        return [e async for e in events]


def test_thread_list_paginates_own_threads(db_url: str) -> None:
    with app(db_url, FakeChatModel(lambda _: q())) as client:
        login(client, "east")
        threads = [new_thread() for _ in range(3)]
        for i, thread in enumerate(threads):
            Turn(client, thread, f"问题{i}", "u1")
        Turn(client, threads[0], "追问", "u2")
        post_agui(client, ask(new_thread()))

        first = client.get("/api/threads", params={"page_size": 2}).json()
        second = client.get("/api/threads", params={"page_size": 2, "page": 2}).json()
        assert (first["total"], first["page"], first["pageSize"]) == (3, 1, 2)
        assert [t["threadId"] for t in first["items"] + second["items"]] == [
            threads[0],
            threads[2],
            threads[1],
        ]
        assert first["items"][0]["title"] == "问题0"
        assert client.get("/api/threads", params={"page": 0}).status_code == 422

        login(client, "hq")
        listed = client.get("/api/threads", params={"page_size": 100}).json()["items"]
        assert not {t["threadId"] for t in listed} & set(threads)
        client.post("/api/auth/logout")
        assert client.get("/api/threads").status_code == 401


def test_activity_and_feedback(db_url: str) -> None:
    with app(db_url, FakeChatModel([q(), {"intent": "unsupported", "message": "不支持"}])) as c:
        thread = new_thread()
        run_id = Turn(c, thread, "GMV", "u1").run["runId"]
        rejected = Turn(c, thread, "毛利", "u2").run["runId"]
        (item, other) = c.get(f"/api/threads/{thread}/turns").json()["items"]
        assert (item["runId"], item["turnId"], item["status"]) == (run_id, "u1", "succeeded")
        assert [s["name"] for s in item["steps"]] == ["recall", "parse", "execute", "conclude"]
        assert item["rating"] is None and other["status"] == "rejected"

        url = f"/api/runs/{run_id}/feedback"
        assert c.put(url, json={"rating": "up"}).json()["rating"] == "up"
        saved = c.put(url, json={"rating": "down", "comment": " 不准 "}).json()
        assert saved == {"runId": run_id, "rating": "down", "comment": "不准"}
        assert c.get(f"/api/threads/{thread}/turns").json()["items"][0]["rating"] == "down"
        assert sql(db_url, "SELECT user_id, scope FROM app.feedback WHERE run_id=%s", run_id) == [
            ("hq", "all")
        ]
        assert c.put(url, json={"rating": "meh"}).status_code == 422
        assert c.put(f"/api/runs/{rejected}/feedback", json={"rating": "up"}).status_code == 409
        assert c.put("/api/runs/missing/feedback", json={"rating": "up"}).status_code == 403

        login(c, "east")
        assert c.put(url, json={"rating": "up"}).status_code == 403
        assert c.get(f"/api/threads/{thread}/turns").status_code == 403
        assert c.post(f"/api/threads/{thread}/stop").status_code == 403

        login(c, "hq")
        assert c.post(f"/api/threads/{thread}/stop").json() == {"stopped": False}
        assert c.put(url, json={"rating": None}).json()["rating"] is None
        assert sql(db_url, "SELECT 1 FROM app.feedback WHERE run_id=%s", run_id) == []


async def test_scope_and_admin_limits(db_url: str) -> None:
    thread = new_thread()
    async with running(build(db_url, FakeChatModel([q()]))) as turns:
        await collect(await turns.start_ask(parse_run_input(ask(thread, "GMV")), HQ))
        # 同一账号权限收窄后，看不到原先全量范围下的会话。
        narrowed = Identity("hq", "总部", "region", "east")
        assert (await turns.list_threads(narrowed, 1, 20)).total == 0
        with pytest.raises(ThreadAccessError):
            await turns.activity(narrowed, thread)
        with pytest.raises(TurnError):
            await turns.stop(thread, narrowed)
        # 管理员可以查看，不能代为停止。
        assert len((await turns.activity(ADMIN, thread)).items) == 1
        with pytest.raises(TurnError):
            await turns.stop(thread, ADMIN)


async def test_stale_activity(db_url: str) -> None:
    thread = new_thread()
    async with running(build(db_url, FakeChatModel())) as turns:
        await turns._runtime.ensure_thread(thread, "hq", "all", CLOCK.now())
        await turns._runtime.add_user_message(thread, "u1", "GMV", CLOCK.now())
        await turns._run_log.start(thread, "u1", "hq", "all")
        (run,) = (await turns.activity(HQ, thread)).items
        assert run.status == "failed"


class Watched(Gate):
    cancelled = False

    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply:
        try:
            return await super().chat(messages)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


async def test_stop_terminates_execution(db_url: str) -> None:
    gate, thread = Watched(), new_thread()
    async with running(build(db_url, gate)) as turns:
        events = await turns.start_ask(parse_run_input(ask(thread, "GMV")), HQ)
        await gate.entered.wait()
        with pytest.raises(TurnError) as info:
            await turns.stop(thread, EAST)
        assert info.value.status == 403 and not gate.cancelled

        assert await turns.stop(thread, HQ)
        assert gate.cancelled
        seen = await collect(events)
        assert isinstance(seen[-1], RunFinishedEvent)
        assert isinstance(seen[-1].outcome, RunFinishedCancelledOutcome)
        (block,) = [e.value for e in seen if isinstance(e, CustomEvent)]
        assert (block["kind"], block["extra"]["code"]) == ("notice", "stopped")
        (run,) = (await turns.activity(HQ, thread)).items
        assert (run.status, run.reason) == ("cancelled", "stopped")
        assert checkpoints(db_url, thread) == 0
        assert not await turns.stop(thread, HQ)

        gate.release.set()
        seen = await collect(await turns.start_ask(parse_run_input(ask(thread, "GMV", "u2")), HQ))
        assert len([e for e in seen if isinstance(e, CustomEvent)]) == 3


async def test_stop_before_graph_starts(db_url: str) -> None:
    thread = new_thread()
    async with running(build(db_url, FakeChatModel([q()]))) as turns:
        events = await turns.start_ask(parse_run_input(ask(thread, "GMV")), HQ)
        assert await turns.stop(thread, HQ)
        assert isinstance((await collect(events))[-1].outcome, RunFinishedCancelledOutcome)


async def test_stop_during_resume(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    entered = asyncio.Event()

    async def hang(*args: Any) -> Any:
        entered.set()
        await asyncio.Event().wait()

    async with running(build(db_url, FakeChatModel([clarify()]))) as turns:
        seen = await collect(await turns.start_ask(parse_run_input(ask(thread, "情况")), HQ))
        iid = seen[-1].outcome.interrupts[0].id
        monkeypatch.setattr(flow, "recorded_query", hang)
        events = await turns.start_ask(parse_run_input(choose(thread, iid)), HQ)
        await entered.wait()
        assert await turns.stop(thread, HQ)
        await collect(events)
        snapshot = await turns.load_thread(thread, HQ)
        assert snapshot.interrupt is None and snapshot.last_run.status == "cancelled"
        assert checkpoints(db_url, thread) == 0


def test_chart_and_suggestions(db_url: str) -> None:
    turn, _ = one(db_url, [q(dimensions=["time"])])
    extra = turn.blocks["table"]["extra"]
    assert (extra["chart"]["type"], extra["chart"]["x"]) == ("line", "time")
    assert "按渠道拆开看" in turn.blocks["conclusion"]["extra"]["suggestions"]

    turn, _ = one(db_url, [q(dimensions=["channel"], compare="previous_period")])
    chart = turn.blocks["table"]["extra"]["chart"]
    assert (chart["type"], chart["series"], chart["compare"]) == ("bar", ["gmv"], True)

    turn, _ = one(db_url, [q()])
    assert turn.blocks["table"]["extra"]["chart"] is None
    turn, _ = one(db_url, [q(**WIDE | {"dimensions": ["region", "channel"]}), {"facts": ["f1"]}])
    assert turn.blocks["table"]["extra"]["chart"] is None


def test_demo_model_flows(db_url: str) -> None:
    with app(db_url, DemoChatModel(slow_seconds=0)) as client:
        thread = new_thread()
        turn = Turn(client, thread, "最近7天华东的GMV是多少", "u1")
        assert turn.run["status"] == "succeeded"
        assert turn.spec["filters"][0]["value"] == ["华东"]
        turn = Turn(client, thread, "那华南呢", "u2")
        assert turn.spec["filters"][0]["value"] == ["华南"] and turn.spec["metrics"] == ["gmv"]

        # 每条追问建议都能被演示模型执行。
        for start in ("昨天的GMV", "近7天各渠道订单数", "近7天访客数趋势", "近30天经营概览"):
            thread = new_thread()
            turn = Turn(client, thread, start, "s0")
            tips = turn.blocks["conclusion"]["extra"]["suggestions"]
            assert tips
            for i, tip in enumerate(tips):
                Turn(client, thread, start, f"a{i}")
                after = Turn(client, thread, tip, f"b{i}")
                assert after.run["status"] == "succeeded", (start, tip)

        thread = new_thread()
        iid = pause(client, thread)
        payload = choose(thread, iid)
        send(client, payload)
        assert run_of(client, payload)["status"] == "succeeded"

        assert Turn(client, thread, "上个月毛利多少", "r1").run["status"] == "rejected"
        assert Turn(client, thread, "你好", "r2").run["status"] == "rejected"
        assert Turn(client, thread, f"{SLOW_WORD} GMV", "r3").run["status"] == "succeeded"
        payload = ask(thread, f"{ERROR_WORD} GMV", "r4")
        send(client, payload)
        assert run_of(client, payload)["status"] == "failed"
        assert history(client, thread)["contentBlocks"][-1]["extra"]["code"] == "model_error"

        login(client, "east")
        assert Turn(client, new_thread(), "全国GMV", "f1").run["status"] == "forbidden"


async def test_stop_while_preparing(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread = new_thread()
    entered, release = asyncio.Event(), asyncio.Event()
    original = flow.AskAgent.reconcile

    async def slow(self: flow.AskAgent, *args: Any) -> Any:
        entered.set()
        await release.wait()
        return await original(self, *args)

    monkeypatch.setattr(flow.AskAgent, "reconcile", slow)
    async with running(build(db_url, FakeChatModel([q()]))) as turns:
        starting = asyncio.create_task(turns.start_ask(parse_run_input(ask(thread, "GMV")), HQ))
        await entered.wait()
        assert await turns.stop(thread, HQ)
        release.set()
        seen = await collect(await starting)
        assert isinstance(seen[-1].outcome, RunFinishedCancelledOutcome)
        assert not await turns.stop(thread, HQ)
