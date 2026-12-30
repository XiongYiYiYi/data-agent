"""巡检经语义层取数、检测并写入异常表。"""

from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import psycopg
import pytest

from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_read_engines, create_session_factory
from app.infra.settings import Settings
from app.modules.analysis import anomaly_store
from app.modules.analysis.anomaly_store import load_series, save_events
from app.modules.analysis.patrol import PATROL, PatrolService
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.runtime.jobs import Job, JobQueue, JobWorker, LeaseLostError, PermanentJobError
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.query import DateRange
from tests.db_support import plain, temp_database
from tests.detection_support import detect_at, series_of, target_of
from tests.integration.test_clarify import sql
from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration

WINDOW = DateRange(
    start=gen.DEFAULT_TODAY - timedelta(days=7), end=gen.DEFAULT_TODAY - timedelta(1)
)
HQ = Identity("system", "巡检", "headquarters")


def reload(url: str, data: Any) -> None:
    with psycopg.connect(plain(url)) as conn:
        loader.load(conn, data)


def simulate(scenario: str = "default") -> Any:
    # 只保留检测用得到的日期，缩短灌数时间。
    data = gen.generate(scenario=scenario)
    first = WINDOW.start - timedelta(days=28)
    t = data.tables
    t["biz.orders"] = [r for r in t["biz.orders"] if r[5] and r[5] >= first]
    t["biz.order_items"] = [r for r in t["biz.order_items"] if r[5] and r[5] >= first]
    kept = {r[0] for r in t["biz.order_items"]}
    t["biz.refunds"] = [r for r in t["biz.refunds"] if r[1] in kept]
    t["biz.traffic_daily"] = [r for r in t["biz.traffic_daily"] if r[0] >= first]
    for name in ("biz.ad_spend_daily", "biz.inventory_daily", "biz.quality_feedback"):
        t[name] = []
    return data


@pytest.fixture(scope="module")
def data() -> Any:
    return simulate()


@pytest.fixture(scope="module")
def db_url(data: Any) -> Iterator[str]:
    with temp_database() as url:
        reload(url, data)
        yield url


@pytest.fixture()
async def env(db_url: str) -> AsyncIterator[tuple[JobQueue, PatrolService, ScopedQueries]]:
    sql(db_url, "TRUNCATE app.tasks, app.anomalies, app.jobs")
    settings = Settings(database_url=db_url)
    engine = create_engine(settings)
    readers = create_read_engines(settings)
    sessions = create_session_factory(engine)
    runtime = RuntimeService(sessions, sessions)
    queue = JobQueue(sessions, SystemClock())
    queries = ScopedQueries(readers, runtime.business_date, SystemClock())
    yield queue, PatrolService(queue, runtime, queries), queries
    for e in (engine, *readers.values()):
        await e.dispose()


Env = tuple[JobQueue, PatrolService, ScopedQueries]


async def patrol(env: Env, db_url: str, scope: str = "all") -> Job:
    queue, service, _ = env
    ((version,),) = sql(db_url, "SELECT version FROM app.clock")
    payload = {
        "trigger": "manual",
        "start": WINDOW.start,
        "end": WINDOW.end,
        "clock_version": version,
    }
    job, _ = await queue.enqueue(PATROL, "admin", scope, payload)
    await JobWorker(queue, {PATROL: service.run}).run_once()
    done = await queue.get(job.job_id)
    assert done and done.status == "succeeded"
    return done


def stored(db_url: str) -> list[tuple[Any, ...]]:
    return sql(
        db_url,
        "SELECT anomaly_id, event_id, region_id, object_type, object_id, metric,"
        " impact_amount, is_lead FROM app.anomalies ORDER BY region_id, object_id, metric",
    )


