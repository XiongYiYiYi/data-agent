"""变更草稿的起草、试跑、改写和审批，以及增量配置对问答的影响。"""

from collections.abc import Iterator
from typing import Any, cast

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.model import ModelError
from app.infra.demo_model import DemoChatModel
from app.infra.model import FakeChatModel
from app.modules.semantic.additions import Addition, Config, NewTemplate, Synonym
from tests.db_support import plain, temp_database
from tests.draft_support import drafted, drafts
from tests.improve_support import API, improve_app, say
from tests.integration.conftest import login
from tests.integration.test_ask import q
from tests.integration.test_clarify import sql
from tests.integration.test_semantic_query import FIXTURE

pytestmark = pytest.mark.integration
NO = {"intent": "unsupported", "message": "不支持"}
WORD = {"kind": "synonym", "target": "gmv", "alias": "流水"}


@pytest.fixture(scope="module")
def shared_url() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(FIXTURE.encode())
        yield url


@pytest.fixture()
def db_url(shared_url: str) -> str:
    sql(shared_url, "TRUNCATE app.failure_cases CASCADE")
    return shared_url


def url(d: dict[str, Any], action: str = "") -> str:
    return f"{API}/drafts/{d['draftId']}" + (f"/{action}" if action else "")


def approve(c: TestClient, d: dict[str, Any]) -> str:
    """只做审批这一步，后续的发布流程另行测试。"""

    assert c.portal is not None
    return c.portal.call(cast(FastAPI, c.app).state.drafts.approve, d["draftId"]).status


def test_synonym_draft_trials_as_asker(db_url: str) -> None:
    with improve_app(db_url, DemoChatModel()) as c:
        d = drafted(c, "昨天的流水", user="east")
        assert d["status"] == "pending" and d["change"] == WORD
        assert d["before"]["status"] == "rejected"
        assert d["after"]["status"] == "succeeded"
        assert d["after"]["query"]["filters"] == [
            {"dimension": "region", "op": "in", "value": ["华东"]}
        ]
        assert d["after"]["rows"] and "50.00" in d["after"]["text"]
        assert d["expect"] == {"metrics": ["gmv"], "start": "2026-12-29", "end": "2026-12-29"}
        # 试跑不留执行记录。
        assert sql(db_url, "SELECT count(*) FROM app.runs WHERE thread_id = 'trial'") == [(0,)]

        case = f"{API}/cases/{d['caseId']}"
        assert c.post(f"{case}/unlabel").status_code == 409
        assert c.post(f"{case}/drafts").status_code == 409
        assert approve(c, d) == "approved"
        assert c.post(url(d, "approve")).status_code == 409
        assert c.post(url(d, "reject")).status_code == 409
        assert c.put(url(d, "question"), json={"question": "上周流水"}).status_code == 409


def test_template_draft_and_redraft(db_url: str) -> None:
    with improve_app(db_url, DemoChatModel()) as c:
        d = drafted(c, "上周售后", "missing_template")
        assert d["status"] == "pending" and d["after"]["intent"] == "template"
        assert d["expect"]["start"] == "2026-12-21" and d["expect"]["compare"]
        rejected = c.post(url(d, "reject"), json={"note": "不合适"}).json()
        assert (rejected["status"], rejected["decisionNote"]) == ("rejected", "不合适")
        again = c.post(f"{API}/cases/{d['caseId']}/drafts").json()
        assert (again["seq"], again["status"], again["change"]) == (2, "invalid", None)
        assert c.post(url(again, "approve")).status_code == 409
        assert c.get(f"{API}/cases/{d['caseId']}").json()["failCount"] == 0
        assert [x["seq"] for x in drafts(c, d["caseId"])] == [2, 1]
        assert c.post(f"{API}/cases/{d['caseId']}/unlabel").status_code == 200


