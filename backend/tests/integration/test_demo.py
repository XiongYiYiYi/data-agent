"""演示保护：会话隔离、预置案例、成本上限和管理员专属操作。"""

import os
from collections.abc import Iterator
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.infra.settings import Settings
from app.main import create_application
from tests.db_support import plain

pytestmark = pytest.mark.integration
PASSWORD = "integration-test-password"


@pytest.fixture()
def demo_client() -> Iterator[TestClient]:
    settings = Settings(
        demo_protect=True,
        admin_password=SecretStr(PASSWORD),
        demo_daily_cost_limit=Decimal("2"),
    )
    with TestClient(create_application(settings=settings)) as client:
        yield client


def sql(query: str, *args: object) -> None:
    with psycopg.connect(plain(os.environ["DATABASE_URL"])) as conn:
        conn.execute(query.encode(), args)
        conn.commit()


def test_preset_cases_are_public(client: TestClient) -> None:
    listing = client.get("/api/demo/cases")
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert {item["id"] for item in items} >= {"gmv-7d", "gmv-region"}
    detail = client.get("/api/demo/cases/gmv-7d")
    assert detail.status_code == 200
    assert "2,355,543.65" in detail.json()["conclusion"]
    assert client.get("/api/demo/cases/missing").status_code == 404
    status = client.get("/api/demo/status").json()
    assert status["protect"] is False and status["overBudget"] is False


def test_demo_login_isolates_sessions(demo_client: TestClient) -> None:
    first = demo_client.post("/api/auth/demo", json={"identity_id": "east"})
    assert first.status_code == 200
    one = first.json()
    assert one["id"].startswith("east.") and one["demoAccount"] == "east"
    thread = f"guest-thread-{one['id']}"
    asked = demo_client.post(
        "/api/agui",
        json={
            "threadId": thread,
            "runId": "run-1",
            "messages": [{"id": "u1", "role": "user", "content": "看一下昨天的销售额"}],
        },
    )
    assert asked.status_code == 200
    assert demo_client.get(f"/api/threads/{thread}").status_code == 200

    second = demo_client.post("/api/auth/demo", json={"identity_id": "east"})
    two = second.json()
    assert two["id"] != one["id"] and two["demoAccount"] == "east"
    assert demo_client.get(f"/api/threads/{thread}").status_code == 403


def test_guest_cannot_advance_clock_or_approve(demo_client: TestClient) -> None:
    assert demo_client.post("/api/auth/demo", json={"identity_id": "hq"}).status_code == 200
    denied = demo_client.post(
        "/api/clock/advance",
        json={"days": 1},
        headers={"Idempotency-Key": "guest-advance"},
    )
    assert denied.status_code == 403
    assert demo_client.post("/api/improve/drafts/none/approve").status_code == 403


def test_daily_budget_blocks_ask(demo_client: TestClient) -> None:
    demo_client.post("/api/auth/demo", json={"identity_id": "hq"})
    sql(
        """
        INSERT INTO app.threads (id, owner_id, created_at, scope)
        VALUES ('budget-thread', 'hq', now(), 'all')
        ON CONFLICT (id) DO NOTHING
        """
    )
    sql(
        """
        INSERT INTO app.messages (thread_id, message_id, role, content, created_at)
        VALUES ('budget-thread', 'u-budget', 'user', '预算', now())
        ON CONFLICT (thread_id, message_id) DO NOTHING
        """
    )
    sql(
        """
        INSERT INTO app.runs (
            run_id, thread_id, turn_id, user_id, scope, status,
            started_at, duration_ms, tokens, cost, code_version, prompt_version, model
        ) VALUES (
            'budget-run', 'budget-thread', 'u-budget', 'hq', 'all', 'succeeded',
            now(), 1, 1, 9, 'test', 'ask-test', 'fake'
        )
        ON CONFLICT (run_id) DO UPDATE SET cost = 9, started_at = now()
        """
    )
    try:
        blocked = demo_client.post(
            "/api/ask",
            json={
                "threadId": "budget-ask",
                "runId": "budget-ask-1",
                "messages": [{"id": "u2", "role": "user", "content": "近 7 天 GMV"}],
            },
        )
        assert blocked.status_code == 429
        assert "预置案例" in blocked.json()["detail"]
        assert demo_client.get("/api/demo/status").json()["overBudget"] is True
    finally:
        sql("DELETE FROM app.runs WHERE run_id = 'budget-run'")
        sql("DELETE FROM app.messages WHERE thread_id = 'budget-thread'")
        sql("DELETE FROM app.threads WHERE id = 'budget-thread'")
