"""问答入口：用假模型和手算数据走完整流程。数据见 test_semantic_query。"""

import asyncio
import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.agent.prompts import PROMPT_VERSION
from app.core.model import ChatMessage, ModelError, ModelReply
from app.infra.model import FakeChatModel
from app.infra.settings import Settings
from app.main import create_application
from app.modules.runtime import runlog
from tests.db_support import plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_agui import ask, history, new_thread, parse_sse, post_agui, resume
from tests.integration.test_semantic_query import CLOCK, FIXTURE, PERIOD

pytestmark = pytest.mark.integration

GOOD = {"text": "{{period}}{{filters}}的 GMV 为 {{0.gmv}}。"}
# 要点多于默认条数，需要模型挑选。
WIDE = {"metrics": ["gmv", "paid_orders", "units_sold"], "dimensions": ["region"]}


def q(**kw: Any) -> dict[str, Any]:
    return {"intent": "query", "query": {"metrics": ["gmv"], "time_range": PERIOD, **kw}}


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(FIXTURE.encode())
        yield url


@contextmanager
def app(url: str, model: Any, **kw: Any) -> Iterator[TestClient]:
    settings = Settings(database_url=url, checkpoint_database_url=plain(url), **kw)
    with TestClient(create_application(clock=CLOCK, settings=settings, chat_model=model)) as c:
        login(c, "hq")
        yield c


class Turn:
    def __init__(self, client: TestClient, thread: str, question: str, mid: str) -> None:
        payload = ask(thread, question, mid, state={"identity": "hq"}, context=[])
        response = client.post("/api/ask", json=payload)
        assert response.status_code == 200, response.text
        self.raw = response.text
        self.events = parse_sse(response.text)
        assert self.events[-1]["type"] == "RUN_FINISHED", self.events
        self.blocks = {e["value"]["kind"]: e["value"] for e in self.events if e["type"] == "CUSTOM"}
        (item,) = client.get("/api/runs", params={"client_run_id": payload["runId"]}).json()[
            "items"
        ]
        self.run = client.get(f"/api/runs/{item['runId']}").json()

    @property
    def spec(self) -> dict[str, Any]:
        return self.run["queries"][0]["querySpec"]

    def body(self, kind: str) -> str:
        return self.blocks[kind]["body"]


def one(url: str, replies: list[Any], question: str = "GMV 多少", user: str = "hq", **kw: Any):
    model = FakeChatModel(replies, cost=Decimal("0.01"))
    with app(url, model, **kw) as client:
        login(client, user)
        return Turn(client, new_thread(), question, "u1"), model


def test_answer_persisted_and_logged(db_url: str) -> None:
    model = FakeChatModel([q(**WIDE), {"facts": ["f1"]}], cost=Decimal("0.01"))
    with app(db_url, model) as client:
        thread = new_thread()
        turn = Turn(client, thread, "这两天 GMV 多少", "u1")
        assert turn.body("conclusion") == (
            "2026-12-28 至 2026-12-29，全部区域：GMV最高的是 华东，为 450.00元。"
        )
        assert list(turn.blocks) == ["table", "evidence", "conclusion"]
        query_id = turn.run["queries"][0]["queryId"]
        assert all(b["extra"]["queryId"] == query_id for b in turn.blocks.values())
        assert history(client, thread)["contentBlocks"] == list(turn.blocks.values())
        assert "全部区域" in turn.body("evidence")
        assert "你是电商" not in turn.raw

        run = turn.run
        assert (run["status"], run["intent"], run["tokens"]) == ("succeeded", "query", 30)
        assert Decimal(run["cost"]) == Decimal("0.02")
        assert (run["model"], run["promptVersion"]) == ("fake", PROMPT_VERSION)
        names = [e["name"] for e in run["events"]]
        assert names.count("recall") == 1
        assert {"parse_intent", "query", "pick_facts", "check_numbers"} <= set(names)
        steps = [e["stepName"] for e in turn.events if e["type"] == "STEP_STARTED"]
        assert steps == ["recall", "parse", "execute", "conclude"]


def test_access_control(db_url: str) -> None:
    model = FakeChatModel([q(), GOOD])
    with app(db_url, model) as client:
        thread = new_thread()
        Turn(client, thread, "GMV", "u1")
        assert client.post("/api/ask", json=ask(thread, "GMV", "u1")).status_code == 409
        assert client.post("/api/ask", json=resume(thread, "i1")).status_code == 409
        login(client, "east")
        assert client.post("/api/ask", json=ask(thread, "GMV", "u2")).status_code == 403
        other = new_thread()
        post_agui(client, ask(other))
        assert client.post("/api/ask", json=ask(other, "GMV", "u2")).status_code == 409
        client.post("/api/auth/logout")
        assert client.post("/api/ask", json=ask(new_thread(), "GMV")).status_code == 401
    assert len(model.calls) == 1


