"""AG-UI 验证：中断恢复、身份隔离和 RAW 事件。"""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import login

pytestmark = pytest.mark.integration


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


def test_interrupt_resume_and_persisted_blocks(client: TestClient) -> None:
    login(client, "hq")
    thread_id = f"thread-{uuid4()}"
    first = post_agui(
        client,
        {
            "threadId": thread_id,
            "runId": f"run-{uuid4()}",
            "state": {"identity": "east", "ownerId": "east"},
            "messages": [{"id": "u1", "role": "user", "content": "验证骨架"}],
            "tools": [{"name": "steal"}],
            "context": [{"description": "identity", "value": "east"}],
            "forwardedProps": {"userId": "east", "identity": "east"},
        },
    )
    types = [item.get("type") for item in first]
    assert "RAW" not in types
    assert all("rawEvent" not in item for item in first)
    finished = next(item for item in first if item.get("type") == "RUN_FINISHED")
    assert finished["outcome"]["type"] == "interrupt"
    interrupt_id = finished["outcome"]["interrupts"][0]["id"]
    custom = [item for item in first if item.get("type") == "CUSTOM"]
    assert any(item.get("name") == "content_block" for item in custom)

    stored = client.get(f"/api/threads/{thread_id}")
    assert stored.status_code == 200
    kinds = {item["kind"] for item in stored.json()["contentBlocks"]}
    assert "evidence" in kinds
    assert stored.json()["interrupt"] is not None

    second = post_agui(
        client,
        {
            "threadId": thread_id,
            "runId": f"run-{uuid4()}",
            "messages": [],
            "state": {"metric": "伪造指标"},
            "resume": [
                {
                    "interruptId": interrupt_id,
                    "status": "resolved",
                    "payload": {"metric": "GMV"},
                }
            ],
        },
    )
    assert "RAW" not in [item.get("type") for item in second]
    finished_again = next(item for item in second if item.get("type") == "RUN_FINISHED")
    assert (
        finished_again.get("outcome") in (None, {"type": "success"})
        or (finished_again.get("outcome") or {}).get("type") != "interrupt"
    )

    stored_after = client.get(f"/api/threads/{thread_id}")
    assert stored_after.status_code == 200
    kinds_after = {item["kind"] for item in stored_after.json()["contentBlocks"]}
    assert "evidence" in kinds_after
    assert "conclusion" in kinds_after
    conclusion = next(
        item for item in stored_after.json()["contentBlocks"] if item["kind"] == "conclusion"
    )
    assert "GMV" in conclusion["body"]
    assert "伪造指标" not in conclusion["body"]


def test_forged_identity_does_not_switch_owner(client: TestClient) -> None:
    login(client, "hq")
    thread_id = f"thread-{uuid4()}"
    post_agui(
        client,
        {
            "threadId": thread_id,
            "runId": f"run-{uuid4()}",
            "messages": [{"id": "u1", "role": "user", "content": "总部会话"}],
            "state": {"identity": "east"},
            "forwardedProps": {"identity_id": "east"},
        },
    )
    me = client.get("/api/me")
    assert me.json()["id"] == "hq"

    login(client, "east")
    denied = client.get(f"/api/threads/{thread_id}")
    assert denied.status_code == 403

    denied_run = client.post(
        "/api/agui",
        json={
            "threadId": thread_id,
            "runId": f"run-{uuid4()}",
            "messages": [{"id": "u2", "role": "user", "content": "越权"}],
        },
    )
    assert denied_run.status_code == 403


def test_missing_identity_is_rejected(client: TestClient) -> None:
    response = client.get("/api/me")
    assert response.status_code == 401
