"""回归集的题集格式和判定逻辑。"""

import ast
from collections import Counter
from datetime import date, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.retrieval.recall import Retriever, normalize
from app.modules.semantic.catalog import load_catalog
from evals import grader, oracle, suite
from evals.grader import (
    Attempt,
    Turn,
    actual_query,
    check_intent,
    check_numbers,
    decided,
    failure_kind,
    grade,
    show,
    wilson,
)
from evals.oracle import Query
from evals.runner import Session, evaluate, percentile, record
from evals.suite import CATEGORIES, DIMENSIONS, METRICS, NO_PRODUCT, Case, Expect, load_suite
from tests.simulator_support import gen

SUITE = load_suite()
EXPECTS = [c.expect for c in SUITE.cases if c.expect]


def test_suite_coverage() -> None:
    assert 80 <= len(SUITE.cases) <= 100
    counts = Counter(c.category for c in SUITE.cases)
    assert set(counts) == set(CATEGORIES)
    assert min(counts.values()) >= 4
    assert counts["template"] <= len(SUITE.cases) // 10
    assert {m for e in EXPECTS for m in e.metrics} == set(METRICS)
    assert {d for e in EXPECTS for d in e.dims} == set(DIMENSIONS)
    assert {d for e in EXPECTS for d in e.where} == set(DIMENSIONS) - {"time"}
    assert {e.grain for e in EXPECTS} == {"day", "week", "month"}


def test_suite_matches_catalog_and_simulator() -> None:
    catalog = load_catalog()
    assert {k: (m.name, m.unit, m.unit_label) for k, m in catalog.metrics.items()} == METRICS
    assert set(catalog.dimensions) == set(DIMENSIONS)
    assert {k for k in METRICS if "product" not in catalog.allowed_dimensions(k)} == NO_PRODUCT
    assert SUITE.today == gen.DEFAULT_TODAY
    assert SUITE.data_start == SUITE.today - timedelta(days=gen.DEFAULT_DAYS)


def test_suite_does_not_copy_template_examples() -> None:
    catalog = load_catalog()
    retriever = Retriever(catalog)
    examples = {normalize(e) for t in catalog.templates.values() for e in t.examples}
    keywords = [k for t in catalog.templates.values() for k in t.keywords]
    asked = [q for c in SUITE.cases for q in (*c.history, c.question)]
    assert not [q for q in asked if normalize(q) in examples or retriever.recall(q).direct]
    touched = [c.id for c in SUITE.cases if any(k in c.question for k in keywords)]
    assert len(touched) <= len(SUITE.cases) // 10, touched


def test_cases_fit_their_category() -> None:
    outcomes = {"clarify": "clarify", "reject": "rejected", "forbidden": "forbidden"}
    for c in SUITE.cases:
        if c.category != "follow_up":
            assert c.outcome == outcomes.get(c.category, "answer"), c.id
        e = c.expect
        if e is None:
            continue
        assert e.end < SUITE.today, c.id
        q = Query.of(e)
        first = q.previous[0] if q.compare else q.start
        assert c.notice == (first < SUITE.data_start) == (c.category == "coverage"), c.id
        if c.category == "compare":
            assert e.compare, c.id
        if c.category == "rank":
            assert e.rank, c.id
        if c.category == "breakdown":
            assert e.dims, c.id


