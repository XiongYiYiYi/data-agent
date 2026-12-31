"""基期、检测和合并，使用归因规格的手算例子。"""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.analysis.baseline import KnownAnomaly, build_baseline, excluded_days, ratio
from app.modules.analysis.detection import (
    ObjectSeries,
    Signal,
    Totals,
    detect,
    evaluate,
    load_config,
    merge,
    read_config,
)
from tests.attribution_examples import EXAMPLES, daily_values, days_between

START, END, FIRST = date(2026, 12, 23), date(2026, 12, 29), date(2026, 10, 1)


def cases(name: str) -> Any:
    return pytest.mark.parametrize("case", EXAMPLES[name], ids=lambda c: c["id"])


def flat(before: int, after: int) -> dict[date, Decimal]:
    """基期每周 before，本期每周 after，全部记在周三。"""

    return {
        d: Decimal(after if d >= START else before)
        for d in days_between(START - timedelta(days=28), END)
        if d.weekday() == 2
    }


@cases("baseline")
def test_baseline(case: dict[str, Any]) -> None:
    expect = case["expect"]
    start, end = case["period"]
    base = build_baseline(start, end, case["data_start"], set(case["excluded"]))
    assert [base.window_start, base.window_end] == expect["window"]
    assert list(base.excluded) == case["excluded"]
    for w, n in expect.get("samples", {}).items():
        assert base.counts[w] == n
    assert base.missing == expect.get("insufficient", [])
    assert base.sufficient == ("insufficient" not in expect)
    if not base.sufficient:
        with pytest.raises(ValueError):
            base.expected({})
        return
    totals = {
        m: base.expected({d: Decimal(v) for d, v in values.items()})
        for m, values in daily_values(case).items()
    }
    assert totals == expect["totals"]
    if "conversion_rate" in expect:
        assert ratio(totals["paid_orders"], totals["visitors"]) == Decimal(
            str(expect["conversion_rate"])
        )


def test_baseline_without_data() -> None:
    assert not build_baseline(START, END, None).sufficient
    assert not build_baseline(START, END, START + timedelta(days=1)).sufficient
    assert ratio(Decimal(1), Decimal(0)) is None


def test_excluded_days() -> None:
    week = (date(2026, 12, 9), date(2026, 12, 15))
    product = KnownAnomaly("east", "product", "口红", *week)
    assert excluded_days([product], "east", START) == set()
    assert excluded_days([product], "east", START, "product", "口红") == set(days_between(*week))
    assert excluded_days([product], "south", START, "product", "口红") == set()
    region = KnownAnomaly("east", "region", "east", *week)
    assert len(excluded_days([region], "east", START, "channel", "app")) == 7
    # 与本期重叠的已记录异常不剔除，配置的日期照常剔除。
    overlap = (date(2026, 12, 20), date(2026, 12, 26))
    assert excluded_days([KnownAnomaly("east", "region", "east", *overlap)], "east", START) == set()
    fixed = KnownAnomaly("east", "region", "east", *overlap, configured=True)
    base = build_baseline(START, END, FIRST, excluded_days([fixed], "east", START))
    assert list(base.excluded) == days_between(overlap[0], START - timedelta(days=1))


@cases("detection")
def test_rules(case: dict[str, Any]) -> None:
    def totals(v: Any) -> Totals:
        return Totals.of(v["gmv"], v["refund_amount"]) if isinstance(v, dict) else Totals.of(v)

    hit = evaluate(
        load_config(), "east", case["rule"], "x", totals(case["base"]), totals(case["current"])
    )
    assert (hit is not None) == case["hit"]
    if hit:
        assert hit.impact == case["impact"]


def test_amount_floor_and_name_order() -> None:
    config = load_config()
    assert (
        evaluate(config, "east", "channel_gmv", "app", Totals.of(100000), Totals.of(75000)) is None
    )
    assert evaluate(config, "east", "product_gmv", "x", Totals.of(20000), Totals.of(11000)) is None
    pair = [
        Signal("east", "product_gmv", name, Decimal(0), Decimal(0), Decimal(20000))
        for name in ("b", "a")
    ]
    assert merge(pair)[0].lead.object_id == "a"


