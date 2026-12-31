"""效果验证评测接口的权限。"""

import pytest
from pydantic import SecretStr

from tests.db_support import temp_database
from tests.integration.conftest import login
from tests.integration.test_ask import app
from tests.integration.test_auth import PASSWORD
from tests.integration.test_jobs import admin

pytestmark = pytest.mark.integration


def test_effect_eval_access() -> None:
    with temp_database() as url, app(url, None, admin_password=SecretStr(PASSWORD)) as client:
        login(client, "east")
        run = client.get("/api/evaluations").json()["effects"][0]["id"]
        path = f"/api/evaluations/{run}/effects"
        assert client.get(path).status_code == 403
        admin(client)
        assert client.get(path).json()["cases"]
        assert client.get("/api/evaluations/missing/effects").status_code == 404
        client.cookies.clear()
        assert client.get(path).status_code == 401
