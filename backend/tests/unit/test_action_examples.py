"""用独立的算术核对行动闭环规格里的手算例子。"""

import math
from datetime import date, timedelta
from fractions import Fraction
from typing import Any

from tests.action_examples import EXAMPLES, cases
from tests.attribution_examples import ROOT, days_between

DAYS = {"restock": 7, "adjust_budget": 7, "investigate_quality": 14}
MINIMUM = {"restock": 20, "adjust_budget": 500}


def test_examples_are_documented() -> None:
    spec = (ROOT / "docs" / "action-spec.md").read_text("utf-8")
    for name, items in EXAMPLES.items():
        ids = [c["id"] for c in items]
        assert len(ids) == len(set(ids)), name
        assert any(f"`{i}`" in spec for i in ids), name


@cases("actions")
def test_actions(case: dict[str, Any]) -> None:
    table = {
        "stockout": ("restock", "product", "units_sold"),
        "ad_cut": ("adjust_budget", "channel", "visitors"),
        "quality_issue": ("investigate_quality", "product", "refund_rate"),
    }
    if case["cause"] not in table:
        assert case["expect"] is None
        return
    action, obj, metric = table[case["cause"]]
    assert case["expect"] == {
        "action": action,
        "object": obj,
        "metric": metric,
        "days": DAYS[action],
    }


@cases("clock")
def test_clock(case: dict[str, Any]) -> None:
    days, used = case["days"], case["used"]
    got = "invalid" if not 1 <= days <= 14 else "exceeded" if used + days > 60 else "ok"
    assert got == case["expect"]


@cases("windows")
def test_windows(case: dict[str, Any]) -> None:
    n, day = timedelta(days=DAYS[case["action"]]), case["confirmed"]
    one = timedelta(days=1)
    assert case["expect"] == {
        "pre": [day - n, day - one],
        "post": [day, day + n - one],
        "due": day + n,
    }


@cases("dedupe")
def test_dedupe(case: dict[str, Any]) -> None:
    start, end = case["window"]
    status = case["existing"]
    first, last = date(2026, 12, 23), date(2026, 12, 29)
    if status in ("done", "archived"):
        last = date(2027, 1, 5)
    busy = status in ("pending", "doing", "checking")
    assert (busy or (start <= last and end >= first)) is case["expect"]


@cases("normal")
def test_normal(case: dict[str, Any]) -> None:
    onset = case["onset"]
    window = days_between(onset - timedelta(days=28), onset - timedelta(days=1))
    assert [window[0], window[-1]] == case["expect"]["window"]
    assert window[0] >= case["data_start"]
    value = {d: case["weekend"] if d.weekday() >= 5 else case["weekday"] for d in window}
    value.update(case.get("override", {}))
    for d in case.get("excluded", []):
        del value[d]
    normal = Fraction(0)
    for w in range(7):
        same = [v for d, v in value.items() if d.weekday() == w]
        normal += Fraction(sum(same), len(same)) * (case["days"] // 7)
    assert normal == Fraction(case["expect"]["normal"])
    assert math.ceil(normal * 4) == case["expect"]["restock"]


def effect(case: dict[str, Any]) -> dict[str, Any]:
    t, cs = case["treated"], case["controls"]
    if case["action"] == "investigate_quality":
        if min(t[2], t[3]) < 10:
            return {"verdict": "inconclusive", "reason": "small_sample"}
        if not cs:
            return {"verdict": "inconclusive", "reason": "no_control"}
        pooled = [
            sum(Fraction(c[i]) * c[i + 2] for c in cs) / sum(c[i + 2] for c in cs) for i in (0, 1)
        ]
        mine, theirs = Fraction(t[1]) - Fraction(t[0]), pooled[1] - pooled[0]
        ok = mine - theirs <= Fraction(-1, 10)
    else:
        if t[2] < MINIMUM[case["action"]]:
            return {"verdict": "inconclusive", "reason": "small_sample"}
        if t[0] == 0:
            return {"verdict": "inconclusive", "reason": "no_baseline"}
        if not cs:
            return {"verdict": "inconclusive", "reason": "no_control"}
        n, a, b = (sum(c[i] for c in cs) for i in range(3))
        mine, theirs = Fraction(t[2] - t[1], t[0]), Fraction(b - a, n)
        ok = mine - theirs >= Fraction(3, 10)
    verdict = "effective" if ok else "ineffective"
    return {"treated": mine, "control": theirs, "net": mine - theirs, "verdict": verdict}


@cases("effects")
def test_effects(case: dict[str, Any]) -> None:
    expect = {
        k: v if k in ("verdict", "reason") else Fraction(v) for k, v in case["expect"].items()
    }
    assert effect(case) == expect


@cases("controls")
def test_controls(case: dict[str, Any]) -> None:
    def trend(pair: list[int]) -> Fraction:
        return Fraction(pair[1], pair[0]) - 1

    gaps = {
        k: abs(trend(v) - trend(case["treated"]))
        for k, v in case["candidates"].items()
        if k not in case["intervened"]
    }
    kept = sorted((g, k) for k, g in gaps.items() if g <= Fraction(1, 5))
    assert [k for _, k in kept[:3]] == case["expect"]


@cases("scores")
def test_scores(case: dict[str, Any]) -> None:
    rows = case["cases"]
    good = [r for r in rows if r[0] in ("effective", "delayed")]
    bad = [r for r in rows if r[0] in ("ineffective", "rebound")]

    def rate(group: list[Any], verdict: str) -> list[int]:
        return [sum(n for _, v, n in group if v == verdict), sum(n for *_, n in group)]

    assert case["expect"] == {
        "false_positive": rate(bad, "effective"),
        "miss": rate(good, "ineffective"),
        "inconclusive": rate(rows, "inconclusive"),
    }
