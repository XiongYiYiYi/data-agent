"""效果验证的对照选择、双重差分和判定。"""

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest

from app.modules.actions.checker import Inputs, Subject, evaluate, observe
from app.modules.actions.effects import Group, judge, pick_controls, trend
from app.modules.actions.rules import BY_ACTION, normal_baseline
from app.modules.analysis.baseline import KnownAnomaly, days_of
from tests.action_examples import cases

ONSET = date(2026, 12, 20)
TODAY = date(2026, 12, 30)
START = date(2026, 1, 1)
RESTOCK, QUALITY = BY_ACTION["restock"], BY_ACTION["investigate_quality"]


def day(n: int, base: date = TODAY) -> date:
    return base + timedelta(days=n)


def group(action: str, row: list[Any]) -> Group:
    if action == "investigate_quality":
        return Group(Fraction(row[0]), Fraction(row[1]), pre_orders=row[2], post_orders=row[3])
    return Group(Fraction(row[1]), Fraction(row[2]), Fraction(row[0]))


@cases("effects")
def test_examples(case: dict[str, Any]) -> None:
    action, want = case["action"], case["expect"]
    o = judge(
        BY_ACTION[action],
        group(action, case["treated"]),
        [group(action, c) for c in case["controls"]],
    )
    assert (o.verdict, o.reason) == (want["verdict"], want.get("reason"))
    if o.verdict == "inconclusive":
        assert o.net is None
    else:
        assert (o.treated, o.control, o.net) == tuple(
            Fraction(want[k]) for k in ("treated", "control", "net")
        )


def halves(first: int, second: int) -> dict[date, Decimal]:
    days = days_of(day(-28, ONSET), day(-1, ONSET))
    return {d: Decimal(first if i < 14 else second) for i, d in enumerate(days)}


@cases("controls")
def test_pick_example(case: dict[str, Any]) -> None:
    base = normal_baseline(ONSET, 7, START)
    found = {k: trend(base, halves(*v)) for k, v in case["candidates"].items()}
    picked = pick_controls(trend(base, halves(*case["treated"])), found, case["intervened"])
    assert [k for k, _ in picked] == case["expect"]


def test_trend_and_ties() -> None:
    series = halves(10, 12)
    series[day(-1, ONSET)] = Decimal(1000)
    assert trend(normal_baseline(ONSET, 7, START, {day(-1, ONSET)}), series) == Fraction(1, 5)
    assert trend(normal_baseline(ONSET, 7, START), halves(0, 5)) is None
    assert trend(normal_baseline(ONSET, 7, day(-10, ONSET)), series) is None
    assert pick_controls(None, {"a": Fraction(0)}) == []
    gaps = {"b": Fraction(1, 10), "a": Fraction(-1, 10), "c": Fraction(1, 5), "d": None}
    assert [k for k, _ in pick_controls(Fraction(0), gaps)] == ["a", "b", "c"]
    assert pick_controls(Fraction(0), {"e": Fraction(21, 100)}) == []


def test_inconclusive_order() -> None:
    assert judge(RESTOCK, Group(Fraction(0), Fraction(19)), []).reason == "small_sample"
    assert judge(RESTOCK, Group(Fraction(0), Fraction(20)), []).reason == "no_baseline"
    assert judge(QUALITY, Group(None, Fraction(0), pre_orders=50, post_orders=50), []).reason == (
        "small_sample"
    )


def units(normal: int, pre: int, post: int) -> dict[str, dict[date, Decimal]]:
    out = halves(normal, normal)
    out |= {d: Decimal(pre) for d in days_of(day(-7), day(-1))}
    out |= {d: Decimal(post) for d in days_of(day(0), day(6))}
    return {"units_sold": out}


def refunds(pre: int, post: int, orders: int = 5) -> dict[str, dict[date, Decimal]]:
    days = days_of(day(-28, ONSET), day(13))
    return {
        "gmv": {d: Decimal(100) for d in days},
        "refund_amount": {d: Decimal(pre if d < TODAY else post) for d in days},
        "paid_orders": {d: Decimal(orders) for d in days},
    }


def test_evaluate_counts() -> None:
    s = Subject(RESTOCK, "east", "甲", ONSET, TODAY, {"normal": "70", "excluded": []})
    data = {
        "甲": units(10, 0, 8),
        "乙": units(20, 20, 22),
        "丙": units(10, 10, 50),
        "丁": units(0, 5, 5),
        "戊": units(10, 10, 50),
    }
    # 戊的基期几乎全被剔除，样本不足。
    known = [KnownAnomaly("east", "product", "戊", day(-28, ONSET), day(-2, ONSET))]
    got = evaluate(Inputs(s, data, START, known, {"甲", "丙"}, "家居"))
    e = got.effect
    assert got.controls == ["乙"]
    assert (e.verdict, e.net) == ("effective", 0.7)
    assert (e.treated.normal, e.treated.pre, e.treated.post) == (70, 0, 56)
    assert e.pooled and (e.pooled.pre, e.pooled.post, e.pooled.change) == (140, 154, 0.1)
    assert e.summary == "销量净恢复 70.0 个百分点，达到净恢复 30 个百分点的门槛。"
    assert len(e.trend.points) == 14 and e.trend.points[7].treated == 8
    assert (e.trend.treated_normal, e.trend.control_normal) == (70, 140)
    assert any("家居类" in n for n in e.notes)


def test_evaluate_refund() -> None:
    s = Subject(QUALITY, "east", "甲", ONSET, TODAY)
    data = {"甲": refunds(30, 10), "乙": refunds(8, 6, 3), "丙": refunds(4, 2, 1)}
    data["丁"] = refunds(5, 5)
    data["丁"]["gmv"] = {d: v for d, v in data["丁"]["gmv"].items() if d < TODAY}
    got = evaluate(Inputs(s, data, START))
    assert got.controls == ["丙", "乙"]
    assert got.outcome.net == Fraction(-18, 100)
    assert got.effect.treated.post_orders == 70 and got.effect.treated.normal is None
    assert got.effect.trend.points[0].control == pytest.approx(0.07)
    assert "退款率净下降 18.0 个百分点" in got.effect.summary


def test_observe_and_unknown() -> None:
    s = Subject(RESTOCK, "east", "甲", ONSET, TODAY)
    seen = observe(Inputs(s, {"甲": units(10, 5, 5), "乙": units(10, 10, 10)}, START, until=day(1)))
    assert len(seen.points) == 9 and seen.controls == ["乙"]
    alone = evaluate(Inputs(s, {"甲": units(10, 5, 5)}, START)).effect
    assert alone.reason == "no_control" and alone.trend.points[0].control is None
    fell = evaluate(Inputs(s, {"甲": units(10, 8, 5), "乙": units(10, 10, 10)}, START)).effect
    assert fell.verdict == "ineffective" and "净下降 30.0" in fell.summary
    few = evaluate(Inputs(s, {"甲": units(10, 0, 1)}, START)).effect
    assert few.reason == "small_sample" and "7 件" in few.summary
