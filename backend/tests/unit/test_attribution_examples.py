"""用独立的算术核对归因规格里的手算例子。"""

import math
from datetime import timedelta
from fractions import Fraction
from typing import Any

import pytest

from tests.attribution_examples import EXAMPLES, ROOT, daily_values, days_between

RULES = {
    "region_gmv": (Fraction("0.15"), 50000),
    "channel_gmv": (Fraction("0.2"), 30000),
    "product_gmv": (Fraction("0.35"), 10000),
    "product_refund": (Fraction("0.1"), 3000),
}
SMALL = {"gmv": "0.05", "conversion_rate": "0.002", "refund_rate": "0.005"}
ALLOWED = {
    "stockout": {("gmv", "down"), ("conversion_rate", "down")},
    "ad_cut": {("gmv", "down")},
    "quality_issue": {("gmv", "down"), ("refund_rate", "up")},
    "campaign_change": {(m, d) for m in ("gmv", "conversion_rate") for d in ("up", "down")},
}


def cases(name: str) -> Any:
    return pytest.mark.parametrize("case", EXAMPLES[name], ids=lambda c: c["id"])


def exact(value: float) -> Fraction:
    return Fraction(str(value))


def test_examples_are_documented() -> None:
    spec = (ROOT / "docs" / "attribution-spec.md").read_text("utf-8")
    for name, items in EXAMPLES.items():
        ids = [c["id"] for c in items]
        assert len(ids) == len(set(ids)), name
        assert any(f"`{i}`" in spec for i in ids), name


@cases("baseline")
def test_baseline(case: dict[str, Any]) -> None:
    start, end = case["period"]
    expect = case["expect"]
    window = days_between(start - timedelta(days=28), start - timedelta(days=1))
    assert [window[0], window[-1]] == expect["window"]
    valid = [d for d in window if d >= case["data_start"] and d not in case["excluded"]]
    samples = {w: [d for d in valid if d.weekday() == w] for w in range(7)}
    for w, n in expect.get("samples", {}).items():
        assert len(samples[w]) == n
    period = days_between(start, end)
    short = sorted({d.weekday() for d in period if len(samples[d.weekday()]) < 2})
    assert short == expect.get("insufficient", [])
    if short:
        return
    totals = {
        m: sum(
            sum(v.get(d, 0) for d in samples[p.weekday()]) / len(samples[p.weekday()])
            for p in period
        )
        for m, v in daily_values(case).items()
    }
    assert totals == pytest.approx(expect["totals"])
    if "conversion_rate" in expect:
        assert totals["paid_orders"] / totals["visitors"] == pytest.approx(
            expect["conversion_rate"]
        )


@cases("detection")
def test_detection(case: dict[str, Any]) -> None:
    rate, amount = RULES[case["rule"]]
    base, cur = case["base"], case["current"]
    impact = Fraction(0)
    moved = Fraction(0)
    if case["rule"] == "product_refund":
        if base["gmv"] and cur["gmv"]:
            moved = Fraction(cur["refund_amount"], cur["gmv"]) - Fraction(
                base["refund_amount"], base["gmv"]
            )
            impact = moved * cur["gmv"]
    elif base:
        impact = Fraction(base - cur)
        moved = impact / base
    hit = moved >= rate and impact >= amount
    assert hit == case["hit"]
    if hit:
        assert impact == case["impact"]


@cases("merge")
def test_merge(case: dict[str, Any]) -> None:
    events = []
    for region in {s["region"] for s in case["signals"]}:
        group = [s for s in case["signals"] if s["region"] == region]
        group.sort(key=lambda s: (-s["impact"], list(RULES).index(s["rule"]), s["object"]))
        top = next((s for s in group if s["rule"] == "region_gmv"), group[0])
        lead = next((s for s in group if s["rule"] == "product_refund"), top)
        events.append(
            {
                "region": region,
                "impact": top["impact"],
                "lead": [lead["rule"], lead["object"]],
                "count": len(group),
            }
        )
    assert sorted(events, key=lambda e: -e["impact"]) == case["expect"]


