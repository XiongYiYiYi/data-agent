"""时钟推进的步长规则和模拟器的增量生成。"""

import hashlib
from datetime import timedelta
from typing import Any

import pytest

from app.modules.runtime.advance import check_step
from tests.action_examples import cases
from tests.simulator_support import gen, load_module, records

ext = load_module("extend")
TODAY = gen.DEFAULT_TODAY
# 加入增量生成之前，同一组参数生成结果的摘要。
DIGESTS = {
    "default": "bb315be548871946a18f6df3a464ec7f418207c52ca17467eff08acb24879df5",
    "campaign": "a927c3f39c2ff9043e908616572e3412c0307e5cc03d3895f68d05ca78fc342b",
    "clean": "d591b36e41d631d2996f741e2defd5613647befb309ffba7597600c019bdcbb7",
}
DATE_COLUMN = {
    "biz.orders": "paid_date",
    "biz.order_items": "paid_date",
    "biz.refunds": "completed_date",
    "biz.traffic_daily": "stat_date",
    "biz.ad_spend_daily": "stat_date",
    "biz.inventory_daily": "stat_date",
    "biz.quality_feedback": "feedback_date",
}


@cases("clock")
def test_check_step(case: dict[str, Any]) -> None:
    assert check_step(case["used"], case["days"]) == case["expect"]


@pytest.mark.parametrize("scenario", list(DIGESTS))
def test_default_data_unchanged(scenario: str) -> None:
    data = gen.generate(days=42, scale=0.3, scenario=scenario)
    assert hashlib.sha256(repr(data.tables).encode()).hexdigest() == DIGESTS[scenario]


def test_extension_only_adds_rows() -> None:
    base = gen.generate(days=42, scale=0.3)
    more = gen.Extension(8)
    full = gen.generate(days=42, scale=0.3, extension=more)
    for name, rows in base.tables.items():
        assert full.tables[name][: len(rows)] == rows, name
        added = [r for d in sorted(more.added) for r in more.added[d].get(name, [])]
        assert full.tables[name][len(rows) :] == added, name
    assert sorted(more.added) == [TODAY + timedelta(days=i) for i in range(8)]
    for day, tables in more.added.items():
        for name, column in DATE_COLUMN.items():
            index = gen.COLUMNS[name].index(column)
            assert {r[index] for r in tables.get(name, [])} <= {day, None}, name
        assert len(tables["biz.traffic_daily"]) == 12

    # 初始数据里处理中的退款在 5 天内各补一条已完成的记录。
    pending = {r["order_item_id"] for r in records(base, "biz.refunds") if r["status"] == "pending"}
    later = records(full, "biz.refunds")[len(base.tables["biz.refunds"]) :]
    assert pending and pending <= {r["order_item_id"] for r in later}
    assert {r["status"] for r in later} == {"completed"}
    old_items = len(base.tables["biz.order_items"])
    feedback = records(full, "biz.quality_feedback")[len(base.tables["biz.quality_feedback"]) :]
    assert any(r["order_item_id"] <= old_items for r in feedback)


def test_extension_independent_of_steps() -> None:
    origin = ext.Origin(gen.DEFAULT_SEED, TODAY, 42, 0.2, "default")
    short = ext.extend(origin, TODAY + timedelta(days=3)).added
    long = ext.extend(origin, TODAY + timedelta(days=7)).added
    assert short and all(long[d] == rows for d, rows in short.items())


def test_clean_extension_keeps_volume() -> None:
    # 没有异常时，追加数据的量级与之前两周相近。
    more = gen.Extension(14)
    full = gen.generate(days=42, scale=0.5, scenario="clean", extension=more)
    cut, begin = TODAY, TODAY - timedelta(days=14)
    for name, column in DATE_COLUMN.items():
        days = [r[column] for r in records(full, name) if r[column] and r[column] >= begin]
        before = sum(d < cut for d in days)
        after = sum(d >= cut for d in days)
        assert 0.75 < after / before < 1.33, (name, before, after)
