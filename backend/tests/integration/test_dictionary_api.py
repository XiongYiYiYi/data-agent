"""指标字典接口。"""

import pytest
from fastapi.testclient import TestClient

from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import semantic_version
from tests.integration.conftest import login

pytestmark = pytest.mark.integration


def test_requires_login(client: TestClient) -> None:
    assert client.get("/api/metrics").status_code == 401


def test_same_for_all_accounts(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kw: object) -> None:
        raise AssertionError("指标字典不应查询业务数据")

    monkeypatch.setattr(ScopedQueries, "_bind", forbidden)

    login(client, "hq")
    full = client.get("/api/metrics").json()
    assert full["version"] == semantic_version()
    assert len(full["metrics"]) == 10
    roi = next(m for m in full["metrics"] if m["key"] == "ad_roi")
    assert roi["name"] == "广告投产比" and roi["unitLabel"] == "倍" and "ROI" in roi["aliases"]
    assert set(roi) == {
        "key",
        "name",
        "description",
        "unit",
        "unitLabel",
        "formula",
        "aliases",
        "dimensions",
    }

    login(client, "east")
    assert client.get("/api/metrics").json() == full
    client.post("/api/auth/logout")
    assert client.get("/api/metrics").status_code == 401