def test_requires_run_record(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeChatModel([q(), GOOD])
    with app(db_url, model) as client:
        thread = new_thread()
        with monkeypatch.context() as patch:
            patch.setattr(runlog, "WRITE_TIMEOUT", 0)
            assert client.post("/api/ask", json=ask(thread, "GMV")).status_code == 503
        assert model.calls == []
        assert Turn(client, thread, "GMV", "u1").run["status"] == "succeeded"


def test_follow_up(db_url: str) -> None:
    east = {"dimension": "region", "op": "eq", "value": "华东"}
    model = FakeChatModel(
        [
            q(filters=[east]),
            {"intent": "unsupported", "message": "不支持"},
            {
                "intent": "query",
                "follow_up": True,
                "query": {"filters": [{**east, "value": "华南"}]},
            },
            GOOD,
        ]
    )
    with app(db_url, model) as client:
        thread = new_thread()
        assert "450.00元" in Turn(client, thread, "华东 GMV", "u1").body("conclusion")
        Turn(client, thread, "毛利呢", "u2")
        turn = Turn(client, thread, "那华南呢", "u3")
        assert "华南：GMV为 250.00元" in turn.body("conclusion")
        assert turn.spec["time_range"] == PERIOD
    assert "上一轮查询：" not in model.calls[0][0].content
    assert "上一轮查询：" in model.calls[2][0].content


def test_templates(db_url: str) -> None:
    turn, model = one(db_url, [GOOD], "昨天经营情况怎么样")
    assert turn.run["intent"] == "template" and len(model.calls) == 0
    assert turn.spec["time_range"] == {"start": "2026-12-29", "end": "2026-12-29"}

    call = {"intent": "template", "template": {"key": "top_products", "args": {"metric": "aov"}}}
    turn, _ = one(db_url, [call, {"text": "{{0.product}} {{0.aov}}"}])
    assert turn.spec["metrics"] == ["aov"] and turn.spec["limit"] == 10


def test_repair(db_url: str) -> None:
    turn, model = one(db_url, ["不是 JSON", q(metrics=["sales"]), q(), GOOD])
    assert turn.run["status"] == "succeeded"
    assert "没有指标 sales" in model.calls[2][-1].content

    bad = q(metrics=["conversion_rate"], dimensions=["product"])
    turn, model = one(db_url, [bad, bad, bad, q(), GOOD])
    assert len(model.calls) == 3
    assert turn.run["status"] == "rejected" and "转化率" in turn.run["rejectReason"]
    assert list(turn.blocks) == ["rejection"]


@pytest.mark.parametrize(
    "reply",
    [
        q(dimensions=["region"]),
        q(filters=[{"dimension": "region", "value": "华南"}]),
        q(filters=[{"dimension": "region", "value": "华南"}], limit=0),
        {"intent": "nope", "query": {"dimensions": ["region"]}},
        {"intent": "template", "template": {"key": "region_compare"}},
        {**q(), "coverage": "headquarters"},
        {**q(), "coverage": "headquarters", "reason": "多余字段"},
        {"intent": "forbidden", "message": "长" * 600},
    ],
)
def test_out_of_scope_not_repaired(db_url: str, reply: dict[str, Any]) -> None:
    turn, model = one(db_url, [reply, q(), GOOD], user="east")
    assert len(model.calls) == 1
    assert turn.run["status"] == "forbidden" and turn.run["queries"] == []
    assert turn.blocks["rejection"]["extra"]["status"] == "forbidden"


def test_region_scope(db_url: str) -> None:
    turn, model = one(db_url, [q(), GOOD], "我们占全国的比例", user="east")
    assert turn.run["status"] == "forbidden" and model.calls == []
    turn, _ = one(db_url, [q(), GOOD], user="east")
    assert "华东：GMV为 450.00元" in turn.body("conclusion")
    assert turn.run["scope"] == "east"


def test_reject_and_clarify_without_numbers(db_url: str) -> None:
    turn, _ = one(db_url, [{"intent": "unsupported", "message": "毛利率是 30%"}])
    assert turn.run["status"] == "rejected"
    assert "30" not in turn.body("rejection") and "30" not in turn.run["rejectReason"]

    reply = {"intent": "clarify", "message": "要看哪个指标？", "options": ["gmv", "bogus"]}
    turn, _ = one(db_url, [reply], "看看情况")
    assert turn.body("clarification") == "要看哪个指标？"
    options = turn.blocks["clarification"]["extra"]["options"]
    assert options[0] == {"key": "gmv", "name": "GMV"} and len(options) > 1
    assert "bogus" not in [o["key"] for o in options]
    assert turn.run["intent"] == "clarify"


def test_check_failure_keeps_result(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    from app.agent import ask as flow

    build = flow.build_facts

    def tampered(*args: Any) -> list[Any]:
        return [replace(f, text=f.text.replace("700.00", "999.00")) for f in build(*args)]

    monkeypatch.setattr(flow, "build_facts", tampered)
    turn, _ = one(db_url, [q()])
    assert turn.run["status"] == "invalid"
    assert "conclusion" not in turn.blocks and "999" not in turn.body("error")
    assert turn.blocks["error"]["extra"]["code"] == "check_failed"
    assert Decimal(turn.blocks["table"]["extra"]["rows"][0]["gmv"]) == 700


def test_coverage_notice(db_url: str) -> None:
    early = {"start": "2026-12-21", "end": "2026-12-24"}
    turn, _ = one(db_url, [q(time_range=early, compare="previous_period"), GOOD])
    assert turn.body("notice").startswith("对比期")
    assert turn.blocks["notice"]["extra"]["dataStart"] == "2026-12-20"
    # 华南的数据从 12-29 开始。
    turn, _ = one(db_url, [q(), GOOD], user="south")
    assert turn.body("notice").startswith("本期")


def test_empty_result(db_url: str) -> None:
    day = {"start": "2026-12-22", "end": "2026-12-22"}
    turn, model = one(db_url, [q(dimensions=["channel"], time_range=day)])
    assert "没有数据" in turn.body("conclusion") and len(model.calls) == 1


class SlowModel(FakeChatModel):
    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply:
        await asyncio.sleep(10)
        return await super().chat(messages)


def test_limits_and_model_errors(db_url: str) -> None:
    turn, model = one(db_url, [q(), GOOD], ask_max_steps=2)
    assert turn.blocks["error"]["extra"]["code"] == "max_steps" and len(model.calls) == 1
    assert turn.run["status"] == "failed"

    turn, model = one(db_url, [q(**WIDE), GOOD], ask_max_cost=Decimal("0.01"))
    assert turn.blocks["error"]["extra"]["code"] == "max_cost" and len(model.calls) == 1
    assert "table" in turn.blocks and "conclusion" not in turn.blocks

    turn, _ = one(db_url, [ModelError("HTTP 500")])
    assert turn.blocks["error"]["extra"]["code"] == "model_error"
    assert turn.run["status"] == "failed" and "500" not in turn.body("error")

    with app(db_url, SlowModel(), ask_timeout_seconds=0.5) as client:
        turn = Turn(client, new_thread(), "GMV", "u1")
        assert turn.blocks["error"]["extra"]["code"] == "timeout"
        assert turn.run["status"] == "failed"


def test_malformed_follow_up(db_url: str) -> None:
    def follow(**kw: Any) -> dict[str, Any]:
        return {"intent": "query", "follow_up": True, "query": kw}

    model = FakeChatModel(
        [
            q(),
            follow(filters=[{"dimension": "channel", "op": "in", "values": ["web"]}]),
            {"intent": "unsupported", "message": "无法处理"},
            follow(filters=[{"dimension": "region", "value": None, "values": ["华南"]}]),
        ]
    )
    with app(db_url, model) as client:
        login(client, "east")
        thread = new_thread()
        Turn(client, thread, "GMV", "u1")
        turn = Turn(client, thread, "只看网页呢", "u2")
        assert turn.run["status"] == "rejected" and turn.run["queries"] == []
        turn = Turn(client, thread, "那隔壁呢", "u3")
        assert turn.run["status"] == "forbidden"


def test_hostile_model_output(db_url: str) -> None:
    surrogate = json.dumps(q(metrics=["\ud800"]))
    nested = '{"intent":"query","query":{"metrics":' + "[" * 1500 + "]" * 1500 + "}}"
    turn, model = one(db_url, [surrogate, nested, q(), GOOD])
    assert turn.run["status"] == "succeeded"
    model.calls[1][-1].content.encode("utf-8")
