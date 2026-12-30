"""AG-UI 验证：中断恢复、身份隔离和 RAW 事件。"""

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.infra.clock import FakeClock
from app.infra.model import FakeModelClient
from tests.integration.conftest import login

pytestmark = pytest.mark.integration

FORGED = "FORGED-VALUE"


def parse_sse(body: str) -> list[dict]:
    events: list[dict] = []
    for block in body.split("\n\n"):
        data_lines = [line[5:].strip() for line in block.splitlines() if line.startswith("data:")]
        if not data_lines:
            continue
        events.append(json.loads("\n".join(data_lines)))
    return events


def post_agui(client: TestClient, payload: dict) -> list[dict]:
    with client.stream("POST", "/api/agui", json=payload) as response:
        body = "".join(response.iter_text())
        assert response.status_code == 200, body
    return parse_sse(body)


def new_thread() -> str:
    return f"thread-{uuid4()}"


def ask(thread_id: str, content: str = "验证骨架", message_id: str = "u1", **extra: Any) -> dict:
    return {
        "threadId": thread_id,
        "runId": f"run-{uuid4()}",
        "messages": [{"id": message_id, "role": "user", "content": content}],
        **extra,
    }


def resume(thread_id: str, interrupt_id: str, payload: Any = None, **extra: Any) -> dict:
    return {
        "threadId": thread_id,
        "runId": f"run-{uuid4()}",
        "messages": [],
        "resume": [
            {
                "interruptId": interrupt_id,
                "status": "resolved",
                "payload": {"metric": "GMV"} if payload is None else payload,
            }
        ],
        **extra,
    }


def finished(events: list[dict]) -> dict:
    assert events[-1]["type"] == "RUN_FINISHED", events
    return events[-1]


def interrupt_id_of(events: list[dict]) -> str:
    outcome = finished(events)["outcome"]
    assert outcome["type"] == "interrupt"
    assert len(outcome["interrupts"]) == 1
    return outcome["interrupts"][0]["id"]


def assert_completed(events: list[dict]) -> None:
    # 适配器在正常结束时不带 outcome。
    assert "outcome" not in finished(events)


def snapshots(events: list[dict]) -> list[dict]:
    found = [item["snapshot"] for item in events if item["type"] == "STATE_SNAPSHOT"]
    assert found, "响应里应有状态快照"
    return found


def history(client: TestClient, thread_id: str) -> dict:
    response = client.get(f"/api/threads/{thread_id}")
    assert response.status_code == 200
    return response.json()


def test_interrupt_resume_and_persisted_blocks(client: TestClient) -> None:
    login(client, "hq")
    thread_id = new_thread()
    first = post_agui(
        client,
        ask(
            thread_id,
            state={"identity": "east", "ownerId": "east"},
            tools=[{"name": "steal"}],
            context=[{"description": "identity", "value": "east"}],
            forwardedProps={"userId": "east", "identity": "east"},
        ),
    )
    types = [item.get("type") for item in first]
    assert "RAW" not in types
    assert all("rawEvent" not in item for item in first)
    interrupt_id = interrupt_id_of(first)
    custom = [item for item in first if item.get("type") == "CUSTOM"]
    assert [item["name"] for item in custom] == ["content_block"]

    stored = history(client, thread_id)
    assert [item["kind"] for item in stored["contentBlocks"]] == ["evidence"]
    assert stored["interrupt"]["turnId"] == "u1"
    assert stored["interrupt"]["interrupts"][0]["id"] == interrupt_id

    second = post_agui(client, resume(thread_id, interrupt_id))
    assert "RAW" not in [item.get("type") for item in second]
    assert all("rawEvent" not in item for item in second)
    assert_completed(second)

    stored_after = history(client, thread_id)
    assert [item["kind"] for item in stored_after["contentBlocks"]] == [
        "evidence",
        "conclusion",
    ]
    assert stored_after["interrupt"] is None
    assert "GMV" in stored_after["contentBlocks"][1]["body"]


def test_forged_state_has_no_effect(client: TestClient) -> None:
    # metric 在首次运行里不会被节点覆盖，恢复时也不提供 metric。
    # 清洗一旦失效，伪造值会进入状态快照和最终结论。
    login(client, "hq")
    thread_id = new_thread()
    forged_state = {"metric": FORGED, "question": FORGED}

    first = post_agui(client, ask(thread_id, state=forged_state, forwardedProps={"metric": FORGED}))
    assert all(FORGED not in json.dumps(item) for item in snapshots(first))
    assert snapshots(first)[-1] == {"question": "验证骨架"}

    second = post_agui(client, resume(thread_id, interrupt_id_of(first), {}, state=forged_state))
    assert_completed(second)
    assert all(FORGED not in json.dumps(item) for item in snapshots(second))
    assert snapshots(second)[-1]["question"] == "验证骨架"

    stored = history(client, thread_id)
    assert FORGED not in json.dumps([first, second, stored])
    conclusion = stored["contentBlocks"][-1]
    assert conclusion["body"] == "已根据「验证骨架」完成骨架验证，确认指标为 GMV。"