@cases("merge")
def test_merge(case: dict[str, Any]) -> None:
    signals = [
        Signal(s["region"], s["rule"], s["object"], Decimal(0), Decimal(0), Decimal(s["impact"]))
        for s in case["signals"]
    ]
    for order in (signals, signals[::-1]):
        assert [
            {
                "region": e.region_id,
                "impact": e.impact,
                "lead": [e.lead.rule, e.lead.object_id],
                "count": len(e.signals),
            }
            for e in merge(order)
        ] == case["expect"]


def test_detect_objects() -> None:
    series = {
        ("east", "region", "east"): ObjectSeries(flat(400000, 300000)),
        ("east", "channel", "app"): ObjectSeries(flat(200000, 100000)),
        ("south", "product", "口红"): ObjectSeries(flat(20000, 20000), flat(1000, 5000)),
        ("north", "region", "north"): ObjectSeries(flat(400000, 400000)),
    }
    found = detect(load_config(), series, START, END, FIRST)
    assert found.checked == 4 and not found.skipped
    assert [(e.region_id, e.impact, len(e.signals)) for e in found.events] == [
        ("east", 100000, 2),
        ("south", 4000, 1),
    ]
    lead = found.events[1].lead
    assert (lead.metric, lead.object_type, lead.baseline, lead.current) == (
        "refund_rate",
        "product",
        Decimal("0.05"),
        Decimal("0.25"),
    )

    short = detect(load_config(), series, START, END, date(2026, 12, 14))
    assert short.checked == 0 and len(short.skipped) == 4 and not short.events


def test_detect_respects_known_anomalies() -> None:
    gmv = flat(100000, 70000)
    gmv[date(2026, 12, 16)] = Decimal(300000)
    series = {("east", "product", "口红"): ObjectSeries(gmv)}
    assert detect(load_config(), series, START, END, FIRST).events
    known = [KnownAnomaly("east", "product", "口红", date(2026, 12, 16), date(2026, 12, 22))]
    assert not detect(load_config(), series, START, END, FIRST, known).events

    long = [KnownAnomaly("east", "region", "east", date(2026, 12, 2), date(2026, 12, 22))]
    found = detect(load_config(), series, START, END, FIRST, long)
    assert [s.object_id for s in found.skipped] == ["口红"]


def test_exact_boundary_with_repeating_ratio() -> None:
    # 基期 1/3、本期 13/30，恰好上升 10 个百分点。
    hit = evaluate(
        load_config(),
        "east",
        "product_refund",
        "x",
        Totals.of(30000, 10000),
        Totals.of(30000, 13000),
    )
    assert hit and hit.impact == 3000


def test_config(tmp_path: Path) -> None:
    rules = "".join(
        f"  {r}: {{rate: '0.5', amount: '1'}}\n"
        for r in ("region_gmv", "channel_gmv", "product_gmv", "product_refund")
    )
    path = tmp_path / "c.yaml"
    head = f"rules:\n{rules}known_anomalies:\n  - {{start: 2026-12-16, end: 2026-12-16, "
    path.write_text(head + "regions: [east]}\n")
    config = read_config(path)
    assert config.version != load_config().version
    gmv = flat(400000, 250000)
    gmv[date(2026, 12, 16)] = Decimal(2000000)
    series = {("east", "region", "east"): ObjectSeries(gmv)}
    assert detect(load_config(), series, START, END, FIRST).events
    assert not detect(config, series, START, END, FIRST).events
    assert evaluate(config, "east", "region_gmv", "east", Totals.of(100), Totals.of(50))

    for bad in (
        "rules: {}\n",
        head + "regions: [x]}\n",
    ):
        path.write_text(bad)
        with pytest.raises(ValidationError):
            read_config(path)