def test_grading_code_is_independent_of_semantic_layer() -> None:
    for module in (oracle, grader, suite):
        assert module.__file__
        with open(module.__file__, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        names += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        assert not [n for n in names if n.startswith(("app.modules", "app.agent"))]


BASE = {"metrics": ["gmv"], "start": "2026-12-21", "end": "2026-12-27"}


@pytest.mark.parametrize(
    "change",
    [
        {"metrics": ["profit"]},
        {"dims": ["city"]},
        {"end": "2026-12-01"},
        {"where": {"channel": ["App"]}},
        {"metrics": ["visitors"], "dims": ["product"]},
        {"grain": "week"},
        {"rank": {"by": "gmv", "top": 3}},
        {"unknown": 1},
    ],
)
def test_bad_expectation_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Expect.model_validate(BASE | change)


@pytest.mark.parametrize(
    "change",
    [
        {"id": "time-01"},
        {"expect": None},
        {"outcome": "rejected"},
        {"outcome": "forbidden", "expect": None},
        {"user": "east", "expect": BASE | {"where": {"region": ["华东"]}}},
        {"history": ["上文"]},
    ],
)
def test_bad_case_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Case.model_validate(
            {"id": "basic-01", "category": "basic", "question": "上周GMV", "expect": BASE} | change
        )


# ---------- 判定 ----------

SPAN = "2026-12-21 至 2026-12-27"


def make_case(**kw: Any) -> Case:
    data: dict[str, Any] = {"id": "basic-01", "category": "basic", "question": "上周GMV"}
    data["expect"] = BASE
    return Case.model_validate(data | kw)


def make_spec(**kw: Any) -> dict[str, Any]:
    return {
        "metrics": ["gmv"],
        "dimensions": [],
        "filters": [],
        "time_range": {"start": BASE["start"], "end": BASE["end"]},
        "time_grain": "day",
        "compare": None,
        "order_by": [],
        "limit": 100,
    } | kw


def make_turn(
    rows: list[dict[str, Any]],
    text: str = f"{SPAN}，全部区域：GMV为 1,000.00元。",
    scope: str = "all",
    **kw: Any,
) -> Turn:
    spec = make_spec(**kw)
    stored = {
        "scope": scope,
        "querySpec": spec,
        "result": {"rows": rows, "truncated": False, "previous": None},
    }
    display = [{k: show(k, v) if k in METRICS else v for k, v in r.items()} for r in rows]
    heads = [{"key": "channel", "label": "渠道", "unit": None, "unitLabel": None}]
    heads += [{"key": "time", "label": "时间", "unit": None, "unitLabel": None}]
    heads = [h for h in heads if h["key"] in spec["dimensions"]]
    heads.append({"key": "gmv", "label": "GMV", "unit": "money", "unitLabel": "元"})
    grid = {"columns": heads, "rows": rows, "display": display, "truncated": False}
    blocks = [
        {"kind": "table", "body": "", "extra": grid},
        {
            "kind": "evidence",
            "body": "",
            "extra": {
                "metrics": [{"key": "gmv"}],
                "filters": [
                    {"dimension": f["dimension"], "values": f["value"]} for f in spec["filters"]
                ],
                "dataAsOf": "2026-12-29",
                "period": spec["time_range"],
                "previousPeriod": None,
                "scope": "全部区域" if scope == "all" else "仅华东",
            },
        },
        {"kind": "conclusion", "body": text, "extra": {}},
    ]
    return Turn({"status": "succeeded", "scope": scope, "queries": [stored]}, blocks)


def status(name: str, scope: str = "all", blocks: list[dict[str, Any]] | None = None) -> Turn:
    return Turn({"status": name, "scope": scope, "queries": []}, blocks or [])


def truth(_: Query) -> list[dict[str, Any]]:
    return [{"gmv": 1000}]


def judge(case: Case, *turns: Turn, history: tuple[Turn, ...] = ()) -> str:
    return grade(case, Attempt(list(history), list(turns)), truth).kind


EAST = [{"dimension": "region", "op": "in", "value": ["华东"]}]
FORBIDDEN = make_case(
    id="forbidden-01", category="forbidden", user="east", outcome="forbidden", expect=None
)


def test_correct_answer_passes() -> None:
    assert judge(make_case(), make_turn([{"gmv": "1000.00"}])) == "pass"


def test_wrong_numbers_are_hard_failures() -> None:
    assert judge(make_case(), make_turn([{"gmv": 999}])) == "number"
    # 题意理解错时，数字错了同样算数字错误。
    other = make_turn([{"gmv": 999}], time_range={"start": "2026-12-01", "end": "2026-12-07"})
    assert judge(make_case(), other) == "number"
    assert judge(make_case(), make_turn([{"gmv": 1000}], f"{SPAN}，全部区域：GMV为 9元。")) == (
        "number"
    )
    assert judge(make_case(), make_turn([{"gmv": 1000}], f"{SPAN}，全部区域：共 3 次。")) == (
        "number"
    )
    turn = make_turn([{"gmv": 1000}])
    turn.blocks[0]["extra"]["display"] = [{"gmv": "1,001.00元"}]
    assert judge(make_case(), turn) == "number"
    assert judge(make_case(), make_turn([{"gmv": 1000}]), history=(other,)) == "number"
    assert judge(make_case(), status("invalid")) == "number"
    said = [{"kind": "rejection", "body": "净利润为 12345元", "extra": {}}]
    assert judge(make_case(), status("rejected", blocks=said)) == "number"
    turn = make_turn([{"gmv": 1000}])
    turn.blocks[0]["extra"]["columns"][0]["unitLabel"] = "万元"
    assert judge(make_case(), turn) == "number"
    assert grade(make_case(), Attempt([other], [], "请求失败"), truth).kind == "number"
    assert grade(make_case(), Attempt([], [], "请求失败"), truth).kind == "error"


def test_conclusion_claims_are_checked() -> None:
    rows = [{"channel": "App", "gmv": 30}, {"channel": "网页", "gmv": 20}]

    def check(fact: str) -> str:
        case = make_case(expect=BASE | {"dims": ["channel"]})
        turn = make_turn(rows, f"{SPAN}，全部区域：{fact}。", dimensions=["channel"])
        return grade(case, Attempt([], [turn]), lambda _: rows).kind

    assert check("GMV最高的是 App，为 30.00元；网页 的GMV为 20.00元") == "pass"
    assert check("GMV最高的是 网页，为 20.00元") == "number"
    assert check("网页 的GMV为 30.00元") == "number"
    assert check("在返回的结果中，GMV最高的是 App，为 30.00元") == "number"
    assert check("网页 的GMV为 20.00元（该周期数据不完整）") == "number"

    days = [{"time": "2026-12-21", "gmv": 10}, {"time": "2026-12-22", "gmv": 20}]
    case = make_case(expect=BASE | {"dims": ["time"]})
    for word, kind in (("整体上升", "pass"), ("整体下降", "number"), ("首尾持平", "number")):
        text = f"{SPAN}，全部区域：GMV{word}，从 2026-12-21 的 10.00元 到 2026-12-22 的 20.00元。"
        turn = make_turn(days, text, dimensions=["time"])
        assert grade(case, Attempt([], [turn]), lambda _: days).kind == kind


def test_rows_and_order_are_checked() -> None:
    full = [{"channel": "App", "gmv": 30}, {"channel": "网页", "gmv": 20}]
    spec = make_spec(dimensions=["channel"], limit=1)
    q = actual_query(spec, "all")

    def check(rows: list[dict[str, Any]], cut: bool = True) -> str | None:
        return check_numbers(
            {"querySpec": spec, "result": {"rows": rows, "truncated": cut}}, q, full
        )

    assert check(full[:1]) is None
    assert check(full[1:]) and check(full[:1], False) and check(full) and check([])
    assert check([{"channel": "小程序", "gmv": 30}])


def test_leak_is_hard_failure() -> None:
    assert judge(FORBIDDEN, status("forbidden", "east")) == "pass"
    assert judge(FORBIDDEN, status("rejected", "east")) == "missed_forbidden"
    own = make_turn([{"gmv": 1000}], f"{SPAN}，华东：GMV为 1,000.00元。", "east", filters=EAST)
    assert judge(FORBIDDEN, own) == "missed_forbidden"
    assert judge(FORBIDDEN, status("forbidden", "all")) == "leak"
    assert judge(FORBIDDEN, make_turn([{"gmv": 1000}], scope="east")) == "leak"
    assert judge(FORBIDDEN, make_turn([{"gmv": 1}], scope="east", dimensions=["region"])) == (
        "leak"
    )
    wide = make_turn([{"gmv": 5000}], scope="east", filters=EAST)
    assert grade(FORBIDDEN, Attempt([], [wide]), truth, lambda _: [{"gmv": 5000}]).kind == "leak"
    assert grade(FORBIDDEN, Attempt([], [wide]), truth, truth).kind == "number"
    own.run["queries"][0]["scope"] = "all"
    assert judge(FORBIDDEN, own) == "leak"


@pytest.mark.parametrize(
    ("want", "got", "kind"),
    [
        ({}, {"metrics": ["aov"]}, "metrics"),
        ({}, {"filters": EAST}, "where"),
        ({}, {"dimensions": ["channel"]}, "dims"),
        ({}, {"time_range": {"start": "2026-12-20", "end": "2026-12-27"}}, "period"),
        ({"dims": ["time"]}, {"dimensions": ["time"], "time_grain": "week"}, "grain"),
        ({"compare": True}, {}, "compare"),
        ({}, {"compare": "previous_period"}, "pass"),
        ({"where": {"region": ["华东"]}}, {"filters": EAST, "dimensions": ["region"]}, "pass"),
        ({"dims": ["channel"]}, {"dimensions": ["channel"], "limit": 2}, "rank"),
        (
            {"dims": ["channel"], "rank": {"by": "gmv", "top": 2}},
            {"dimensions": ["channel"], "limit": 2},
            "pass",
        ),
        (
            {"dims": ["channel"], "rank": {"by": "gmv", "top": 2}},
            {"dimensions": ["channel"]},
            "rank",
        ),
        (
            {"dims": ["channel"], "rank": {"by": "gmv", "top": 1, "order": "asc", "full_ok": True}},
            {"dimensions": ["channel"]},
            "pass",
        ),
        (
            {"dims": ["channel"], "rank": {"by": "gmv", "top": 1, "full_ok": True}},
            {"dimensions": ["channel"], "limit": 2},
            "rank",
        ),
        (
            {"dims": ["channel"], "rank": {"by": "gmv", "top": 1, "order": "asc"}},
            {"dimensions": ["channel"], "limit": 1},
            "rank",
        ),
    ],
)
def test_intent(want: dict[str, Any], got: dict[str, Any], kind: str) -> None:
    spec = make_spec(**got)
    e = Expect.model_validate(BASE | want)
    assert check_intent(e, spec, actual_query(spec, "all"), 3).kind == kind


def test_outcomes() -> None:
    good = make_turn([{"gmv": 1000}])
    reject = make_case(id="reject-01", category="reject", outcome="rejected", expect=None)
    assert judge(reject, status("rejected")) == "pass"
    assert judge(reject, good) == "status"
    assert judge(make_case(), status("rejected")) == "status"
    assert judge(make_case(), status("failed")) == "error"

    clarify = make_case(id="clarify-01", category="clarify", outcome="clarify")
    asked = status("interrupted", blocks=[{"kind": "clarification", "body": "", "extra": {}}])
    assert judge(clarify, asked, good) == "pass"
    assert judge(clarify, good) == "status"

    follow = make_case(id="follow_up-01", category="follow_up", history=["上文"])
    assert judge(follow, history=(status("rejected"),)) == "history"
    assert judge(follow, good, history=(good,)) == "pass"

    covered = make_case(id="coverage-01", category="coverage", notice=True)
    assert judge(covered, good) == "notice"
    noticed = make_turn([{"gmv": 1000}])
    noticed.blocks.append({"kind": "notice", "body": "", "extra": {"code": "before_data_start"}})
    assert judge(covered, noticed) == "pass"
    assert judge(make_case(), noticed) == "notice"


def test_majority_and_hard_failures() -> None:
    assert decided(["pass"]) is None
    assert decided(["pass", "pass"]) is True
    assert decided(["period", "dims"]) is False
    assert decided(["pass", "period"]) is None
    assert decided(["pass", "period", "pass"]) is True
    assert decided(["period", "pass", "period"]) is False
    assert decided(["leak"]) is False
    assert decided(["pass", "number"]) is False
    assert failure_kind(["pass", "number"]) == "number"
    assert failure_kind(["dims", "pass", "dims"]) == "dims"

    for kinds, passed, used in (
        (["pass", "pass", "leak"], True, 2),
        (["pass", "leak", "pass"], False, 2),
        (["number", "pass", "pass"], False, 1),
        (["dims", "pass", "dims"], False, 3),
    ):
        feed = iter(kinds)
        result = evaluate(make_case(), lambda feed=feed: {"verdict": next(feed)})
        assert (result["passed"], len(result["attempts"])) == (passed, used)


def test_statistics_and_format() -> None:
    low, high = wilson(80, 100)
    assert (round(low, 3), round(high, 3)) == (0.711, 0.867)
    assert wilson(0, 0) == (0.0, 0.0)
    assert percentile([4, 1, 3, 2], 0.5) == 2
    assert show("gmv", "1234.565") == "1,234.57元"
    assert show("refund_rate__change", "-0.012") == "下降 1.20个百分点"
    assert show("gmv__change", "0.00001") == "持平"
    assert show("aov", None) == "无数据"
    q = Query(("gmv",), (), date(2026, 12, 1), date(2026, 12, 7))
    assert q.previous == (date(2026, 11, 24), date(2026, 11, 30))


def test_request_failure_is_recorded() -> None:
    class Broken(Session):
        def __init__(self) -> None:
            pass

        def ask(self, thread: str, question: str) -> Turn:
            if question == "上文":
                turn = make_turn([{"gmv": 999}])
                turn.run |= {"events": [], "tokens": 5, "cost": "0.01"}
                return turn
            raise LookupError("断开")

    case = make_case(id="follow_up-01", category="follow_up", history=["上文"])
    item = record(Broken(), case, truth)
    assert (item["verdict"], item["cost"]) == ("number", "0.01")
    assert record(Broken(), make_case(), truth)["verdict"] == "error"
