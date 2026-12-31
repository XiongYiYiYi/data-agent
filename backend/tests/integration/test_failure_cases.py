"""失败案例的收集、合并、标注和权限。"""

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import psycopg
import pytest

from app.agent import ask as flow
from app.core.model import ModelError
from app.infra.model import FakeChatModel
from app.modules.feedback.cases import CaseService, fingerprint
from tests.db_support import plain, temp_database
from tests.improve_support import API, cases, improve_app, label, say
from tests.integration.conftest import login
from tests.integration.test_agui import ask, new_thread, post_agui
from tests.integration.test_ask import Turn, q
from tests.integration.test_clarify import cancel, clarify, pause, send, sql
from tests.integration.test_semantic_query import FIXTURE

pytestmark = pytest.mark.integration
NO = {"intent": "unsupported", "message": "不支持"}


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


def test_collects_four_sources(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeChatModel([NO, ModelError("坏了"), q(), q()])
    with improve_app(db_url, model) as c:
        rejected = say(c, "毛利多少")
        say(c, "出错的问题")
        liked = say(c, "GMV 多少").run["runId"]
        assert c.put(f"/api/runs/{liked}/feedback", json={"rating": "up"}).status_code == 200
        assert sql(db_url, "SELECT count(*) FROM app.failure_cases") == [(2,)]
        for _ in range(2):
            c.put(f"/api/runs/{liked}/feedback", json={"rating": "down", "comment": "不准"})

        build = flow.build_facts

        def tampered(*args: Any) -> list[Any]:
            return [replace(f, text=f.text.replace("700.00", "999.00")) for f in build(*args)]

        monkeypatch.setattr(flow, "build_facts", tampered)
        say(c, "校验失败的问题")

        found = {x["source"]: x for x in cases(c)}
        assert set(found) == {"rejected", "failed", "down", "invalid"}
        r = found["rejected"]
        assert (r["runId"], r["userId"], r["answer"], r["status"]) == (
            rejected.run["runId"],
            "hq",
            "不支持",
            "pending",
        )
        assert found["failed"]["reason"] == "model_error"
        assert found["down"]["feedback"] == "不准" and found["down"]["occurrences"] == 1
        assert found["down"]["query"]["metrics"] == ["gmv"]
        assert [x["source"] for x in cases(c, source="down")] == ["down"]
        assert c.get(f"{API}/cases").json()["counts"]["pending"] == 4


def test_skips_forbidden_cancelled_and_verify(db_url: str) -> None:
    with improve_app(db_url, FakeChatModel([q(), clarify()])) as c:
        assert say(c, "华南的 GMV", "east").run["status"] == "forbidden"
        say(c, "GMV")
        thread = new_thread()
        send(c, cancel(thread, pause(c, thread)))
        post_agui(c, ask(new_thread()))
        assert sql(db_url, "SELECT count(*) FROM app.runs WHERE status = 'cancelled'") == [(1,)]
        assert cases(c) == []


def test_merges_same_question(db_url: str) -> None:
    assert fingerprint(" 毛利 多少？") == fingerprint("毛利多少")
    with improve_app(db_url, FakeChatModel()) as c:
        first = say(c, "毛利多少")
        say(c, " 毛利 多少？")
        say(c, "毛利多少", "east")
        found = {x["scope"]: x for x in cases(c)}
        assert found["all"]["occurrences"] == 2 and found["east"]["occurrences"] == 1
        assert found["all"]["runId"] == first.run["runId"]

        case_id = found["all"]["caseId"]
        assert label(c, case_id, "out_of_scope").json()["status"] == "closed"
        say(c, "毛利多少")
        (closed,) = cases(c, status="closed")
        assert closed["occurrences"] == 3

        sql(db_url, "UPDATE app.failure_cases SET status = 'fixed' WHERE case_id = %s", case_id)
        say(c, "毛利多少")
        assert len(cases(c)) == 3


def test_collection_failure_is_harmless(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*args: Any) -> None:
        raise RuntimeError("收集失败")

    monkeypatch.setattr(CaseService, "_collect", broken)
    with improve_app(db_url, FakeChatModel([NO, q()])) as c:
        assert say(c, "毛利").run["status"] == "rejected"
        run_id = say(c, "GMV").run["runId"]
        assert c.put(f"/api/runs/{run_id}/feedback", json={"rating": "down"}).status_code == 200


def test_label_rules(db_url: str) -> None:
    with improve_app(db_url, FakeChatModel()) as c:
        for text in ("问题一", "问题二", "问题三"):
            say(c, text)
        one, two, three = (x["caseId"] for x in cases(c))

        assert label(c, one, "needs_code", "  ").status_code == 422
        assert label(c, one, "whatever").status_code == 422
        done = label(c, one, "needs_code", "新增毛利指标").json()
        assert (done["status"], done["cause"], done["note"]) == (
            "backlog",
            "needs_code",
            "新增毛利指标",
        )
        assert len(done["history"]) == 2
        assert label(c, one, "not_issue").status_code == 409
        assert c.post(f"{API}/cases/{one}/unlabel").status_code == 409
        assert label(c, two, "not_issue").json()["status"] == "closed"

        sql(
            db_url,
            "UPDATE app.failure_cases SET status = 'manual', fail_count = 2 WHERE case_id = %s",
            three,
        )
        again = label(c, three, "missing_synonym").json()
        assert (again["status"], again["failCount"]) == ("drafting", 0)
        back = c.post(f"{API}/cases/{three}/unlabel").json()
        assert (back["status"], back["cause"]) == ("pending", None)
        assert c.get(f"{API}/cases/missing").status_code == 404


def test_admin_only(db_url: str) -> None:
    with improve_app(db_url, FakeChatModel()) as c:
        Turn(c, new_thread(), "毛利", "u1")
        (case,) = cases(c)
        url = f"{API}/cases/{case['caseId']}"
        for user in ("hq", "east"):
            login(c, user)
            assert c.get(f"{API}/cases").status_code == 403
            assert c.get(url).status_code == 403
            assert label(c, case["caseId"], "not_issue").status_code == 403
            assert c.post(f"{url}/unlabel").status_code == 403
        c.post("/api/auth/logout")
        assert c.get(f"{API}/cases").status_code == 401