async def test_patrol_matches_independent_totals(env: Env, db_url: str, data: Any) -> None:
    job = await patrol(env, db_url)
    expected = detect_at(series_of(data))
    assert job.result and job.result["skipped"] == []
    assert job.result["checked"] == expected.checked == 76
    assert job.result["events"] == len(expected.events) == 4

    rows = stored(db_url)
    got = {(r[2], r[3], r[4], r[5]): (r[6], r[7]) for r in rows}
    want = {
        (s.region_id, s.object_type, s.object_id, s.metric): (
            s.impact.quantize(Decimal("0.01"), ROUND_HALF_UP),
            s == e.lead,
        )
        for e in expected.events
        for s in e.signals
    }
    assert got == want
    values = {
        tuple(r[:4]): tuple(r[4:])
        for r in sql(
            db_url,
            "SELECT region_id, object_type, object_id, metric, baseline, current_value,"
            " period_start FROM app.anomalies",
        )
    }
    for e in expected.events:
        for s in e.signals:
            places = Decimal("0.01" if s.metric == "gmv" else "0.000001")
            assert values[s.region_id, s.object_type, s.object_id, s.metric] == (
                s.baseline.quantize(places, ROUND_HALF_UP),
                s.current.quantize(places, ROUND_HALF_UP),
                WINDOW.start,
            )
    assert len({(r[1], r[2]) for r in rows}) == len({r[1] for r in rows}) == 4
    for a in data.anomalies:
        assert (a.region, *target_of(a)) in {k[:3] for k in got}

    # 重跑沿用原编号，并清掉不再成立的触发项。
    sql(
        db_url,
        "INSERT INTO app.anomalies (anomaly_id, event_id, region_id, object_type, object_id,"
        " metric, period_start, anomaly_date, baseline, current_value, impact_amount, is_lead,"
        " evidence, created_at) VALUES ('gone', %s, %s, 'product', '已消失', 'gmv', %s, %s,"
        " 1, 0, 1, false, '{}', now())",
        rows[0][1],
        rows[0][2],
        WINDOW.start,
        WINDOW.end,
    )
    sql(db_url, "UPDATE app.anomalies SET cause = 'unknown', evidence = '{\"a\": 1}'")
    again = await patrol(env, db_url)
    assert stored(db_url) == rows
    assert sql(db_url, "SELECT DISTINCT evidence FROM app.anomalies") == [({},)]
    assert sql(db_url, "SELECT DISTINCT job_id, cause FROM app.anomalies") == [(again.job_id, None)]


async def test_scoped_patrol_and_history(env: Env, db_url: str, data: Any) -> None:
    region = next(a.region for a in data.anomalies if a.kind == "unknown")
    job = await patrol(env, db_url, region)
    assert job.result and job.result["checked"] == 19
    assert {r[2] for r in stored(db_url)} == {region}
    await patrol(env, db_url)
    everyone = stored(db_url)
    await patrol(env, db_url, region)
    assert stored(db_url) == everyone

    # 该区域此前三周都有已记录的区域级异常，基期样本不足。
    sql(
        db_url,
        "INSERT INTO app.anomalies (anomaly_id, event_id, region_id, object_type, object_id,"
        " metric, period_start, anomaly_date, baseline, current_value, impact_amount, is_lead,"
        " evidence, created_at) VALUES ('old', 'old', %s, 'region', %s, 'gmv', %s, %s,"
        " 1, 0, 1, true, '{}', now())",
        region,
        region,
        WINDOW.start - timedelta(days=21),
        WINDOW.start - timedelta(days=1),
    )
    job = await patrol(env, db_url)
    assert job.result and job.result["checked"] == 57
    assert {s["region"] for s in job.result["skipped"]} == {region}
    assert len(job.result["skipped"]) == 19
    assert region not in {r[2] for r in stored(db_url) if r[0] != "old"}


async def test_chunked_queries(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, queries = env
    whole = await load_series(queries, HQ, ["east"], WINDOW)
    monkeypatch.setattr(anomaly_store, "MAX_LIMIT", 100)
    assert await load_series(queries, HQ, ["east"], WINDOW) == whole
    assert len(whole) == 19


async def test_save_requires_lease_and_version(env: Env, db_url: str) -> None:
    queue, _, _ = env
    await queue.enqueue(PATROL, "admin", "all", {"clock_version": -1})
    job = await queue.claim([PATROL])
    assert job
    with pytest.raises(PermanentJobError):
        await save_events(queue, job, list(REGIONS), WINDOW, [])
    await queue.release(job)
    with pytest.raises(LeaseLostError):
        await save_events(queue, job, list(REGIONS), WINDOW, [])


async def test_reload_clears_anomalies(env: Env, db_url: str, data: Any) -> None:
    await patrol(env, db_url, data.anomalies[0].region)
    assert stored(db_url)
    campaign = simulate("campaign")
    reload(db_url, campaign)
    try:
        assert stored(db_url) == []
        (a,) = campaign.anomalies
        await patrol(env, db_url, a.region)
        assert (a.region, *target_of(a)) in {r[2:5] for r in stored(db_url)}
    finally:
        reload(db_url, data)
