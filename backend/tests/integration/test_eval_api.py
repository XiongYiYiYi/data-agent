"""评测报告接口的权限。"""

from collections.abc import Iterator

import pytest
from pydantic import SecretStr

from tests.db_support import temp_database
from tests.integration.conftest import login
from tests.integration.test_ask import app
from tests.integration.test_auth import PASSWORD
from tests.integration.test_jobs import admin

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def url() -> Iterator[str]:
    with temp_database() as u:
        yield u


def test_eval_access(url: str) -> None:
    with app(url, None, admin_password=SecretStr(PASSWORD)) as client:
        for user in ("hq", "east"):
            login(client, user)
            body = client.get("/api/evaluations").json()
            assert body["runs"] and not body["canViewCases"]
            run = body["runs"][0]["id"]
            assert client.get(f"/api/evaluations/{run}/cases").status_code == 403
            assert client.get("/api/evaluations/missing/cases").status_code == 403
        admin(client)
        assert client.get("/api/evaluations").json()["canViewCases"]
        cases = client.get(f"/api/evaluations/{run}/cases").json()["cases"]
        assert cases and cases[0]["question"]
        assert client.get("/api/evaluations/missing/cases").status_code == 404
        client.cookies.clear()
        assert client.get("/api/evaluations").status_code == 401
        assert client.get(f"/api/evaluations/{run}/cases").status_code == 401
