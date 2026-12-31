"""在模拟数据上验证检出、误报和活动变化场景。"""

import hashlib
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.modules.analysis.baseline import build_baseline
from tests.detection_support import detect_at, series_of, target_of
from tests.simulator_support import gen, records

SEEDS = (11, 12)


def fingerprint(data: Any) -> str:
    digest = hashlib.sha256()
    for name, rows in data.tables.items():
        digest.update(name.encode())
        for row in rows:
            digest.update(repr(row).encode())
    return digest.hexdigest()[:16]


def test_default_data_unchanged() -> None:
    # 摘要取自加入可选场景之前的生成结果。
    assert fingerprint(gen.generate(seed=7, days=42, scale=0.3)) == "c53266a223067d4a"


def test_scenarios() -> None:
    assert gen.generate(days=42, scale=0.1, scenario="clean").anomalies == []
    with pytest.raises(ValueError):
        gen.generate(scenario="other")
    with pytest.raises(ValueError):
        gen.generate(scenario="campaign", with_anomalies=False)


@pytest.mark.parametrize("seed", SEEDS)
def test_planted_anomalies_detected(seed: int) -> None:
    data = gen.generate(seed=seed)
    events = {e.region_id: e for e in detect_at(series_of(data)).events}
    for a in data.anomalies:
        signals = events[a.region].signals
        assert target_of(a) in {(s.object_type, s.object_id) for s in signals}, a.kind
        if a.kind == "quality_issue":
            assert events[a.region].lead.rule == "product_refund"


@pytest.mark.parametrize("seed", SEEDS)
def test_campaign_scenario(seed: int) -> None:
    data = gen.generate(seed=seed, scenario="campaign")
    (a,) = data.anomalies
    assert a.kind == "campaign_change"
    (truth,) = records(data, "eval.ground_truth")
    assert truth["anomaly_type"] == "campaign_change"
    (campaign,) = [c for c in records(data, "biz.campaigns") if c["channel"]]
    assert (campaign["region_id"], campaign["channel"]) == (a.region, a.object_id)
    assert campaign["end_date"] == a.start - timedelta(days=1)
    assert (campaign["end_date"] - campaign["start_date"]).days == 13
    during = [
        row[3]
        for row in data.tables["biz.inventory_daily"]
        if row[1] == a.region and campaign["start_date"] <= row[0] <= campaign["end_date"]
    ]
    assert during and min(during) > 0

    series = series_of(data)
    (event,) = [e for e in detect_at(series).events if e.region_id == a.region]
    hit = next(s for s in event.signals if (s.object_type, s.object_id) == target_of(a))
    assert 1 - hit.current / hit.baseline >= Decimal("0.2")

    visitors: dict[date, Decimal] = {}
    orders: dict[date, Decimal] = {}
    for day, region, channel, n in data.tables["biz.traffic_daily"]:
        if (region, channel) == (a.region, a.object_id):
            visitors[day] = Decimal(n)
    for _, region, channel, _, _, day, _ in data.tables["biz.orders"]:
        if day and (region, channel) == (a.region, a.object_id):
            orders[day] = orders.get(day, Decimal(0)) + 1
    base = build_baseline(a.start, a.end, min(visitors))
    drop = base.expected(orders) / base.expected(visitors) - base.actual(orders) / base.actual(
        visitors
    )
    assert drop >= Decimal("0.003")


def test_few_false_alarms_on_clean_data() -> None:
    # 每个种子检查最近 6 个互不重叠的窗口，避开数据初期的默认促销。
    alarms = []
    for seed in (21, 22, 23):
        series = series_of(gen.generate(seed=seed, scenario="clean"))
        for weeks in range(6):
            found = detect_at(series, weeks)
            assert found.checked == 4 * (1 + 3 + 15) and not found.skipped
            alarms += [s for e in found.events for s in e.signals]
    # 18 次巡检、72 个区域窗口。20 个种子的实测误报率约为每个区域窗口 1.7%。
    assert not [s for s in alarms if s.rule == "region_gmv"]
    assert len(alarms) <= 3, alarms