def test_rewrite_removes_personal_info(db_url: str) -> None:
    with improve_app(db_url, DemoChatModel()) as c:
        d = drafted(c, "昨天的流水，联系13812345678")
        assert d["status"] == "pending" and not d["privacy"]["ok"]
        blocked = c.post(url(d, "approve"))
        assert blocked.status_code == 422 and "手机号" in blocked.json()["detail"]

        assert c.put(url(d, "question"), json={"question": " "}).status_code == 422
        broken = c.put(url(d, "question"), json={"question": "昨天的营收"}).json()
        assert broken["status"] == "invalid" and broken["after"] is None
        fixed = c.put(url(d, "question"), json={"question": "上周的流水"}).json()
        assert fixed["status"] == "pending" and fixed["privacy"]["ok"]
        assert fixed["expect"]["start"] == "2026-12-21"
        assert approve(c, d) == "approved"


def test_bad_drafts_are_invalid(db_url: str) -> None:
    replies: list[Any] = [NO, {"change": {**WORD, "sql": "DROP"}}]

    def reply(messages: Any) -> Any:
        if replies:
            return replies.pop(0)
        # 前后两次试跑并发进行，按提示词区分。
        return q(metrics=["units_sold"]) if "已确认的配置" in messages[0].content else NO

    model = FakeChatModel(reply)
    with improve_app(db_url, model) as c:
        d = drafted(c, "昨天的流水")
        assert d["status"] == "invalid" and "sql" in d["checks"][0]["note"]
        again = f"{API}/cases/{d['caseId']}/drafts"
        replies.append(ModelError("坏了"))
        assert "不可用" in c.post(again).json()["checks"][0]["note"]
        replies.append({"change": WORD})
        unused = c.post(again).json()
        assert unused["status"] == "invalid"
        assert "没有用上" in unused["checks"][-1]["note"]


def test_stale_draft_needs_retrial(db_url: str) -> None:
    with improve_app(db_url, DemoChatModel()) as c:
        d = drafted(c, "昨天的流水")
        live = cast(FastAPI, c.app).state.drafts.live
        live.current = Config.of([], "v2")
        assert c.get(url(d)).json()["stale"]
        assert c.post(url(d, "approve")).status_code == 409
        fresh = c.post(url(d, "retrial")).json()
        assert fresh["baseVersion"] == "v2" and not fresh["stale"]
        assert approve(c, d) == "approved"


def test_live_config_affects_answers(db_url: str) -> None:
    items = [
        Addition(id="a", change=Synonym.model_validate(WORD)),
        Addition(id="b", change=Synonym(kind="synonym", target="channel", alias="端口")),
        Addition(
            id="c",
            change=NewTemplate(
                kind="template",
                key="after_sales",
                name="售后情况",
                keywords=["售后"],
                metrics=["refund_amount"],
            ),
            example="售后如何",
        ),
    ]
    with improve_app(db_url, DemoChatModel()) as c:
        live = cast(FastAPI, c.app).state.drafts.live
        live.current = Config.of(items, "abc123")
        turn = say(c, "昨天各端口的流水")
        assert turn.spec["metrics"] == ["gmv"] and turn.spec["dimensions"] == ["channel"]
        assert turn.run["queries"][0]["semanticVersion"] == "abc123"
        assert say(c, "售后如何").run["intent"] == "template"
        other = say(c, "华东昨天售后")
        assert other.spec["metrics"] == ["refund_amount"] and other.spec["filters"]
        metrics = c.get("/api/metrics").json()
        assert metrics["version"] == "abc123" and "流水" in metrics["metrics"][0]["aliases"]

        live.current = Config()
        assert say(c, "昨天的流水").run["status"] == "rejected"


def test_drafts_admin_only(db_url: str) -> None:
    with improve_app(db_url, DemoChatModel()) as c:
        d = drafted(c, "昨天的流水")
        assert c.get(f"{API}/drafts/missing").status_code == 404
        login(c, "hq")
        assert c.get(f"{API}/drafts").status_code == 403
        assert c.post(url(d, "approve")).status_code == 403
        assert c.put(url(d, "question"), json={"question": "上周流水"}).status_code == 403
