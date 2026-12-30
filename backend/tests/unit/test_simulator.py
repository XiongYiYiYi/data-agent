"""模拟数据生成器的单元测试。"""

import subprocess
import sys
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from tests.simulator_support import ROOT, gen, records

SMALL = {"days": 42, "scale": 0.5}


@pytest.fixture(scope="module")
def data() -> Any:
    return gen.generate(**SMALL)


def test_allocate_matches_documented_example() -> None:
    assert gen.allocate(10000, [(1, 500), (2, 500), (3, 500)]) == [3334, 3333, 3333]
    # 余数相同时商品编号小的优先。
    assert gen.allocate(100, [(3, 1), (1, 1), (2, 1)]) == [33, 34, 33]
    assert gen.allocate(10, [(1, 1), (2, 2)]) == [3, 7]
    with pytest.raises(ValueError):
        gen.allocate(10, [(1, 0)])


def test_same_seed_is_reproducible(data: Any) -> None:
    assert gen.generate(**SMALL).tables == data.tables
    assert gen.generate(seed=7, **SMALL).tables["biz.orders"] != data.tables["biz.orders"]


def test_all_tables_filled_and_dates_before_today(data: Any) -> None:
    assert all(data.tables[name] for name in gen.COLUMNS)
    for row in records(data, "biz.traffic_daily"):
        assert data.today - timedelta(days=42) <= row["stat_date"] < data.today
    for row in records(data, "biz.orders"):
        if row["status"] == "paid":
            assert row["paid_at"].astimezone(gen.CN_TZ).date() == row["paid_date"]
        else:
            assert row["paid_date"] is None


def test_item_amounts_sum_to_order(data: Any) -> None:
    totals: dict[int, Decimal] = defaultdict(Decimal)
    items = {}
    for item in records(data, "biz.order_items"):
        totals[item["order_id"]] += item["paid_amount"]
        items[item["order_item_id"]] = item
    assert totals == {o["order_id"]: o["paid_amount"] for o in records(data, "biz.orders")}
    for refund in records(data, "biz.refunds"):
        item = items[refund["order_item_id"]]
        assert item["paid_date"] is not None
        assert refund["refund_amount"] <= item["paid_amount"]
        if refund["completed_date"]:
            assert item["paid_date"] < refund["completed_date"] < data.today


def _by_kind(data: Any) -> dict[str, Any]:
    return {a.kind: a for a in data.anomalies}


def test_planted_anomalies_are_visible(data: Any) -> None:
    kinds = _by_kind(data)
    assert set(kinds) == {"stockout", "ad_cut", "quality_issue", "unknown"}
    assert len({a.region for a in data.anomalies}) == 4

    def hits(kind: str, row: dict[str, Any], day: str, target: str) -> bool:
        return row[day] is not None and kinds[kind].hits(row["region_id"], row[day], row[target])

    items = records(data, "biz.order_items")
    assert not [i for i in items if hits("stockout", i, "paid_date", "product_id")]
    stock = [
        r
        for r in records(data, "biz.inventory_daily")
        if hits("stockout", r, "stat_date", "product_id")
    ]
    assert len(stock) == 7 and all(r["on_hand_qty"] == 0 for r in stock)

    budgets = [
        r for r in records(data, "biz.ad_budgets") if hits("ad_cut", r, "effective_from", "channel")
    ]
    assert len(budgets) == 1

    bad = [i for i in items if hits("quality_issue", i, "paid_date", "product_id")]
    refunded = {r["order_item_id"] for r in records(data, "biz.refunds")}
    assert sum(i["order_item_id"] in refunded for i in bad) / len(bad) > 0.2

    # 与同种子、无异常的数据对照，确认流量和转化确实下降。
    clean = gen.generate(**SMALL, with_anomalies=False)
    assert clean.tables["eval.ground_truth"] == []

    def visitors(d: Any) -> int:
        rows = records(d, "biz.traffic_daily")
        return sum(r["visitors"] for r in rows if hits("ad_cut", r, "stat_date", "channel"))

    def orders(d: Any) -> int:
        return sum(hits("unknown", r, "paid_date", "region_id") for r in records(d, "biz.orders"))

    assert visitors(data) < visitors(clean) * 0.7
    assert orders(data) < orders(clean) * 0.8


def test_rejects_invalid_arguments() -> None:
    with pytest.raises(ValueError):
        gen.generate(days=10)
    with pytest.raises(ValueError):
        gen.generate(scale=0)


@pytest.mark.parametrize("command", [["check"], ["format", "--check"]])
def test_simulator_passes_ruff(command: list[str]) -> None:
    # scripts/check.py 只检查 backend 和 scripts，这里补上 simulator。
    result = subprocess.run(
        [sys.executable, "-m", "ruff", *command, "simulator"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
