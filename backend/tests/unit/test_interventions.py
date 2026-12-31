"""模拟器对干预事件的隐藏效果和自然回升。"""

from collections import Counter
from datetime import date, timedelta
from functools import cache
from typing import Any

import pytest

from app.modules.actions.rules import BY_ACTION
from tests.detection_support import target_of
from tests.simulator_support import gen, load_module, records

ext = load_module("extend")
sim = load_module("intervene")
SEED, TODAY = 1, gen.DEFAULT_TODAY
ORIGIN = ext.Origin(SEED, TODAY, 56, 0.6, "default")
ANOMALIES = gen.plan_anomalies(SEED, TODAY)
STOCK, CUT, QUALITY, UNKNOWN = ANOMALIES
PARAMS = {"restock": {"quantity": 500}, "adjust_budget": {"budgetTarget": "4321.50"}}


def day(n: int) -> date:
    return TODAY + timedelta(days=n)


def event(a: Any, n: int = 0, event_id: str = "") -> Any:
    kind, obj = target_of(a)
    action = sim.ACTION_FOR[a.kind]
    return sim.Intervention(
        event_id or a.kind, a.region, kind, obj, action, PARAMS.get(action, {}), day(n)
    )


def forced(**kw: Any) -> dict[str, Any]:
    return {kind: kw for kind in sim.ACTION_FOR}


@cache
def run(outcome: str, shared: bool = False, treat: bool = True) -> tuple[Any, Any]:
    events = [event(a) for a in ANOMALIES[:3]] if treat else []
    fx = sim.plan_effects(SEED, ANOMALIES, events, forced(outcome=outcome, delay=4, shared=shared))
    more = gen.Extension(14, effects=fx)
    return gen.generate(SEED, TODAY, 56, 0.6, extension=more), more


def daily(data: Any, a: Any, peers: bool = False) -> Counter[date]:
    """对象或同区域同类对象每天的销量或访客数。"""

    out: Counter[date] = Counter()
    if a.kind == "ad_cut":
        for d, region, channel, visitors in data.tables["biz.traffic_daily"]:
            if region == a.region and (channel != a.object_id) == peers:
                out[d] += visitors
        return out
    target = int(a.object_id)
    group = gen.CATALOG[target - 1][1]
    wanted = {
        i for i, (_, c, _) in enumerate(gen.CATALOG, 1) if c == group and (i != target) == peers
    }
    for r in data.tables["biz.order_items"]:
        if r[2] == a.region and r[3] in wanted and r[5]:
            out[r[5]] += r[6]
    return out


def total(series: Counter[date], start: date, n: int) -> float:
    return sum(series[start + timedelta(days=i)] for i in range(n))


def change(data: Any, a: Any, peers: bool = False) -> float:
    series = daily(data, a, peers)
    normal = total(series, a.start - timedelta(days=28), 28) / 4
    return (total(series, TODAY, 7) - total(series, day(-7), 7)) / normal


def refund_rate(data: Any, start: date) -> float:
    end = start + timedelta(days=14)
    key = (QUALITY.region, int(QUALITY.object_id))
    paid = sum(
        r[8]
        for r in data.tables["biz.order_items"]
        if r[2:4] == key and r[5] and start <= r[5] < end
    )
    back = sum(
        r[8] for r in data.tables["biz.refunds"] if r[2:4] == key and r[7] and start <= r[7] < end
    )
    return float(back / paid)


def stock_rows(data: Any) -> dict[date, tuple[int, int]]:
    return {
        d: (left, inbound)
        for d, region, p, left, inbound in data.tables["biz.inventory_daily"]
        if region == STOCK.region and p == int(STOCK.object_id) and d >= TODAY
    }


def test_actions_match_backend() -> None:
    assert {r.cause: r.action for r in BY_ACTION.values()} == sim.ACTION_FOR


def test_hidden_distribution() -> None:
    drawn = [sim.hidden_for(s, a) for s in range(1000) for a in ANOMALIES[:3]]
    share = {k: v / len(drawn) for k, v in Counter(h.outcome for h in drawn).items()}
    for name, want in zip(sim.OUTCOMES, (0.6, 0.2, 0.1, 0.1), strict=True):
        assert abs(share[name] - want) < 0.03, name
    assert {h.delay for h in drawn if h.outcome == "delayed"} == {3, 4, 5}
    assert all(h.delay == 0 for h in drawn if h.outcome != "delayed")
    assert sim.hidden_for(5, STOCK) == sim.hidden_for(5, STOCK)


def test_effective() -> None:
    data, more = run("effective")
    assert stock_rows(data)[TODAY][1] == 500
    assert change(data, STOCK) > 0.6 and change(data, CUT) > 0.25
    assert refund_rate(data, TODAY) < refund_rate(data, day(-14)) - 0.08
    assert [t["anomaly_id"] for t in more.effects.truth] == [2, 3, 1]
    assert {t["recovered_on"] for t in more.effects.truth} == {TODAY}


