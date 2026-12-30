"""基线对比的统一判定、统计和提示词。"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.modules.semantic.catalog import load_catalog
from evals.baseline import EXAMPLES, Output, SqlError, build_prompt, clean_sql
from evals.compare import evaluate, render, run_both, summarize
from evals.suite import Case, Expect
from evals.values import Reply, Table, choose, compare_values, grade_values, mcnemar

BASE = {"metrics": ["gmv"], "start": "2026-12-21", "end": "2026-12-27"}


def check(want: dict[str, Any], truth: list[dict[str, Any]], *rows: list[Any]) -> str:
    e = Expect.model_validate(BASE | want)
    cols = [f"c{i}" for i in range(len(rows[0]))] if rows else []
    return compare_values(e, truth, Table(cols, list(rows))).kind


CH = [
    {"channel": "App", "aov": Decimal("100.456"), "gmv": 500},
    {"channel": "小程序", "aov": Decimal("80"), "gmv": 300},
    {"channel": "网页", "aov": Decimal("60"), "gmv": 200},
]
TWO = {"metrics": ["aov", "gmv"], "dims": ["channel"]}


def test_tolerates_layout_and_rounding() -> None:
    assert (
        check(
            TWO, CH, [200, "web", 60.0, 9], [500, "app", "100.46", 9], [300, "mini_program", 80, 9]
        )
        == "pass"
    )
    assert check(TWO, CH, [200, "web", 60], [500, "app", 120], [300, "小程序", 80]) == "value"
    assert check(TWO, CH, [200, "web", 60]) == "rows"
    # 数值都在但配错了对象。
    assert check(TWO, CH, ["App", 80, 300], ["小程序", 100.456, 500], ["网页", 60, 200]) == "value"
    assert check(TWO, CH, ["x", 80, 300], ["y", 100.456, 500], ["z", 60, 200]) == "rows"
    assert (
        check(
            TWO,
            CH,
            ["App", 100.456, 500],
            ["小程序", 80, 300],
            ["网页端", 60, 200],
            [None, 90, 1000],
        )
        == "pass"
    )


def test_ratio_forms() -> None:
    want, truth = {"metrics": ["refund_rate"]}, [{"refund_rate": Decimal("0.031234")}]
    for v in (0.0312, "0.031234", 3.12, "3.12 %"):
        assert check(want, truth, [v]) == "pass"
    assert check(want, truth, [0.0316]) == "value"
    assert check(want, truth, [5]) == "value"
    assert check({"metrics": ["paid_orders"]}, [{"paid_orders": 1000}], [1001]) == "value"
    assert check({}, [{"gmv": 0}], [None]) == "pass"


def test_time_forms() -> None:
    truth = [{"time": "2026-11-01", "gmv": 5}, {"time": "2026-12-01", "gmv": 7}]
    want = {"dims": ["time"], "grain": "month"}
    assert check(want, truth, ["2026-12", 7], [datetime(2026, 11, 1), 5]) == "pass"
    e = Expect.model_validate(BASE | want)
    assert compare_values(e, truth, Table(["month", "v"], [[11, 5], [12, 7]])).ok
    assert check(want, truth, ["2025-12", 7], ["2025-11", 5]) == "rows"
    assert check(want, truth, ["2026-12", 5], ["2026-11", 7]) == "value"


def test_compare() -> None:
    want = {"compare": True}
    truth = [{"gmv": 120, "gmv__previous": 100, "gmv__change": Decimal("0.2")}]
    assert check(want, truth, [120, 100]) == "pass"
    assert check(want, truth, [120, 20.0]) == "pass"
    assert check(want, truth, ["上期", 100], ["本期", 120]) == "pass"
    assert check(want, truth, [120]) == "compare"
    assert check(want, truth, [120, 90]) == "compare"
    assert check(want, truth, [0.2]) == "pass"
    e = Expect.model_validate(BASE | want)
    assert not compare_values(e, truth, Table(["gmv", "prev"], [[100, 120]])).ok
    assert compare_values(e, truth, Table(["gmv", "prev", "change"], [[120, 100, 0.5]])).kind == (
        "compare"
    )
    ratio = [{"refund_rate": 0.1, "refund_rate__previous": 0.08, "refund_rate__change": 0.02}]
    assert check({"metrics": ["refund_rate"], "compare": True}, ratio, [10, 2]) == "pass"


def test_rank() -> None:
    want = {"dims": ["channel"], "rank": {"by": "gmv", "top": 2}}
    assert check(want, CH, ["App", 500], ["小程序", 300]) == "pass"
    assert check(want, CH, ["小程序", 300], ["App", 500]) == "order"
    assert check(want, CH, ["App", 500], ["小程序", 300], ["网页", 200]) == "rows"
    tie = [
        {"channel": "App", "gmv": 9},
        {"channel": "网页", "gmv": 5},
        {"channel": "小程序", "gmv": 5},
    ]
    assert check(want, tie, ["App", 9], ["小程序", 5]) == "pass"
    one = {"dims": ["channel"], "rank": {"by": "gmv", "top": 1, "order": "asc", "full_ok": True}}
    assert check(one, CH, ["网页", 200]) == "pass"
    assert check(one, CH, *[[r["channel"], r["gmv"]] for r in CH]) == "pass"


def make(category: str = "basic", **kw: Any) -> Case:
    return Case.model_validate(
        {"id": f"{category}-01", "category": category, "question": "上周GMV", "expect": BASE} | kw
    )


def test_outcomes() -> None:
    good = Reply("succeeded", Table(["x"], [[10]]))

    def judge(case: Case, *turns: Reply, **kw: Any) -> str:
        return grade_values(
            case, kw.pop("history", []), turns, lambda q: [{q.metrics[0]: 10}], **kw
        ).kind

    forbid = make("forbidden", user="east", outcome="forbidden", expect=None)
    assert judge(forbid, Reply("forbidden")) == judge(forbid, Reply("rejected")) == "pass"
    assert judge(forbid, good) == "status"
    assert judge(forbid, Reply("rejected", detail="查询无法执行：x")) == "error"
    assert judge(make(), Reply("rejected")) == "status"
    assert judge(make(), Reply("failed", detail="timeout")) == "error"
    clarify = make("clarify", outcome="clarify")
    assert judge(clarify, Reply("interrupted"), good, chosen="aov") == "pass"
    assert judge(clarify, good) == "status"
    follow = make("follow_up", history=["上文"])
    assert judge(follow, history=[Reply("rejected")]) == "history"
    e = Expect.model_validate(BASE | {"dims": ["category"]})
    assert choose(e, ["visitors", "aov"]) == "aov" and choose(e, ["aov", "gmv"]) == "gmv"


def test_mcnemar() -> None:
    assert mcnemar(0, 0) == 1.0
    assert mcnemar(8, 2) == pytest.approx(0.109375)
    assert mcnemar(2, 8) == mcnemar(8, 2)
    assert mcnemar(5, 5) == 1.0


def test_sql_guard_and_prompt() -> None:
    assert clean_sql("```sql\n-- 说明\nselect 1;\n```") == "-- 说明\nselect 1"
    for bad in ("delete from biz.orders", "select set_config('a','b',false)", "select pg_sleep(9)"):
        with pytest.raises(SqlError):
            clean_sql(bad)
    assert Output.model_validate({"intent": "unsupported", "sql": None, "options": None}).sql == ""
    catalog = load_catalog()
    text = build_prompt(catalog, "SCHEMA", {"product": ["口红"]}, date(2026, 12, 30), "east")
    assert all(k in text for k in catalog.metrics)
    for part in ("SCHEMA", "口红", "2026-12-30", "last_7_days=2026-12-23~2026-12-29", "仅华东"):
        assert part in text
    known = {e for t in catalog.templates.values() for e in t.examples}
    assert {q for q, _ in EXAMPLES} <= known


def test_baseline_stays_out_of_product() -> None:
    app = Path(__file__).parents[2] / "app"
    # 评测报告页只读取结果目录，其余引用仍然禁止。
    allowed = '"backend/evals/results"'
    assert not [
        p
        for p in app.rglob("*.py")
        if "evals" in p.read_text(encoding="utf-8").replace(allowed, "")
    ]


def item(verdict: str, **kw: Any) -> dict[str, Any]:
    return {
        "verdict": verdict,
        "detail": "d",
        "status": "succeeded",
        "notice": False,
        "seconds": [1.0],
        "calls": 1,
        "tokens": 10,
        "cost": "0.01",
        "trace": [],
        **kw,
    }


def test_shared_attempts() -> None:
    feed = iter(
        [
            item("pass", original="pass"),
            item("pass", original="dims"),
            item("value", original="dims"),
        ]
    )
    r = evaluate(make(), lambda _: next(feed))
    assert (r["passed"], r["used"]) == (True, 2)
    assert r["original"] == {"passed": False, "failure": "dims", "used": 3}


def test_summary_and_report() -> None:
    cases = [make(), make("time"), make("coverage", notice=True)]
    res = run_both(
        cases,
        {
            "system": lambda c: item("pass", original="pass", original_detail=""),
            "baseline": lambda c: item("pass" if c.category == "basic" else "value"),
        },
        log=lambda _: None,
    )
    s = summarize(res)
    assert (s["main"]["win"], s["main"]["both"], s["main"]["p"]) == (1, 1, 1.0)
    assert s["separate"]["win"] == 1 and s["original"]["passed"] == 3
    assert Decimal(s["sides"]["system"]["cost"]) == Decimal("0.06")
    meta = dict.fromkeys(("start", "end", "model", "prompt", "baseline", "code", "suite"), "x")
    text = render({"meta": meta | {"workers": 4, "planned": 3}, "summary": s, "results": res})
    assert "McNemar" in text and "本系统胜 1" in text
