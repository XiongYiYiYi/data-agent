"""执行记录页用到的列表筛选、分页和读取权限。"""

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.prompts import PROMPT_VERSION
from app.infra.model import FakeChatModel
from app.modules.semantic.catalog import semantic_version
from tests.db_support import plain, temp_database
from tests.integration.conftest import login
from tests.integration.test_agui import ask, new_thread, post_agui
from tests.integration.test_ask import Turn, app, q
from tests.integration.test_auth import PASSWORD
from tests.integration.test_semantic_query import FIXTURE

pytestmark = pytest.mark.integration


@pytest.fixture()
def db_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(FIXTURE.encode())
        yield url


def runs(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/api/runs", params={"flow": "ask", **params})
    assert response.status_code == 200, response.text
    return response.json()


def ids(page: dict[str, Any]) -> list[str]:
    return [r["runId"] for r in page["items"]]


def test_lists_only_ask_runs_with_paging(db_url: str) -> None:
    with app(db_url, FakeChatModel(lambda _: q(), cost=Decimal("0.0042"))) as client:
        made = [Turn(client, new_thread(), f"问题{i}", "u1").run["runId"] for i in range(3)]
        post_agui(client, ask(new_thread()))
        # 不带筛选时保持原有行为。
        assert client.get("/api/runs").json()["total"] == 4

        first, second = runs(client, page_size=2), runs(client, page_size=2, page=2)
        assert (first["total"], first["page"], first["pageSize"]) == (3, 1, 2)
        assert ids(first) + ids(second) == made[::-1]
        assert runs(client, page=9)["items"] == []
        assert runs(client, status="succeeded")["total"] == 3
        assert runs(client, status="failed")["total"] == 0
        assert client.get("/api/runs", params={"flow": "verify"}).status_code == 422

        item = first["items"][0]
        assert item["question"] == "问题2" and item["durationMs"] is not None
        assert Decimal(item["cost"]) == Decimal("0.0042") and item["tokens"] == 15
        assert item["codeVersion"] and item["promptVersion"] == PROMPT_VERSION
        detail = client.get(f"/api/runs/{item['runId']}").json()
        assert {"recall", "parse_intent", "query", "check_numbers"} <= {
            e["name"] for e in detail["events"]
        }
        (query,) = detail["queries"]
        assert query["semanticVersion"] == semantic_version() and "SELECT" in query["sqlText"]
        assert query["result"]["columns"] == ["gmv"]


def test_permissions_unchanged(db_url: str) -> None:
    model = FakeChatModel(lambda _: q())
    with app(db_url, model, admin_password=SecretStr(PASSWORD)) as client:
        thread = new_thread()
        hq = Turn(client, thread, "总部的问题", "u1").run["runId"]
        login(client, "east")
        east = Turn(client, new_thread(), "全国 GMV", "u1").run["runId"]
        assert ids(runs(client)) == [east]
        assert runs(client, thread_id=thread)["total"] == 0
        assert runs(client, status="succeeded")["total"] == 0
        assert client.get(f"/api/runs/{hq}").status_code == 403
        assert runs(client)["items"][0]["rejectReason"]

        login(client, "hq")
        assert ids(runs(client)) == [hq]
        assert client.get(f"/api/runs/{east}").status_code == 403

        assert client.post("/api/auth/admin", json={"password": PASSWORD}).status_code == 200
        page = runs(client)
        assert ids(page) == [east, hq]
        assert [r["userId"] for r in page["items"]] == ["east", "hq"]
        assert client.get(f"/api/runs/{east}").status_code == 200

        client.post("/api/auth/logout")
        assert client.get("/api/runs", params={"flow": "ask"}).status_code == 401


def test_dictionary_has_static_value_labels(client: TestClient) -> None:
    login(client, "east")
    dims = {d["key"]: d["values"] for d in client.get("/api/metrics").json()["dimensions"]}
    assert dims["channel"]["mini_program"] == "小程序"
    assert dims["product"] == {}
