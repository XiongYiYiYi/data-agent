"""质量闭环测试共用的请求。"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.integration.conftest import login
from tests.integration.test_agui import new_thread
from tests.integration.test_ask import Turn, app
from tests.integration.test_auth import PASSWORD
from tests.integration.test_jobs import admin

API = "/api/improve"


@contextmanager
def improve_app(url: str, model: Any, **kw: Any) -> Iterator[TestClient]:
    with app(url, model, admin_password=SecretStr(PASSWORD), **kw) as client:
        yield client


def say(client: TestClient, question: str, user: str = "hq") -> Turn:
    login(client, user)
    return Turn(client, new_thread(), question, "u1")


def cases(client: TestClient, **params: str) -> list[dict[str, Any]]:
    admin(client)
    response = client.get(f"{API}/cases", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def label(client: TestClient, case_id: str, cause: str, note: str | None = None) -> Any:
    return client.post(f"{API}/cases/{case_id}/label", json={"cause": cause, "note": note})