def test_delayed() -> None:
    data, more = run("delayed")
    rows = stock_rows(data)
    assert all(rows[day(i)] == (0, 0) for i in range(4)) and rows[day(4)][1] == 500
    idle, full = daily(run("ineffective")[0], CUT), daily(run("effective")[0], CUT)
    late = daily(data, CUT)
    assert all(late[day(i)] == idle[day(i)] for i in range(4))
    assert all(late[day(i)] == full[day(i)] for i in range(4, 14))
    assert {(t["delay_days"], t["recovered_on"]) for t in more.effects.truth} == {(4, day(4))}


def test_ineffective_keeps_anomalies() -> None:
    data, more = run("ineffective")
    assert set(stock_rows(data).values()) == {(0, 0)}
    assert abs(change(data, CUT)) < 0.1
    assert refund_rate(data, TODAY) > 0.2
    assert {t["recovered_on"] for t in more.effects.truth} == {None}
    # 动作本身照常执行：预算恢复，花费随之增加。
    added = more.added[TODAY]["biz.ad_budgets"]
    assert [(r, c, d, str(v)) for r, c, d, v in added] == [
        (CUT.region, CUT.object_id, TODAY, "4321.50")
    ]
    spend = [
        float(v)
        for d, r, c, v in data.tables["biz.ad_spend_daily"]
        if (d, r, c) == (TODAY, CUT.region, CUT.object_id)
    ]
    assert 3600 < spend[0] <= 4321.5


def test_untreated_anomalies_persist() -> None:
    data, more = run("effective", treat=False)
    assert more.effects.truth == []
    assert set(stock_rows(data).values()) == {(0, 0)}
    assert abs(change(data, CUT)) < 0.1 and refund_rate(data, TODAY) > 0.2
    orders: Counter[date] = Counter(
        r["paid_date"]
        for r in records(data, "biz.orders")
        if r["region_id"] == UNKNOWN.region and r["paid_date"]
    )
    assert total(orders, TODAY, 14) / 2 < 0.85 * total(orders, day(-35), 28) / 4


def test_rebound_is_independent_of_treatment() -> None:
    alone, _ = run("rebound", treat=False)
    treated, more = run("rebound")
    assert alone.tables["biz.order_items"] == treated.tables["biz.order_items"]
    assert {t["outcome"] for t in more.effects.truth} == {"rebound"}
    assert change(alone, STOCK) > 0.3 and change(alone, CUT) > 0.25
    assert abs(change(alone, CUT, peers=True)) < 0.1
    assert refund_rate(alone, TODAY) < refund_rate(alone, day(-14)) - 0.05


def test_shared_rebound() -> None:
    data, _ = run("rebound", shared=True)
    for a in (STOCK, CUT):
        assert change(data, a, peers=True) > 0.25
        assert abs(change(data, a) - change(data, a, peers=True)) < 0.35


def test_unmatched_and_repeated() -> None:
    miss = sim.Intervention(
        "m", STOCK.region, "product", "电热水壶", "restock", {"quantity": 9}, TODAY
    )
    wrong = sim.Intervention(
        "w", STOCK.region, "product", target_of(STOCK)[1], "investigate_quality", {}, TODAY
    )
    fx = sim.plan_effects(SEED, ANOMALIES, [miss, wrong], forced(outcome="effective"))
    assert not fx.recovered and not fx.restock
    assert [(t["outcome"], t["anomaly_id"], t["params"]["matched"]) for t in fx.truth] == [
        ("ineffective", None, False)
    ] * 2
    fx = sim.plan_effects(
        SEED, ANOMALIES, [event(STOCK, 8, "b"), event(STOCK, 0, "a")], forced(outcome="effective")
    )
    assert [(t["event_id"], t["recovered_on"], t["params"]["repeat"]) for t in fx.truth] == [
        ("a", TODAY, False),
        ("b", None, True),
    ]


def test_history_kept_and_steps_independent() -> None:
    base = gen.generate(SEED, TODAY, 56, 0.6)
    for outcome in ("effective", "rebound"):
        data, more = run(outcome, shared=outcome == "rebound")
        for name, rows in base.tables.items():
            assert data.tables[name][: len(rows)] == rows, name
            added = [r for d in sorted(more.added) for r in more.added[d].get(name, [])]
            assert data.tables[name][len(rows) :] == added, name

    events = [event(STOCK, 0), event(CUT, 3)]
    how = forced(outcome="delayed", delay=3)
    short = ext.extend(ORIGIN, day(3), events, how)
    long = ext.extend(ORIGIN, day(7), events, how)
    assert all(long.added[d] == rows for d, rows in short.added.items())
    assert [t["event_id"] for t in short.effects.truth] == ["stockout"]
    assert len(long.effects.truth) == 2


def test_clean_scenario_has_no_match() -> None:
    clean = ext.Origin(SEED, TODAY, 42, 0.1, "clean")
    (truth,) = ext.extend(clean, day(1), [event(STOCK)]).effects.truth
    assert truth["outcome"] == "ineffective" and truth["anomaly_id"] is None


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"unknown": {"outcome": "effective"}},
        {"stockout": {"outcome": "x"}},
        {"stockout": {"outcome": "delayed", "delay": 0}},
        {"stockout": {"outcome": "delayed", "delay": 10**9}},
        {"stockout": {"outcome": "delayed", "delays": 3}},
    ],
)
def test_bad_overrides(bad: Any) -> None:
    with pytest.raises(ValueError):
        sim.check_overrides(bad)
