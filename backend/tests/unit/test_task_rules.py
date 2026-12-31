"""行动任务的固定规则。"""

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest

from app.modules.actions.plan import PlanError, candidates
from app.modules.actions.rules import (
    BY_ACTION,
    Span,
    conflicts,
    feedback_onset,
    latest_cut,
    normal_baseline,
    restock_quantity,
    rule_for,
    stockout_onset,
    windows,
)
from tests.action_examples import cases
from tests.attribution_examples import days_between

D = date(2026, 12, 23)
WEEK = Span(D, D + timedelta(days=6))


def back(n: int) -> date:
    return D - timedelta(days=n)


@cases("actions")
def test_mapping(case: dict[str, Any]) -> None:
    rule = rule_for(case["cause"])
    got = rule and {
        "action": rule.action,
        "object": rule.object_type,
        "metric": rule.metric,
        "days": rule.days,
    }
    assert got == case["expect"]


@cases("windows")
def test_windows(case: dict[str, Any]) -> None:
    w = windows(case["confirmed"], BY_ACTION[case["action"]].days)
    assert {
        "pre": [w.pre.start, w.pre.end],
        "post": [w.post.start, w.post.end],
        "due": w.due,
    } == case["expect"]


@cases("dedupe")
def test_dedupe(case: dict[str, Any]) -> None:
    confirmed = case["existing"] in ("doing", "checking", "done", "archived")
    end = windows(date(2026, 12, 30), 7).post.end if confirmed else None
    assert conflicts(case["existing"], WEEK, end, Span(*case["window"])) is case["expect"]


@cases("normal")
def test_normal(case: dict[str, Any]) -> None:
    base = normal_baseline(
        case["onset"], case["days"], case["data_start"], case.get("excluded", [])
    )
    assert [base.window_start, base.window_end] == case["expect"]["window"]
    series = {
        d: Decimal(case["weekend"] if d.weekday() >= 5 else case["weekday"])
        for d in days_between(base.window_start, base.window_end)
    }
    series.update({d: Decimal(v) for d, v in case.get("override", {}).items()})
    normal = base.exact(series)
    assert normal == Fraction(case["expect"]["normal"])
    assert restock_quantity(normal) == case["expect"]["restock"]


def test_onset() -> None:
    assert stockout_onset({back(10), back(2), back(1), D, back(-1)}, WEEK) == back(2)
    assert stockout_onset({back(-3)}, WEEK) == back(-3)
    assert stockout_onset({back(i) for i in range(100)}, WEEK) == back(60)

    f = Fraction
    changes = [
        (back(50), f(100)),
        (back(20), f(60)),
        (back(10), f(80)),
        (back(-2), f(30)),
        (back(-9), f(10)),
    ]
    cut = latest_cut(changes, WEEK.end)
    assert cut and (cut.day, cut.before, cut.after) == (back(-2), 80, 30)
    assert latest_cut(changes[:1], WEEK.end) is None

    counts = {back(-i): 4 for i in range(-7, 7)} | {back(10): 2, back(12): 3}
    assert feedback_onset(counts, WEEK) == back(7)
    assert feedback_onset({D: 6, back(1): 3}, WEEK) == D


def evidence(ref: str, region: str, **scope: str) -> dict[str, Any]:
    return {
        "id": ref,
        "cause": "ad_cut",
        "passed": True,
        "scope": {"region": region, **scope},
        "text": ref,
    }


def test_candidates() -> None:
    detail = {
        "status": "ok",
        "cause": "ad_cut",
        "period": {"start": "2026-12-23", "end": "2026-12-29"},
        "cited": ["e2", "e1", "e3", "e4"],
        "evidence": [
            evidence("e1", "华东", channel="App"),
            evidence("e2", "华南", channel="小程序"),
            evidence("e3", "华东", channel="App"),
            {**evidence("e4", "华北", channel="App"), "passed": False},
            evidence("e5", "西南", channel="App"),
        ],
    }
    found = candidates(detail)
    assert [(c.evidence_id, c.region_id, c.object_id) for c in found] == [
        ("e2", "south", "mini_program"),
        ("e1", "east", "app"),
    ]
    assert [c.evidence_id for c in candidates(detail, "east")] == ["e1"]
    for bad in (
        {},
        {**detail, "status": "invalid"},
        {**detail, "cause": "campaign_change"},
        {**detail, "cited": []},
    ):
        with pytest.raises(PlanError):
            candidates(bad)
