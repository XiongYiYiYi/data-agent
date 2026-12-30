"""经语义层取数并拆解。"""

from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_read_engines, create_session_factory
from app.infra.settings import Settings
from app.modules.analysis.attribution import AttrRequest, Source, analyze, open_dataset
from app.modules.analysis.baseline import KnownAnomaly, build_baseline, days_of
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.query import DateRange, QueryError
from tests.db_support import temp_database
from tests.detection_support import detect_at, series_of
from tests.integration.test_detection_patrol import HQ, WINDOW, reload, simulate

pytestmark = pytest.mark.integration
FIRST = WINDOW.start - timedelta(days=28)


@pytest.fixture(scope="module")
def data() -> Any:
    return simulate()


@pytest.fixture(scope="module")
def db_url(data: Any) -> Iterator[str]:
    with temp_database() as url:
        reload(url, data)
        yield url


@pytest.fixture()
async def queries(db_url: str) -> AsyncIterator[ScopedQueries]:
    settings = Settings(database_url=db_url)
    engine = create_engine(settings)
    readers = create_read_engines(settings)
    sessions = create_session_factory(engine)
    yield ScopedQueries(readers, RuntimeService(sessions, sessions).business_date, SystemClock())
    for e in (engine, *readers.values()):
        await e.dispose()


async def test_matches_detection(queries: ScopedQueries, data: Any) -> None:
    labels = {"app": "App", "mini_program": "小程序", "web": "网页"}
    for event in detect_at(series_of(data)).events:
        s = event.lead
        filters = {"region": REGIONS[s.region_id]}
        if s.object_type != "region":
            filters[s.object_type] = labels.get(s.object_id, s.object_id)
        metric = "gmv" if s.metric == "gmv" else "refund_rate"
        ds = await open_dataset(Source(queries, HQ), AttrRequest(metric, WINDOW, filters))
        result = await analyze(ds)
        assert abs(result.before - s.baseline) < Decimal("0.000001")
        assert abs(result.after - s.current) < Decimal("0.000001")
        assert result.breakdown and not result.small
        b = result.breakdown
        assert sum(f.value for f in b.factors) == pytest.approx(b.change, rel=1e-6)
        for split in b.dimensions:
            got = sum(r.value for r in split.rows) + split.unallocated
            assert got == pytest.approx(b.change, rel=1e-6)


async def test_regions_with_own_exclusions(queries: ScopedQueries, data: Any) -> None:
    # 10 天的本期让各星期几权重不同，走按天取数。
    period = DateRange(start=WINDOW.end - timedelta(days=9), end=WINDOW.end)
    gone = days_of(FIRST + timedelta(days=5), FIRST + timedelta(days=8))
    known = [KnownAnomaly("east", "region", "east", gone[0], gone[-1])]
    ds = await open_dataset(Source(queries, HQ), AttrRequest("gmv", period), known)
    result = await analyze(ds)
    assert result.breakdown
    assert [d.dimension for d in result.breakdown.dimensions] == ["region", "channel", "product"]
    series = series_of(data)
    want = sum(
        build_baseline(period.start, period.end, FIRST, gone if r == "east" else ()).expected(
            series[r, "region", r].gmv
        )
        for r in REGIONS
    )
    assert abs(result.before - want) < Decimal("0.000001")
    for split in result.breakdown.dimensions:
        assert sum(r.before for r in split.rows) == pytest.approx(float(want))


async def test_region_identity_and_gaps(queries: ScopedQueries) -> None:
    south = Source(queries, Identity("south", "华南", "region", "south"))
    ds = await open_dataset(south, AttrRequest("conversion_rate", WINDOW))
    assert ds.regions == ["华南"]
    result = await analyze(ds)
    assert result.breakdown and [d.dimension for d in result.breakdown.dimensions] == ["channel"]

    early = DateRange(start=FIRST + timedelta(days=10), end=FIRST + timedelta(days=16))
    short = await analyze(await open_dataset(south, AttrRequest("gmv", early)))
    assert short.breakdown is None and "华南：周一" in short.problem

    with pytest.raises(QueryError):
        await open_dataset(south, AttrRequest("gmv", WINDOW, {"product": "不存在"}))
