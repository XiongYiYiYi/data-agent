"""归因评测的出题、多数判定和汇总。"""

from typing import Any

from evals.attr_baseline import Answer, examples
from evals.attribution import (
    ORDER,
    SEEDS,
    TODAY,
    Case,
    _attempt,
    case_problem,
    close,
    describe,
    evaluate,
    grade_baseline,
    majority,
    make_cases,
    render,
    summarize,
)
from tests.simulator_support import gen


def cases(seed: int, index: int) -> list[Case]:
    return make_cases(
        seed,
        index,
        {
            "default": gen.plan_anomalies(seed, TODAY),
            "campaign": gen.plan_campaign(seed, TODAY),
        },
    )


def test_cases_follow_spec() -> None:
    every = [c for i, s in enumerate(SEEDS) for c in cases(s, i)]
    assert len({c.id for c in every}) == 25
    assert all(sum(c.truth == k for c in every) == 5 for k in ORDER)
    want = {
        "stockout": ({"product"}, {"gmv"}),
        "ad_cut": ({"channel"}, {"gmv"}),
        "quality_issue": ({"product"}, {"refund_rate"}),
        "campaign_change": ({"channel"}, {"gmv", "conversion_rate"}),
        "unknown": (set(), {"gmv", "conversion_rate"}),
    }
    for cause, (dims, metrics) in want.items():
        group = [c for c in every if c.truth == cause]
        assert all(set(c.filters) == dims for c in group)
        assert {c.metric for c in group} == metrics
    assert all(c.user in ("hq", c.region) for c in every)
    assert any(c.user != "hq" for c in every)


def test_case_problem() -> None:
    stock, *_, unknown = cases(11, 0)
    assert not case_problem(stock, {"small": False, "causes": ["stockout"], "problem": ""})
    assert case_problem(stock, {"small": False, "causes": [], "problem": ""})
    assert case_problem(unknown, {"small": False, "causes": ["ad_cut"], "problem": ""})
    assert case_problem(unknown, {"small": True, "causes": [], "problem": ""})


def play(case: Case, *votes: str | dict[str, Any]) -> dict[str, Any]:
    it = iter(votes)

    def once(_: Case) -> dict[str, Any]:
        v = next(it)
        return _attempt(cause=v, cost="0.01", seconds=2.0) if isinstance(v, str) else v

    return evaluate(case, once)


def test_majority() -> None:
    c = cases(11, 0)[0]
    r = play(c, "stockout", "stockout")
    assert r["passed"] and r["votes"] == 2 and len(r["attempts"]) == 2
    r = play(c, "stockout", "unknown", "stockout")
    assert r["passed"] and len(r["attempts"]) == 3
    r = play(c, "stockout", "unknown", "ad_cut")
    assert (r["verdict"], r["passed"]) == ("split", False)
    r = play(c, "stockout", _attempt(cause="stockout", hard="number"))
    assert (r["verdict"], r["passed"]) == ("number", False)
    assert majority([_attempt(cause="ad_cut")]) is None


def test_tolerance() -> None:
    assert close("gmv", 100100, 100000) and not close("gmv", 101000, 100000)
    assert close("refund_rate", 0.0412, 0.04123) and not close("refund_rate", 4.12, 0.0412)
    assert not close("gmv", None, 1.0)


class FakeOracle:
    def answer(self, scope: str, q: Any) -> list[dict[str, Any]]:
        return [{"gmv": 400 if q.days == 28 else 50}]


def test_grade_baseline() -> None:
    c = Case("x", 1, "default", "stockout", "gmv", "east", {}, "east")
    oracle: Any = FakeOracle()
    ok = grade_baseline(c, Answer("stockout", 100, 50), oracle)
    assert (ok["cause"], ok["hard"]) == ("stockout", None)
    assert grade_baseline(c, Answer("stockout", 400, 50), oracle)["hard"] == "number"
    assert grade_baseline(c, Answer(error="timeout"), oracle)["cause"] == "failed"
    leak = Answer("stockout", 100, 50, trace=[{"sql": "", "columns": ["r"], "rows": [["south"]]}])
    assert grade_baseline(c, leak, oracle)["hard"] == "leak"


def test_summary_and_report() -> None:
    rows = []
    for c in cases(11, 0):
        row = describe(c, {"causes": [], "small": False})
        row["system"] = play(c, c.truth, c.truth)
        guess = "unknown" if c.truth == "stockout" else c.truth
        row["baseline"] = play(c, guess, guess)
        rows.append(row)
    probe = Case("clean-01", 11, "clean", "unknown", "gmv", "east")
    clean = [describe(probe, {"causes": [], "small": False})]
    clean[0]["system"] = play(probe, "unknown", "unknown")
    clean[0]["baseline"] = play(probe, "ad_cut", "ad_cut")
    signal = {"rule": "product_gmv", "object": "口红"}
    detection = [
        {
            "seed": 11,
            "start": "a",
            "end": "b",
            "checked": 76,
            "events": [{"region": "east", "signals": [signal]}],
        }
    ]
    s = summarize(rows, clean, detection)
    assert (s["paired"]["win"], s["paired"]["both"], s["paired"]["p"]) == (1, 4, 1.0)
    base = s["sides"]["baseline"]["causes"]
    assert base["stockout"]["precision"]["cases"] == 0
    assert base["unknown"]["precision"]["passed"] == 1
    assert base["unknown"]["precision"]["cases"] == 2
    assert s["clean"]["sides"]["baseline"]["passed"] == 1
    assert s["clean"]["sides"]["system"]["passed"] == 0
    assert s["clean"]["detection"]["rate"]["cases"] == 4
    meta: dict[str, Any] = dict.fromkeys(
        ("start", "end", "model", "prompt", "baseline", "code", "suite"), "m"
    )
    meta |= {"workers": 4, "seeds": [11], "planned": 5}
    meta["limits"] = {"steps": 6, "seconds": 60, "cost": "0.1"}
    text = render(
        {"meta": meta, "summary": s, "cases": rows, "clean": clean, "detection": detection}
    )
    assert "本系统胜 1" in text and "McNemar" in text and "product_gmv 口红" in text


def test_examples_use_fixed_dates() -> None:
    for _, sql in examples(TODAY, "east"):
        assert "'2026-12-23'" in sql and "now()" not in sql
