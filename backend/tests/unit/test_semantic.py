"""语义层的定义、校验和编译。"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.infra.clock import FakeClock
from app.modules.semantic.catalog import Catalog, load_catalog
from app.modules.semantic.compiler import ALL_REGIONS, Scope, compile_query, plan_query
from app.modules.semantic.query import (
    QueryError,
    ScopeError,
    TimeRange,
    parse_query,
    resolve_range,
    today_of,
)
from app.modules.semantic.service import change
from app.modules.semantic.templates import render_template

CATALOG = load_catalog()
TODAY = date(2026, 12, 30)  # 周三
EAST = Scope("华东")
WEEK = {"preset": "last_7_days"}


def plan(scope: Scope = ALL_REGIONS, **kw: Any):
    return plan_query(
        CATALOG, parse_query({"metrics": ["gmv"], "time_range": WEEK, **kw}), scope, TODAY
    )


def test_catalog_matches_agreed_metrics() -> None:
    assert len(CATALOG.metrics) == 10
    traffic_only = {"visitors", "conversion_rate", "ad_spend", "ad_roi"}
    for key in CATALOG.metrics:
        dims = CATALOG.allowed_dimensions(key)
        expected = ["time", "region", "channel"]
        assert dims == (expected if key in traffic_only else [*expected, "category", "product"])
    assert CATALOG.formula("conversion_rate") == "支付订单数 ÷ 访客数"


def test_catalog_rejects_broken_reference() -> None:
    raw = CATALOG.model_dump()
    raw["metrics"]["aov"]["denominator"] = "missing"
    with pytest.raises(ValidationError):
        Catalog.model_validate(raw)


@pytest.mark.parametrize(
    ("preset", "start", "end"),
    [
        ("yesterday", "2026-12-29", "2026-12-29"),
        ("last_7_days", "2026-12-23", "2026-12-29"),
        ("last_30_days", "2026-11-30", "2026-12-29"),
        ("this_week", "2026-12-28", "2026-12-29"),
        ("last_week", "2026-12-21", "2026-12-27"),
        ("this_month", "2026-12-01", "2026-12-29"),
        ("last_month", "2026-11-01", "2026-11-30"),
    ],
)
def test_presets(preset: Any, start: str, end: str) -> None:
    result = resolve_range(TimeRange(preset=preset), TODAY)
    assert (str(result.start), str(result.end)) == (start, end)


def test_dates() -> None:
    # UTC 16 点已是北京时间次日。
    assert today_of(FakeClock(datetime(2026, 12, 29, 16, tzinfo=UTC))) == TODAY
    prev = plan(
        time_range={"start": "2026-11-08", "end": "2026-11-14"}, compare="previous_period"
    ).previous
    assert prev and (str(prev.start), str(prev.end)) == ("2026-11-01", "2026-11-07")
    with pytest.raises(QueryError, match="完整一天"):
        resolve_range(TimeRange(preset="this_week"), date(2026, 12, 28))


@pytest.mark.parametrize(
    ("kw", "code", "text"),
    [
        ({"metrics": ["profit"]}, "unknown_metric", "profit"),
        ({"metrics": ["gmv", "gmv"]}, "duplicate_field", "重复"),
        ({"dimensions": ["city"]}, "unknown_dimension", "city"),
        (
            {"metrics": ["conversion_rate"], "dimensions": ["product"]},
            "unsupported_dimension",
            "转化率不能按商品",
        ),
        (
            {"metrics": ["ad_spend"], "filters": [{"dimension": "category", "value": "家电"}]},
            "unsupported_dimension",
            "品类",
        ),
        ({"filters": [{"dimension": "channel", "value": "抖音"}]}, "unknown_value", "抖音"),
        ({"filters": [{"dimension": "time", "value": "x"}]}, "invalid_filter", "time_range"),
        (
            {"filters": [{"dimension": "channel", "op": "in", "value": "App"}]},
            "invalid_query",
            "filters",
        ),
        ({"order_by": [{"field": "aov"}]}, "invalid_order", "aov"),
        ({"time_range": {"start": "2026-12-02", "end": "2026-12-01"}}, "invalid_range", "晚于"),
        (
            {"time_range": {"start": "2026-12-01", "end": "2026-12-30"}},
            "invalid_range",
            "2026-12-29",
        ),
        ({"time_range": {"start": "2024-01-01", "end": "2026-01-01"}}, "invalid_range", "366"),
        ({"time_range": {"start": "2026-12-01"}}, "invalid_query", "time_range"),
        ({"limit": 1000}, "invalid_query", "limit"),
        ({"sql": "select 1"}, "invalid_query", "sql"),
    ],
)
def test_errors_are_specific(kw: dict[str, Any], code: str, text: str) -> None:
    with pytest.raises(QueryError) as info:
        plan(**kw)
    assert info.value.code == code
    assert text in info.value.message


def test_scope() -> None:
    assert plan(EAST).filters == {"region": ["华东"]}
    assert plan().filters == {}
    for kw in (
        {"dimensions": ["region"]},
        {"filters": [{"dimension": "region", "value": "华南"}]},
        {"filters": [{"dimension": "region", "op": "in", "value": ["华东", "华南"]}]},
        {"metrics": ["nope"], "dimensions": ["region"]},
    ):
        with pytest.raises(ScopeError):
            plan(EAST, **kw)


def test_values_are_bound_parameters() -> None:
    evil = "x'; DROP TABLE biz.orders; --"
    p = plan(
        filters=[{"dimension": "product", "value": evil}, {"dimension": "channel", "value": "app"}]
    )
    compiled = compile_query(CATALOG, p, p.period)
    assert evil not in compiled.sql
    assert compiled.params["f0"] == [evil] and compiled.params["f1"] == ["app"]


def test_cross_source_aggregates_separately() -> None:
    p = plan(metrics=["conversion_rate"], dimensions=["channel"])
    sql = compile_query(CATALOG, p, p.period).sql
    assert sql.count("GROUP BY") == 2 and "FULL JOIN" in sql


def test_change() -> None:
    assert change(150, 100, "money") == Decimal("0.5")
    assert change(Decimal("0.05"), Decimal("0.04"), "ratio") == Decimal("0.01")
    assert change(10, 0, "count") is None
    assert change(None, 1, "money") is None


def test_templates() -> None:
    for key in CATALOG.templates:
        plan_query(CATALOG, render_template(CATALOG, key), ALL_REGIONS, TODAY)
    spec = render_template(
        CATALOG, "metric_by_dimension", {"metric": "aov", "dimension": "category"}
    )
    assert spec.metrics == ["aov"] and spec.order_by[0].field == "aov"
    with pytest.raises(ScopeError):
        plan_query(CATALOG, render_template(CATALOG, "region_compare"), EAST, TODAY)
    for key, args in (("nope", {}), ("overview", {"x": "1"}), ("overview", {"period": "forever"})):
        with pytest.raises(QueryError):
            render_template(CATALOG, key, args)
