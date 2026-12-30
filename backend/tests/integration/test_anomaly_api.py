"""异常查看接口和按条件发起归因。"""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import SecretStr

from app.infra.demo_model import DemoChatModel
from app.modules.analysis.attribution import launch_text, parse_launch
from app.modules.semantic.catalog import load_catalog
from tests.db_support import temp_database
from tests.evidence_support import WINDOW, trimmed
from tests.integration.conftest import login
from tests.integration.test_agui import new_thread
from tests.integration.test_ask import Turn, app
from tests.integration.test_attribution_flow import detail
from tests.integration.test_auth import PASSWORD
from tests.integration.test_clarify import sql
from tests.integration.test_detection_patrol import reload
from tests.integration.test_jobs import admin, wait_done

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def data() -> Any:
    return trimmed()


@pytest.fixture(scope="module")
def db_url(data: Any) -> Iterator[str]:
    with temp_database() as url:
        reload(url, data)
        yield url


def launch(metric: str = "gmv", **filters: str) -> str:
    return launch_text(load_catalog(), metric, WINDOW, filters)


def test_launch_round_trip() -> None:
    catalog = load_catalog()
    parsed = parse_launch(catalog, launch(region="华南", product="空气炸锅"))
    assert parsed and parsed["metrics"] == ["gmv"]
    assert [f["value"] for f in parsed["filters"]] == ["华南", "空气炸锅"]
    for bad in ("归因分析：GMV", "归因分析：客单价｜2026-12-23 至 2026-12-29", launch() + "｜x"):
        assert parse_launch(catalog, bad) is None


def test_launch_and_card_fields(db_url: str) -> None:
    with app(db_url, DemoChatModel()) as client:
        options = client.get("/api/attribution/options").json()
        assert options["defaultStart"] == str(WINDOW.start) and options["maxDays"] == 14
        assert "空气炸锅" in options["filters"]["product"]

        thread = new_thread()
        turn = Turn(client, thread, launch(region="华南", product="空气炸锅"), "u1")
        found = detail(turn)
        assert found["cause"] == "stockout" and found["maxSteps"] == 6
        names = [s["name"] for s in found["trace"]]
        assert "理解问题" not in names and "取证：库存" in names and "复核推理" in names
        assert set(found["evidence"][0]["queryIds"]) <= set(found["queryIds"])
        assert ["本期断货", "7 天 / 7 天"] in found["evidence"][0]["details"]
        base = turn.blocks["evidence"]["extra"]["baseline"]
        assert len(base["samples"]) == 7 and base["samples"][0]["count"] == 4

        # 演示模型支持追问和写明日期的提问。
        again = detail(Turn(client, thread, "那转化率呢", "u2"))
        assert again["metric"] == "conversion_rate" and again["filters"] == {"region": "华南"}
        dated = Turn(client, new_thread(), "2026-11-26 至 2026-11-30 华南 GMV 为什么变化", "u1")
        assert detail(dated)["status"] == "insufficient"

        failed = detail(Turn(client, new_thread(), "复核失败演示 华南空气炸锅 GMV 为什么降", "u1"))
        assert failed["status"] == "invalid" and "库存" not in str(failed["trace"])
        assert any(not s["ok"] for s in failed["trace"])

        turn = Turn(client, new_thread(), launch(product="不存在"), "u1")
        assert "不存在" in turn.body("rejection")
        login(client, "east")
        assert client.get("/api/attribution/options").json()["filters"]["region"] == ["华东"]
        turn = Turn(client, new_thread(), launch(region="华南"), "u1")
        assert turn.run["status"] == "forbidden"
        turn = Turn(client, new_thread(), launch(region="south"), "u1")
        assert turn.run["status"] == "forbidden"


def test_anomalies_scoped(db_url: str, data: Any) -> None:
    with app(db_url, DemoChatModel(), admin_password=SecretStr(PASSWORD)) as client:
        empty = client.get("/api/anomalies").json()
        assert empty["items"] == [] and empty["last"] is None and not empty["canRerun"]
        assert len(empty["rules"]) == 4

        admin(client)
        assert client.post("/api/patrols").status_code == 202
        wait_done(client)
        assert client.get("/api/anomalies").json()["canRerun"]

        login(client, "hq")
        body = client.get("/api/anomalies").json()
        assert body["last"]["finishedAt"] and body["last"]["trigger"] == "manual"
        assert "initiatorId" not in body["last"] and "result" not in body["last"]
        items = {e["regionId"]: e for e in body["items"]}
        assert {r: e["cause"] for r, e in items.items()} == {
            a.region: a.kind for a in data.anomalies
        }
        impacts = [e["impact"] for e in body["items"]]
        assert impacts == sorted(impacts, reverse=True)

        south = items["south"]
        found = client.get(f"/api/anomalies/{south['id']}").json()["attribution"]
        assert found["basis"]["baseline"] and found["trace"]
        assert "runId" not in found and "queryIds" not in found

        login(client, "east")
        mine = client.get("/api/anomalies").json()
        assert [e["regionId"] for e in mine["items"]] == ["east"] and mine["last"]
        denied = client.get(f"/api/anomalies/{south['id']}")
        missing = client.get("/api/anomalies/nothing")
        assert denied.status_code == missing.status_code == 404
        assert denied.json() == missing.json()
        lead = next(s for s in mine["items"][0]["signals"] if s["lead"])
        assert "区域=" not in lead["question"]
        assert detail(Turn(client, new_thread(), lead["question"], "u1"))["status"] == "ok"

        sql(
            db_url,
            "UPDATE app.anomalies SET cause = NULL, evidence = "
            """'{"status": "failed", "error": "timeout"}' WHERE is_lead AND region_id = 'east'""",
        )
        broken = client.get(f"/api/anomalies/{items['east']['id']}").json()
        assert broken["event"]["state"] == "failed" and broken["error"] == "timeout"
        assert broken["attribution"] is None

        client.cookies.clear()
        for path in ("/api/anomalies", f"/api/anomalies/{south['id']}", "/api/attribution/options"):
            assert client.get(path).status_code == 401
