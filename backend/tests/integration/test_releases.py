"""回归发布、重试、转人工、回滚、恢复和生效。"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.infra.demo_model import DemoChatModel
from app.infra.release_gate import seed_files
from app.infra.release_git import LocalGitChannel
from app.infra.settings import Settings
from app.main import create_application
from app.modules.feedback.gate import (
    FIXED_FILE,
    CaseOutcome,
    GateError,
    GateJob,
    SuiteRun,
    load_fixed,
)
from app.modules.feedback.releases import ChannelError, Snapshot
from app.modules.semantic.additions import (
    ADDITIONS_FILE,
    Addition,
    Synonym,
    dump_additions,
)
from tests.db_support import plain, temp_database
from tests.draft_support import drafted, drafts
from tests.improve_support import API, say
from tests.integration.conftest import login
from tests.integration.test_auth import PASSWORD
from tests.integration.test_clarify import sql
from tests.integration.test_jobs import admin
from tests.integration.test_semantic_query import CLOCK, FIXTURE

pytestmark = pytest.mark.integration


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


class ScriptedGate:
    """按脚本决定回归结果：ok、fail、error。"""

    def __init__(self, *plan: str) -> None:
        self.plan = list(plan)
        self.jobs: list[GateJob] = []

    @staticmethod
    def _run(files: Any, ok: bool = True) -> SuiteRun:
        ids = ["a", "b", "c", *(c.id for c in load_fixed(files[FIXED_FILE]))]
        return SuiteRun(
            planned=len(ids),
            results=[
                CaseOutcome(
                    id=i, question=i, passed=ok, failure=None if ok else "status", label="不对"
                )
                for i in ids
            ],
        )

    async def __call__(self, job: GateJob) -> tuple[SuiteRun, SuiteRun]:
        self.jobs.append(job)
        step = self.plan.pop(0) if self.plan else "ok"
        if step == "error":
            raise GateError("回归环境出错")
        return job.baseline or self._run(job.base), self._run(job.candidate, step == "ok")


class Env:
    def __init__(self, client: TestClient, app: Any) -> None:
        self.c = client
        self.service = app.state.releases

    def settle(self) -> None:
        assert self.c.portal is not None
        self.c.portal.call(self.service.wait)

    def approve(self, d: dict[str, Any]) -> dict[str, Any]:
        done = self.c.post(f"{API}/drafts/{d['draftId']}/approve")
        assert done.status_code == 200, done.text
        self.settle()
        return self.releases()["items"][0]

    def releases(self) -> dict[str, Any]:
        return self.c.get(f"{API}/releases").json()

    def case(self, d: dict[str, Any]) -> dict[str, Any]:
        return self.c.get(f"{API}/cases/{d['caseId']}").json()


@contextmanager
def env(url: str, tmp: Path, gate: Any = None, channel: Any = None) -> Iterator[Env]:
    settings = Settings(
        database_url=url,
        checkpoint_database_url=plain(url),
        admin_password=SecretStr(PASSWORD),
        release_channel="local",
        release_dir=str(tmp / "repo"),
    )
    app = create_application(
        clock=CLOCK, settings=settings, chat_model=DemoChatModel(), channel=channel, gate=gate
    )
    with TestClient(app) as client:
        admin(client)
        yield Env(client, app)


def test_release_restart_and_revert(db_url: str, tmp_path: Path) -> None:
    gate = ScriptedGate()
    with env(db_url, tmp_path, gate) as e:
        assert not e.releases()["released"]
        first = drafted(e.c, "昨天的流水", user="east")
        second = drafted(e.c, "昨天的出货量")
        r1 = e.approve(first)
        assert r1["status"] == "merged" and r1["number"] == 1 and r1["canRevert"]
        assert len(r1["files"]) == 2 and r1["report"]["passed"]
        assert e.case(first)["status"] == "fixed"
        (fixed,) = load_fixed(gate.jobs[0].candidate[FIXED_FILE])
        assert (fixed.user, fixed.question) == ("east", "昨天的流水")
        assert gate.jobs[0].baseline is None

        assert e.c.post(f"{API}/drafts/{second['draftId']}/approve").status_code == 409
        e.c.post(f"{API}/drafts/{second['draftId']}/retrial")
        r2 = e.approve(second)
        # 沿用上次发布时的回归结果。
        assert gate.jobs[1].baseline is not None
        assert e.releases()["version"] == r2["commit"]

        turn = say(e.c, "昨天的流水", "east")
        assert turn.run["status"] == "succeeded"
        assert turn.run["configVersion"] == r2["commit"]
        assert turn.run["queries"][0]["semanticVersion"] == r2["commit"]

    with env(db_url, tmp_path, gate) as e:
        assert e.releases()["version"] == r2["commit"]
        assert say(e.c, "昨天的流水").run["status"] == "succeeded"
        admin(e.c)
        back = e.c.post(f"{API}/releases/{r1['releaseId']}/revert").json()
        assert back["kind"] == "revert"
        e.settle()
        done = e.c.get(f"{API}/releases/{back['releaseId']}").json()
        assert done["status"] == "merged" and done["report"]["newCase"] is None
        assert gate.jobs[2].baseline is not None
        left = e.releases()
        assert [a["change"]["alias"] for a in left["additions"]] == ["出货量"]
        assert [c.question for c in load_fixed(gate.jobs[2].candidate[FIXED_FILE])] == [
            "昨天的出货量"
        ]
        assert e.c.get(f"{API}/releases/{r1['releaseId']}").json()["status"] == "reverted"
        assert e.case(first)["status"] == "manual"
        for r in (r1, back):
            assert e.c.post(f"{API}/releases/{r['releaseId']}/revert").status_code == 409
        assert say(e.c, "昨天的流水").run["status"] == "rejected"
        assert say(e.c, "昨天的出货量").run["configVersion"] == done["commit"]
        assert e.c.get(f"{API}/releases").status_code == 403


def test_failures_redraft_then_manual(db_url: str, tmp_path: Path) -> None:
    gate = ScriptedGate("fail", "fail")
    with env(db_url, tmp_path, gate) as e:
        d = drafted(e.c, "昨天的流水和营收")
        r = e.approve(d)
        assert r["status"] == "failed" and not r["report"]["passed"]
        assert e.case(d)["failCount"] == 1 and e.case(d)["status"] == "drafting"
        again, old = drafts(e.c, d["caseId"])
        assert old["status"] == "failed" and "新题通过" in old["failure"]
        assert again["status"] == "pending" and again["change"]["alias"] == "营收"
        assert not e.releases()["released"]

        e.approve(again)
        assert gate.jobs[1].baseline is not None
        case = e.case(d)
        assert (case["status"], case["failCount"]) == ("manual", 2)
        assert len(drafts(e.c, d["caseId"])) == 2


def test_errors_do_not_count(db_url: str, tmp_path: Path) -> None:
    gate = ScriptedGate("error", "ok", "fail")
    with env(db_url, tmp_path, gate) as e:
        d = drafted(e.c, "昨天的流水")
        r = e.approve(d)
        assert (r["status"], r["error"]) == ("error", "回归环境出错")
        assert drafts(e.c, d["caseId"])[0]["status"] == "pending"
        assert e.case(d)["failCount"] == 0

        r = e.approve(d)
        assert r["status"] == "merged"
        back = e.c.post(f"{API}/releases/{r['releaseId']}/revert").json()
        e.settle()
        assert e.c.get(f"{API}/releases/{back['releaseId']}").json()["status"] == "failed"
        assert e.releases()["version"] == r["commit"] and e.case(d)["status"] == "fixed"


def test_one_at_a_time_and_recovery(db_url: str, tmp_path: Path) -> None:
    class Hanging(ScriptedGate):
        async def __call__(self, job: GateJob) -> tuple[SuiteRun, SuiteRun]:
            await asyncio.Event().wait()
            raise AssertionError

    with env(db_url, tmp_path, Hanging()) as e:
        one = drafted(e.c, "昨天的流水")
        two = drafted(e.c, "昨天的出货量")
        assert e.c.post(f"{API}/drafts/{one['draftId']}/approve").status_code == 200
        assert e.c.post(f"{API}/drafts/{two['draftId']}/approve").status_code == 409
        assert drafts(e.c, two["caseId"])[0]["status"] == "pending"

    with env(db_url, tmp_path, ScriptedGate()) as e:
        (r,) = e.releases()["items"]
        assert r["status"] == "error" and "中断" in r["error"]
        assert drafts(e.c, one["caseId"])[0]["status"] == "pending"
        assert e.approve(two)["status"] == "merged"


def test_outside_change_is_synced(db_url: str, tmp_path: Path) -> None:
    channel = LocalGitChannel(tmp_path / "repo", seed_files())
    with env(db_url, tmp_path, ScriptedGate(), channel) as e:
        d = drafted(e.c, "昨天的流水")
        other = Addition(id="x", change=Synonym(kind="synonym", target="aov", alias="单均"))

        async def outside() -> str:
            files = {**seed_files(), ADDITIONS_FILE: dump_additions([other])}
            return await channel.merge(await channel.open("x", "", files, "x", ""), "x")

        assert e.c.portal is not None
        sha = e.c.portal.call(outside)
        assert e.approve(d)["status"] == "error"
        assert e.releases()["version"] == sha
        assert drafts(e.c, d["caseId"])[0]["stale"]


def test_restart_without_channel(db_url: str, tmp_path: Path) -> None:
    class Down(LocalGitChannel):
        async def head(self) -> Snapshot:
            raise ChannelError("连不上")

    with env(db_url, tmp_path, ScriptedGate()) as e:
        r = e.approve(drafted(e.c, "昨天的流水"))
    with env(db_url, tmp_path, ScriptedGate(), Down(tmp_path / "repo", seed_files())) as e:
        assert e.releases()["version"] == r["commit"]
        assert say(e.c, "昨天的流水").run["status"] == "succeeded"


def test_real_gate_on_separate_database(db_url: str, tmp_path: Path) -> None:
    with env(db_url, tmp_path) as e:
        d = drafted(e.c, "昨天的流水")
        before = sql(
            db_url, "SELECT (SELECT count(*) FROM app.runs), (SELECT count(*) FROM biz.orders)"
        )
        r = e.approve(d)
        assert r["status"] == "merged", r
        report = r["report"]
        assert report["newCase"]["passed"] and report["total"] > 90
        assert report["ok"] == report["baseOk"] + 1
        after = sql(
            db_url, "SELECT (SELECT count(*) FROM app.runs), (SELECT count(*) FROM biz.orders)"
        )
        assert before == after
        assert sql(
            db_url, "SELECT count(*) FROM pg_database WHERE starts_with(datname, 'gate_')"
        ) == [(0,)]
        login(e.c, "hq")
        assert e.c.post(f"{API}/releases/{r['releaseId']}/revert").status_code == 403