def test_legacy_resume_in_forwarded_props_is_ignored(client: TestClient) -> None:
    login(client, "hq")
    thread_id = new_thread()
    legacy = {"command": {"resume": {"metric": FORGED}}}

    first = post_agui(client, ask(thread_id, forwardedProps=legacy))
    interrupt_id = interrupt_id_of(first)

    for body in (
        {"threadId": thread_id, "runId": "r2", "messages": [], "forwardedProps": legacy},
        ask(thread_id, message_id="u2", forwardedProps=legacy),
    ):
        response = client.post("/api/agui", json=body)
        assert response.status_code == 409

    stored = history(client, thread_id)
    assert stored["interrupt"]["interrupts"][0]["id"] == interrupt_id
    assert [item["kind"] for item in stored["contentBlocks"]] == ["evidence"]
    assert [item["id"] for item in stored["messages"]] == ["u1"]

    second = post_agui(client, resume(thread_id, interrupt_id, forwardedProps=legacy))
    assert_completed(second)
    assert FORGED not in json.dumps(history(client, thread_id))


def test_forged_identity_does_not_switch_owner(client: TestClient) -> None:
    login(client, "hq")
    thread_id = new_thread()
    post_agui(
        client,
        ask(
            thread_id,
            "总部会话",
            state={"identity": "east"},
            forwardedProps={"identity_id": "east"},
            identity_id="east",
            ownerId="east",
        ),
    )
    me = client.get("/api/me", headers={"X-User-Id": "east"})
    assert me.json()["id"] == "hq"
    assert history(client, thread_id)["messages"][0]["content"] == "总部会话"

    login(client, "east")
    denied = client.get(f"/api/threads/{thread_id}")
    assert denied.status_code == 403

    denied_run = client.post("/api/agui", json=ask(thread_id, "越权", "u2"))
    assert denied_run.status_code == 403


def test_other_user_cannot_resume(client: TestClient) -> None:
    login(client, "hq")
    thread_id = new_thread()
    interrupt_id = interrupt_id_of(post_agui(client, ask(thread_id)))

    login(client, "east")
    denied = client.post(
        "/api/agui",
        json=resume(thread_id, interrupt_id, ownerId="hq", state={"ownerId": "hq"}),
    )
    assert denied.status_code == 403

    login(client, "hq")
    stored = history(client, thread_id)
    assert stored["interrupt"]["interrupts"][0]["id"] == interrupt_id
    assert_completed(post_agui(client, resume(thread_id, interrupt_id)))


def test_missing_identity_is_rejected(client: TestClient) -> None:
    response = client.get("/api/me")
    assert response.status_code == 401


def test_blocks_keep_order_and_turn(client: TestClient) -> None:
    login(client, "hq")
    thread_id = new_thread()
    for turn in ("u1", "u2", "u3"):
        events = post_agui(client, ask(thread_id, f"问题{turn}", turn))
        assert_completed(post_agui(client, resume(thread_id, interrupt_id_of(events))))

    blocks = history(client, thread_id)["contentBlocks"]
    assert [(item["turnId"], item["kind"]) for item in blocks] == [
        (turn, kind) for turn in ("u1", "u2", "u3") for kind in ("evidence", "conclusion")
    ]
    seqs = [item["seq"] for item in blocks]
    assert seqs == sorted(set(seqs))
    assert "问题u3" in blocks[-1]["body"]


