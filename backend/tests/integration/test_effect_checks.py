"""推进时钟后自动验证，以及无效任务的重新分析。"""

from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.model import ModelError
from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_read_engines, create_session_factory
from app.infra.settings import Settings
from app.infra.simulation import SimulatedData
from app.modules.actions.checker import Checker
from app.modules.actions.service import (
    CreateBody,
    TaskConflictError,
    TaskForbiddenError,
    TaskService,
    TaskUnavailableError,
)
from app.modules.analysis.attribution import AttrRequest
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.runtime.advance import ClockService
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from tests.db_support import plain, temp_database
from tests.detection_support import target_of
from tests.evidence_support import Scripted
from tests.integration.conftest import login
from tests.integration.test_ask import app
from tests.integration.test_auth import PASSWORD
from tests.integration.test_clarify import sql
from tests.integration.test_clock_advance import no_patrol
from tests.integration.test_interventions import advance, force
from tests.integration.test_jobs import admin, client_for
from tests.simulator_support import gen, loader
from tests.task_support import (
    act,
    attribution,
    create,
    event_for,
    other_region,
    post,
    seed_event,
)

pytestmark = pytest.mark.integration

TODAY = gen.DEFAULT_TODAY
DATA = gen.generate(days=56, scale=1.0)
STOCK, CUT, QUALITY, _ = DATA.anomalies
HQ = Identity("hq", "总部", "headquarters")
ADMIN = Identity("admin", "管理员", "admin")


@pytest.fixture(scope="module")
def shared_url() -> Iterator[str]:
    with temp_database() as url:
        yield url


@pytest.fixture()
def db_url(shared_url: str) -> str:
    with psycopg.connect(plain(shared_url)) as conn:
        loader.load(conn, DATA)
        conn.execute("TRUNCATE app.jobs CASCADE")
    return shared_url


def get(client: TestClient, task: dict[str, Any]) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task['id']}").json()


def test_advance_verifies_due_tasks(db_url: str) -> None:
    force(
        db_url,
        {
            "stockout": {"outcome": "effective"},
            "ad_cut": {"outcome": "ineffective"},
            "quality_issue": {"outcome": "effective"},
        },
    )
    with client_for(db_url, False) as client:
        login(client, "hq")
        stock, cut, quality = (create(client, event_for(db_url, a)) for a in (STOCK, CUT, QUALITY))
        path = f"/api/tasks/{stock['id']}/trend"
        assert client.get(path).status_code == 409
        for t in (stock, cut, quality):
            assert act(client, t, "confirm").status_code == 200
        assert len(client.get(path).json()["points"]) == 7

        advance(client, 6)
        assert get(client, stock)["status"] == "checking"
        assert get(client, stock)["effect"] is None
        seen = client.get(path).json()
        assert len(seen["points"]) == 13 and seen["controls"]
        login(client, other_region(STOCK.region))
        assert client.get(path).status_code == 403

        advance(client, 1)
        done, failed = get(client, stock), get(client, cut)
        assert (done["status"], done["version"]) == ("done", 4)
        assert done["history"][-1]["day"] == done["due"]
        assert done["history"][-1]["note"].startswith("有效")
        e = done["effect"]
        assert e["verdict"] == "effective" and e["net"] >= 0.3
        assert e["treated"]["normal"] == pytest.approx(stock["params"]["normal"], abs=0.01)
        category = gen.CATALOG[int(STOCK.object_id) - 1][1]
        peers = {n for n, c, _ in gen.CATALOG if c == category} - {stock["target"]}
        assert {c["name"] for c in e["controls"]} <= peers and e["controls"]
        assert client.get(path).json() == e["trend"]
        assert failed["effect"]["verdict"] == "ineffective"
        assert get(client, quality)["status"] == "checking"
        assert act(client, done, "reanalyze").status_code == 409

        advance(client, 9)
        late = get(client, quality)
        assert late["effect"]["verdict"] == "effective" and late["effect"]["net"] <= -0.1
        assert late["history"][-1]["day"] == late["due"]
        assert get(client, stock) == done

        admin(client)
        kept = act(client, done, "archive", note="同意").json()
        assert kept["status"] == "archived" and kept["effect"] == e
    assert sql(
        db_url,
        "SELECT verdict, window_days, reviewed_by, review_note FROM app.effect_checks"
        " WHERE task_id = %s",
        stock["id"],
    ) == [("effective", 7, "admin", "同意")]
    with psycopg.connect(plain(db_url)) as conn:
        loader.load(conn, DATA)
    assert sql(db_url, "SELECT count(*) FROM app.effect_checks") == [(0,)]