@cases("lmdi")
def test_lmdi(case: dict[str, Any]) -> None:
    before, after, expect = case["base"], case["current"], case["expect"]
    v0 = math.prod(x or 0 for x in before)
    v1 = math.prod(x or 0 for x in after)
    zero = not all(before) or not all(after)
    if zero:
        parts = [v1 - v0] + [0] * (len(before) - 1)
    else:
        weight = v0 if v0 == v1 else (v1 - v0) / math.log(v1 / v0)
        parts = [weight * math.log(b / a) for a, b in zip(before, after, strict=True)]
    assert zero == expect["zero"]
    assert v1 - v0 == pytest.approx(expect["total"])
    assert parts == pytest.approx(expect["parts"], abs=0.005)
    assert sum(expect["parts"]) == pytest.approx(expect["total"], abs=0.01)


@cases("midpoint")
def test_midpoint(case: dict[str, Any]) -> None:
    groups, expect = case["groups"], case["expect"]
    n0, d0, n1, d1 = (sum(col) for col in zip(*groups.values(), strict=True))
    r0, r1 = n0 / d0, n1 / d1
    assert (r0, r1) == pytest.approx((expect["base"], expect["current"]))
    center = (r0 + r1) / 2
    total = 0.0
    for name, (a0, b0, a1, b1) in groups.items():
        x0 = a0 / b0 if b0 else (a1 / b1 if b1 else 0)
        x1 = a1 / b1 if b1 else x0
        w0, w1 = b0 / d0, b1 / d1
        mix = (w1 - w0) * ((x0 + x1) / 2 - center)
        rate = (x1 - x0) * (w0 + w1) / 2
        assert mix == pytest.approx(expect["groups"][name]["mix"], abs=1e-9)
        assert rate == pytest.approx(expect["groups"][name]["rate"], abs=1e-9)
        total += mix + rate
    assert r1 - r0 - total == pytest.approx(expect.get("unallocated", 0), abs=1e-9)


@cases("small_change")
def test_small_change(case: dict[str, Any]) -> None:
    base, cur = exact(case["base"]), exact(case["current"])
    size = abs(cur - base)
    if case["metric"] == "gmv":
        size = size / base if base else (Fraction(1) if cur else Fraction(0))
    assert (size < Fraction(SMALL[case["metric"]])) == case["small"]


@cases("share")
def test_share(case: dict[str, Any]) -> None:
    match case["method"]:
        case "gmv":
            share = case["object"] / case["total"]
        case "ratio":
            a0, b0, a1, b1 = case["object"]
            n0, d0, n1, d1 = case["scope"]
            share = (a1 / b1 - a0 / b0) * (b0 / d0 + b1 / d1) / 2 / (n1 / d1 - n0 / d0)
        case _:
            sign = 1 if case["direction"] == "up" else -1
            share = case["object"] / case["total"] if sign * case["total"] > 0 else None
    assert share == (None if case["expect"] is None else pytest.approx(case["expect"]))


def supported(case: dict[str, Any]) -> bool:
    cause, metric, direction, days = (case[k] for k in ("cause", "metric", "direction", "days"))
    f = {k: exact(v) for k, v in case["facts"].items()}
    if (metric, direction) not in ALLOWED[cause] or f["share"] < exact(0.3):
        return False
    match cause:
        case "stockout":
            return (
                f["zero_days"] >= min(2, days)
                and f["zero_days"] / days - f["base_zero_ratio"] >= exact(0.2)
                and f["units_change"] <= exact(-0.3)
            )
        case "ad_cut":
            return f["budget_change"] <= exact(-0.2) and f["visitors_change"] <= exact(-0.1)
        case "quality_issue":
            floor = min(8, max(4, math.ceil(Fraction(8 * days, 7))))
            moved = f["object_change"]
            worse = moved <= exact(-0.2) if metric == "gmv" else moved >= exact(0.05)
            return f["feedback"] >= floor and f["feedback"] >= 3 * f["base_feedback"] and worse
        case _:
            sign = 1 if direction == "up" else -1
            need = exact(0.15) if metric == "gmv" else exact(0.003)
            return (
                sign * (f["coverage"] - f["base_coverage"]) >= exact(0.25)
                and sign * f["object_change"] >= need
            )


@cases("evidence")
def test_evidence(case: dict[str, Any]) -> None:
    assert supported(case) == case["pass"]