def test_same_block_id_in_other_thread_is_independent(client: TestClient) -> None:
    # 内容块编号由消息号派生，两个会话使用相同消息号会得到相同编号。
    login(client, "hq")
    mine = new_thread()
    post_agui(client, ask(mine, "总部的问题"))
    login(client, "east")
    theirs = new_thread()
    post_agui(client, ask(theirs, "华东的问题"))
    other = history(client, theirs)["contentBlocks"]

    login(client, "hq")
    own = history(client, mine)["contentBlocks"]
    assert own[0]["id"] == other[0]["id"]
    assert own[0]["body"] == "假模型已收到：总部的问题"
    assert other[0]["body"] == "假模型已收到：华东的问题"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"{not json", 400),
        (b"\xff\xfe\x00", 400),
        (b"[]", 422),
        (b'{"threadId": "t1"}', 422),
        (json.dumps(ask("t" * 129)).encode(), 422),
        (json.dumps(ask("bad id")).encode(), 422),
        (json.dumps(ask("t1", message_id="m" * 129)).encode(), 422),
        (json.dumps(ask("t1", "长" * 2001)).encode(), 422),
        (json.dumps(ask("t1", "   ")).encode(), 422),
        (json.dumps(ask("t1", "a\x00b")).encode(), 422),
        (json.dumps(resume("t1", "i1", "字符串")).encode(), 422),
        (json.dumps(resume("t1", "i1", {"metric": "x" * 65})).encode(), 422),
        (json.dumps(resume("t1", "i1", {"other": 1})).encode(), 422),
        (b" " * (256 * 1024 + 1), 413),
    ],
    ids=lambda value: str(value) if isinstance(value, int) else "body",
)
def test_invalid_input_is_client_error(client: TestClient, body: bytes, status: int) -> None:
    login(client, "hq")
    response = client.post("/api/agui", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == status, response.text


def test_resume_requires_matching_interrupt(client: TestClient) -> None:
    login(client, "hq")
    thread_id = new_thread()
    assert client.post("/api/agui", json=resume(thread_id, "nope")).status_code == 403

    interrupt_id = interrupt_id_of(post_agui(client, ask(thread_id)))
    assert client.post("/api/agui", json=resume(thread_id, "nope")).status_code == 409
    assert history(client, thread_id)["interrupt"]["interrupts"][0]["id"] == interrupt_id

    assert_completed(post_agui(client, resume(thread_id, interrupt_id)))
    assert client.post("/api/agui", json=resume(thread_id, interrupt_id)).status_code == 409
    # 重复使用消息号等同于编辑或重新生成。
    assert client.post("/api/agui", json=ask(thread_id, "改写")).status_code == 409


class FlakyClock(FakeClock):
    """下一次读取时失败，用来模拟恢复过程中的节点异常。"""

    def __init__(self) -> None:
        super().__init__()
        self.fail = False

    def now(self) -> datetime:
        if self.fail:
            self.fail = False
            raise RuntimeError("内部细节")
        return super().now()


def test_failed_resume_keeps_interrupt() -> None:
    from app.main import create_application

    clock = FlakyClock()
    with TestClient(create_application(clock=clock)) as client:
        login(client, "hq")
        thread_id = new_thread()
        interrupt_id = interrupt_id_of(post_agui(client, ask(thread_id)))

        clock.fail = True
        failed = post_agui(client, resume(thread_id, interrupt_id))
        assert failed[-1]["type"] == "RUN_ERROR"
        assert "内部细节" not in failed[-1]["message"]
        assert history(client, thread_id)["interrupt"]["interrupts"][0]["id"] == interrupt_id

        assert_completed(post_agui(client, resume(thread_id, interrupt_id)))
        stored = history(client, thread_id)
        assert stored["interrupt"] is None
        assert [item["kind"] for item in stored["contentBlocks"]] == ["evidence", "conclusion"]


class BlockingModel(FakeModelClient):
    """阻塞到测试放行，用来制造并发。"""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    async def complete(self, prompt: str) -> str:
        self.entered.set()
        await asyncio.to_thread(self.release.wait, 10)
        return await super().complete(prompt)


def test_concurrent_run_on_same_thread_is_rejected() -> None:
    from app.main import create_application

    model = BlockingModel()
    with TestClient(create_application(model=model)) as client:
        login(client, "hq")
        thread_id = new_thread()
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(post_agui, client, ask(thread_id))
            try:
                assert model.entered.wait(10)
                conflict = client.post("/api/agui", json=ask(thread_id, "并发", "u2"))
                assert conflict.status_code == 409
                assert "正在运行" in conflict.json()["detail"]
            finally:
                model.release.set()
            interrupt_id_of(running.result(10))


class GatedModel(FakeModelClient):
    """挂起所有运行直到放行，不占用线程。"""

    def __init__(self) -> None:
        self.entered = 0
        self.released = False

    async def complete(self, prompt: str) -> str:
        self.entered += 1
        while not self.released:
            await asyncio.sleep(0.01)
        return await super().complete(prompt)


def test_runs_over_limit_are_rejected_without_exhausting_pool() -> None:
    from app.main import create_application
    from app.modules.runtime.service import MAX_CONCURRENT_RUNS

    model = GatedModel()
    total = 40
    threads = [new_thread() for _ in range(total)]
    with TestClient(create_application(model=model)) as client:
        login(client, "hq")
        with ThreadPoolExecutor(max_workers=total) as pool:
            futures = {
                pool.submit(client.post, "/api/agui", json=ask(thread)): thread
                for thread in threads
            }
            rejected = []
            try:
                for future in as_completed(futures, timeout=15):
                    response = future.result()
                    assert response.status_code == 429, response.text
                    assert response.json()["detail"] == "当前运行的会话过多，请稍后再试"
                    rejected.append(future)
                    if len(rejected) == total - MAX_CONCURRENT_RUNS:
                        break
                assert len(rejected) == total - MAX_CONCURRENT_RUNS
                # 名额先于消息写入占用。所有被接受的运行都进入模型后，消息才都已落库。
                deadline = time.monotonic() + 15
                while model.entered < MAX_CONCURRENT_RUNS and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert model.entered == MAX_CONCURRENT_RUNS
                # 运行名额占满时，普通读写仍能拿到连接。
                accepted = [t for f, t in futures.items() if f not in rejected]
                assert len(history(client, accepted[0])["messages"]) == 1
            finally:
                model.released = True
            for future in futures:
                if future not in rejected:
                    interrupt_id_of(parse_sse(future.result(15).text))

        # 名额释放后可以再次运行。
        interrupt_id_of(post_agui(client, ask(futures[rejected[0]])))