def test_reanalyze_excludes_original_cause(db_url: str) -> None:
    force(db_url, {"ad_cut": {"outcome": "ineffective"}})
    model = Scripted()
    with app(db_url, model, admin_password=SecretStr(PASSWORD), patrol_on_startup=False) as c:
        task = create(c, event_for(db_url, CUT))
        assert act(c, task, "reanalyze").status_code == 409
        act(c, task, "confirm")
        advance(c, 7)
        done = get(c, task)
        assert done["effect"]["verdict"] == "ineffective"
        # 把后窗口挪到最初下跌的一周，确保会进入取证。
        sql(db_url, "UPDATE app.tasks SET confirmed_on = %s", TODAY - timedelta(days=7))
        done = get(c, task)
        model.calls.clear()
        model.script["hypothesize"] = [ModelError("x")]

        login(c, other_region(CUT.region))
        assert act(c, done, "reanalyze").status_code == 403
        login(c, CUT.region)
        assert act(c, {**done, "version": 1}, "reanalyze").status_code == 409
        assert act(c, done, "reanalyze", "r1").status_code == 503
        assert get(c, done) == done

        again = act(c, done, "reanalyze", "r1")
        assert again.status_code == 200, again.text
        after = again.json()
        assert act(c, done, "reanalyze", "r1").json() == after
        assert after["version"] == done["version"] + 1
        assert after["reanalysis"]["cause"] != "ad_cut"
        assert "2026-11-25" in after["reanalysis"]["basis"]
        offered = model.seen("hypothesize")[-1]
        assert '"budget"' not in offered and '"inventory"' in offered
        assert act(c, after, "reanalyze").status_code == 409


class Fake:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.calls: list[tuple[AttrRequest, str]] = []

    async def __call__(self, _: Identity, request: AttrRequest, exclude: str) -> dict[str, Any]:
        self.calls.append((request, exclude))
        return self.result


@pytest.fixture()
async def env(db_url: str) -> AsyncIterator[tuple[TaskService, ClockService, Fake]]:
    settings = Settings(database_url=db_url)
    engine = create_engine(settings)
    readers = create_session_factory(engine)
    runtime = RuntimeService(readers, readers)
    pool = create_read_engines(settings)
    fake = Fake({})
    service = TaskService(
        readers, ScopedQueries(pool, runtime.business_date, SystemClock()), SystemClock(), fake
    )
    clock = ClockService(
        readers, SystemClock(), SimulatedData(settings), no_patrol, service.on_advance
    )
    try:
        yield service, clock, fake
    finally:
        for e in (engine, *pool.values()):
            await e.dispose()


