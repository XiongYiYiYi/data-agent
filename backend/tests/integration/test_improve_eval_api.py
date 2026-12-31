"""质量闭环评测接口的权限。"""

import pytest
from pydantic import SecretStr

from tests.db_support import temp_database
from tests.integration.conftest import login
from tests.integration.test_ask import app
from tests.integration.test_auth import PASSWORD
from tests.integration.test_jobs import admin

pytestmark = pytest.mark.integration


def test_improve_eval_access() -> None:
    with temp_database() as url, app(url, None, admin_password=SecretStr(PASSWORD)) as client:
        login(client, "east")
        body = client.get("/api/evaluations").json()
        run = body["improve"][0]["id"]
        assert "上周流水多少" not in client.get("/api/evaluations").text
        path = f"/api/evaluations/{run}/improve"
        assert client.get(path).status_code == 403
        admin(client)
        detail = client.get(path).json()
        assert detail["cases"] and detail["injections"]
        assert client.get("/api/evaluations/missing/improve").status_code == 404
        client.cookies.clear()
        assert client.get(path).status_code == 401
