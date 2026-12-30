"""登录会话、管理员登录和会话范围。"""

import hashlib
import os
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.infra.settings import Settings
from app.main import create_application
from app.modules.identity.catalog import SESSION_COOKIE
from app.modules.identity.service import MAX_FAILURES
from tests.db_support import plain
from tests.integration.test_agui import ask, interrupt_id_of, new_thread, post_agui, resume

pytestmark = pytest.mark.integration
PASSWORD = "integration-test-password"


def app_client(password: str | None) -> TestClient:
    secret = SecretStr(password) if password else None
    return TestClient(create_application(settings=Settings(admin_password=secret)))


@pytest.fixture()
def admin_client() -> Iterator[TestClient]:
    with app_client(PASSWORD) as client:
        yield client


def sql(query: str, *args: Any) -> list[tuple[Any, ...]]:
    with psycopg.connect(plain(os.environ["DATABASE_URL"])) as conn:
        cursor = conn.execute(query.encode(), args)
        return cursor.fetchall() if cursor.description else []


def demo(client: TestClient, user: str) -> Any:
    return client.post("/api/auth/demo", json={"identity_id": user})


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def test_demo_accounts_exclude_admin(admin_client: TestClient) -> None:
    items = admin_client.get("/api/identities").json()["items"]
    assert [i["id"] for i in items] == ["hq", "east", "south", "north", "southwest"]
    assert items[0]["scope"] == "all" and items[2]["scopeLabel"] == "仅华南"
    assert demo(admin_client, "admin").status_code == 400
    assert demo(admin_client, "nobody").status_code == 400


def test_session_lifecycle(client: TestClient) -> None:
    response = demo(client, "east")
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    first = client.cookies[SESSION_COOKIE]
    assert sql("SELECT user_id FROM app.auth_sessions WHERE token_hash = %s", digest(first)) == [
        ("east",)
    ]
    assert client.get("/api/me").json()["scope"] == "east"

    demo(client, "hq")
    second = client.cookies[SESSION_COOKIE]
    assert client.post("/api/auth/logout").status_code == 204
    for token in (first, second, "hq"):
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, token)
        client.cookies.set("data_agent_test_identity", "hq")
        assert client.get("/api/me").status_code == 401


def test_expired_session_is_rejected(client: TestClient) -> None:
    demo(client, "hq")
    sql(
        "UPDATE app.auth_sessions SET expires_at = now() - interval '1 second'"
        " WHERE token_hash = %s",
        digest(client.cookies[SESSION_COOKIE]),
    )
    assert client.get("/api/me").status_code == 401


def test_admin_can_read_but_not_write_others(admin_client: TestClient) -> None:
    demo(admin_client, "east")
    thread = new_thread()
    pending = interrupt_id_of(post_agui(admin_client, ask(thread)))
    assert sql("SELECT scope FROM app.threads WHERE id = %s", thread) == [("east",)]

    assert admin_client.post("/api/auth/admin", json={"password": "wrong"}).status_code == 401
    assert admin_client.get("/api/me").json()["id"] == "east"
    ok = admin_client.post("/api/auth/admin", json={"password": PASSWORD})
    assert ok.json()["role"] == "admin" and ok.json()["scope"] == "all"

    assert admin_client.get(f"/api/threads/{thread}").json()["messages"]
    assert admin_client.post("/api/agui", json=resume(thread, pending)).status_code == 403
    assert admin_client.post("/api/agui", json=ask(thread, message_id="u2")).status_code == 403


def test_admin_disabled_or_rotated() -> None:
    with app_client(PASSWORD) as client:
        client.post("/api/auth/admin", json={"password": PASSWORD})
        token = client.cookies[SESSION_COOKIE]
    with app_client(None) as client:
        assert client.post("/api/auth/admin", json={"password": PASSWORD}).status_code == 401
    with app_client(PASSWORD + "-new") as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/api/me").status_code == 401
        assert client.post("/api/auth/admin", json={"password": PASSWORD}).status_code == 401


def test_admin_attempts_are_limited(admin_client: TestClient) -> None:
    for _ in range(MAX_FAILURES):
        assert admin_client.post("/api/auth/admin", json={"password": "x"}).status_code == 401
    assert admin_client.post("/api/auth/admin", json={"password": PASSWORD}).status_code == 429


def test_history_beyond_current_scope_is_denied(client: TestClient) -> None:
    demo(client, "east")
    thread = new_thread()
    pending = interrupt_id_of(post_agui(client, ask(thread)))
    sql("UPDATE app.threads SET scope = 'all' WHERE id = %s", thread)
    assert client.get(f"/api/threads/{thread}").status_code == 403
    assert client.post("/api/agui", json=resume(thread, pending)).status_code == 403
    assert client.post("/api/agui", json=ask(thread, message_id="u2")).status_code == 403