async def test_follow_up_task(db_url: str, env: tuple[TaskService, ClockService, Fake]) -> None:
    service, clock, fake = env
    # 同类商品同步回升，净变化很小。
    force(db_url, {"stockout": {"outcome": "rebound", "shared": True}})
    task = await service.create(HQ, CreateBody(event_id=event_for(db_url, STOCK)), "c")
    await service.decide(HQ, task.id, "confirm", 1, None, "k")
    await clock.advance("admin", 7, "a")
    assert await service.verify_due() == 1
    assert await service.verify_due() == 0
    done = await service.get(HQ, task.id)
    assert done.effect and done.effect.verdict == "ineffective"
    child_body = CreateBody(parent_id=task.id)
    with pytest.raises(TaskConflictError):
        await service.create(HQ, child_body, "n0")

    window = {"start": TODAY, "end": TODAY + timedelta(days=6)}
    for bad in (
        {"status": "invalid"},
        attribution("stockout", STOCK.region, target_of(STOCK), **window),
    ):
        fake.result = bad
        with pytest.raises(TaskUnavailableError):
            await service.reanalyze(HQ, task.id, done.version, "r")

    fake.result = {
        **attribution("quality_issue", STOCK.region, target_of(STOCK), **window),
        "text": "新的结论",
    }
    fake.calls.clear()
    after = await service.reanalyze(HQ, task.id, done.version, "r")
    ((request, excluded),) = fake.calls
    assert excluded == "stockout" and request.metric == "gmv"
    assert request.filters == {"region": REGIONS[STOCK.region], "product": task.target}
    assert (request.period.start, request.period.end) == (window["start"], window["end"])
    assert after.reanalysis and after.reanalysis.actionable

    outsider = Identity("x", "x", "region", other_region(STOCK.region))
    with pytest.raises(TaskForbiddenError):
        await service.preview(outsider, None, None, task.id)
    # 其他来源仍被来源任务挡住。
    event = event_for(db_url, STOCK, **window)
    assert (await service.preview(HQ, event, None)).items[0].existing_task_id == task.id

    archived = await service.decide(ADMIN, task.id, "archive", after.version, "同意", "z")
    assert archived.reanalysis == after.reanalysis
    (option,) = (await service.preview(HQ, None, None, task.id)).items
    assert option.action == "investigate_quality" and option.existing_task_id is None
    child = await service.create(HQ, child_body, "n1")
    assert (child.attempt, child.parent_id, child.action) == (1, task.id, "investigate_quality")
    assert (await service.get(HQ, task.id)).child_id == child.id
    with pytest.raises(TaskConflictError) as dup:
        await service.create(HQ, child_body, "n2")
    assert dup.value.task_id == child.id

    await service.decide(HQ, child.id, "confirm", 1, None, "k2")
    await clock.advance("admin", 14, "b")
    assert await service.verify_due() == 1
    sql(
        db_url,
        "UPDATE app.effect_checks SET verdict = 'ineffective', reason = NULL, diff_in_diff = 0"
        " WHERE task_id = %s",
        child.id,
    )
    with pytest.raises(TaskConflictError, match="后续任务"):
        await service.reanalyze(HQ, child.id, 4, "r2")


def test_failed_check_is_retried(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_: Any) -> None:
        raise RuntimeError("查询失败")

    with client_for(db_url, False) as client:
        login(client, "hq")
        task = create(client, event_for(db_url, CUT))
        act(client, task, "confirm")
        admin(client)
        with monkeypatch.context() as m:
            m.setattr(Checker, "check", broken)
            moved = post(client, "/api/clock/advance", {"days": 7})
            assert moved.status_code == 200
        assert get(client, task)["status"] == "checking"
    assert sql(db_url, "SELECT count(*) FROM app.jobs") == [(1,)]
    with client_for(db_url, False) as client:
        login(client, "hq")
        assert get(client, task)["status"] == "done"


def test_intervened_peer_is_not_control(db_url: str) -> None:
    with client_for(db_url, False) as client:
        login(client, "hq")
        task = create(client, event_for(db_url, STOCK))
        act(client, task, "confirm")
        path = f"/api/tasks/{task['id']}/trend"
        peer = client.get(path).json()["controls"][0]
        detail = attribution("quality_issue", STOCK.region, ("product", peer))
        act(client, create(client, seed_event(db_url, STOCK.region, detail)), "confirm")
        assert peer not in client.get(path).json()["controls"]
        # 早于基期的干预不影响。
        sql(
            db_url,
            "UPDATE app.intervention_events SET effective_date = %s WHERE object_id = %s",
            STOCK.start - timedelta(days=29),
            peer,
        )
        assert peer in client.get(path).json()["controls"]
