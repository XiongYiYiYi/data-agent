"""回归集的离线检查：独立 SQL 可执行，运行器能用假模型走通。"""

import re
from collections.abc import Iterator, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.core.model import ChatMessage
from app.infra.db import READ_ROLES, create_read_engines
from app.infra.model import FakeChatModel
from app.infra.settings import Settings
from app.main import create_application
from app.modules.report.answer import basis, coverage_notices, table
from app.modules.report.facts import build_facts, compose
from app.modules.runtime.runlog import to_json
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.compiler import Scope
from app.modules.semantic.service import SemanticService
from evals.grader import Turn, actual_query, check_delivery, check_numbers
from evals.oracle import Oracle, Query, open_oracle
from evals.runner import render, run_suite, summarize
from evals.suite import METRICS, REGIONS, Case, Expect, load_suite
from tests.db_support import plain, temp_database
from tests.integration.test_semantic_query import CLOCK, FIXTURE
from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration
SUITE = load_suite()


def spec_of(e: Expect) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "metrics": e.metrics,
        "dimensions": e.dims,
        "filters": [{"dimension": d, "op": "in", "value": v} for d, v in e.where.items()],
        "time_range": {"start": str(e.start), "end": str(e.end)},
        "time_grain": e.grain,
    }
    if e.compare:
        spec["compare"] = "previous_period"
    if e.rank:
        spec["order_by"] = [{"field": e.rank.by, "direction": e.rank.order}]
        spec["limit"] = e.rank.top
    return spec


@pytest.fixture(scope="module")
def small() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            conn.execute(FIXTURE.encode())
        yield url


@pytest.fixture(scope="module")
def simulated() -> Iterator[str]:
    with temp_database() as url:
        with psycopg.connect(plain(url)) as conn:
            loader.load(conn, gen.generate(scale=0.2))
        yield url


@pytest.fixture()
def oracle(simulated: str) -> Iterator[Oracle]:
    with open_oracle(Settings(database_url=simulated)) as o:
        yield o


def test_oracle_matches_hand_computed(small: str) -> None:
    a, b = date(2026, 12, 28), date(2026, 12, 29)
    with open_oracle(Settings(database_url=small)) as o:
        (row,) = o.answer("all", Query(tuple(METRICS), (), a, b))
        assert [row[m] for m in ("gmv", "paid_orders", "units_sold", "visitors")] == [
            700,
            3,
            5,
            150,
        ]
        assert round(row["aov"], 2) == Decimal("233.33")
        assert (row["conversion_rate"], row["refund_amount"], row["refund_rate"]) == (
            Decimal("0.02"),
            105,
            Decimal("0.15"),
        )
        assert (row["ad_spend"], row["ad_roi"]) == (140, 5)

        (row,) = o.answer("all", Query(("gmv",), (), a, b, compare=True))
        assert (row["gmv__previous"], row["gmv__change"]) == (400, Decimal("0.75"))
        rows = o.answer("all", Query(("gmv",), ("channel",), a, b, {"region": ["华东"]}))
        assert {r["channel"]: r["gmv"] for r in rows} == {"App": 400, "网页": 50}
        rows = o.answer("east", Query(("paid_orders", "refund_rate"), ("category",), a, b))
        got = {r["category"]: (r["paid_orders"], r["refund_rate"]) for r in rows}
        assert got["家电"][0] == 1 and round(got["家电"][1], 4) == Decimal("0.2333")
        assert got["服饰"] == (2, 0) and got["美妆"] == (0, None)


def test_oracle_uses_same_identity(oracle: Oracle) -> None:
    for scope, role in READ_ROLES.items():
        assert oracle.fetch(scope, "SELECT current_user AS u")[0]["u"] == role
    q = Query(("gmv",), (), date(2026, 12, 1), date(2026, 12, 29))
    east = oracle.answer("east", q)[0]["gmv"]
    only = Query(("gmv",), (), q.start, q.end, {"region": ["华东"]})
    assert east == oracle.answer("all", only)[0]["gmv"]
    assert 0 < east < oracle.answer("all", q)[0]["gmv"]
    assert oracle.fetch("east", "SELECT name FROM biz.regions") == [{"name": "华东"}]


async def test_every_expectation_is_executable(simulated: str, oracle: Oracle) -> None:
    engines = create_read_engines(Settings(database_url=simulated))
    try:
        for case in SUITE.cases:
            if case.expect is None:
                continue
            q = Query.of(case.expect)
            truth = oracle.answer(case.scope, q)
            assert truth, case.id
            service = SemanticService(engines[case.scope], CLOCK)
            result = await service.run(spec_of(case.expect), Scope(REGIONS.get(case.scope)))
            stored = to_json(
                {
                    "querySpec": result.plan.spec.model_dump(mode="json"),
                    "result": {
                        "rows": result.rows,
                        "truncated": result.truncated,
                        "previous": result.plan.previous.model_dump()
                        if result.plan.previous
                        else None,
                    },
                }
            )
            assert check_numbers(stored, q, truth) is None, case.id
    finally:
        for engine in engines.values():
            await engine.dispose()


async def test_every_generated_fact_is_accepted(simulated: str, oracle: Oracle) -> None:
    """真实模型可能挑任意要点，也可能多带环比，这些写法评分器都要认得。"""

    catalog = load_catalog()
    engines = create_read_engines(Settings(database_url=simulated))
    extra = [
        Expect.model_validate(e)
        for e in (
            {
                "metrics": ["gmv", "aov"],
                "dims": ["time"],
                "grain": "week",
                "start": "2026-09-20",
                "end": "2026-11-20",
            },
            {
                "metrics": ["units_sold", "refund_rate"],
                "dims": ["time", "channel"],
                "grain": "month",
                "start": "2026-10-05",
                "end": "2026-12-20",
            },
            {
                "metrics": ["paid_orders", "gmv"],
                "dims": ["product"],
                "start": "2026-12-29",
                "end": "2026-12-29",
                "rank": {"by": "paid_orders", "order": "asc", "top": 12},
            },
            {
                "metrics": ["refund_rate"],
                "dims": ["product"],
                "start": "2026-12-29",
                "end": "2026-12-29",
                "rank": {"by": "refund_rate", "order": "asc", "top": 5},
            },
        )
    ]
    wanted = [(c.scope, c.expect) for c in SUITE.cases if c.expect and c.expect.dims]
    wanted += [("all", e) for e in extra]
    try:
        for scope, e in wanted:
            service = SemanticService(engines[scope], CLOCK)
            since = await service.data_start(Scope(REGIONS.get(scope)))
            spec = spec_of(e.model_copy(update={"compare": True}))
            result = await service.run(spec, Scope(REGIONS.get(scope)))
            plan = result.plan
            assert plan.previous is not None
            stored = to_json(
                {
                    "querySpec": plan.spec.model_dump(mode="json")
                    | {
                        "filters": [
                            {"dimension": d, "op": "in", "value": v}
                            for d, v in plan.filters.items()
                        ]
                    },
                    "result": {
                        "rows": result.rows,
                        "truncated": result.truncated,
                        "previous": plan.previous.model_dump(),
                    },
                }
            )
            q = actual_query(stored["querySpec"], scope)
            assert check_numbers(stored, q, oracle.answer(scope, q)) is None
            if not result.rows:
                continue
            notices = coverage_notices(result, since)
            text = compose(
                catalog, result, build_facts(catalog, result, since), bool(notices), since
            )
            blocks = [
                {"kind": "table", "body": "", "extra": to_json(table(catalog, result))},
                {"kind": "evidence", "body": "", "extra": basis(catalog, result)[1]},
                {"kind": "conclusion", "body": text, "extra": {}},
            ]
            if notices:
                blocks.append({"kind": "notice", "body": "", "extra": {"dataStart": str(since)}})
            turn = Turn({"status": "succeeded"}, blocks)
            assert check_delivery(turn, stored, q, scope) is None, e
    finally:
        for engine in engines.values():
            await engine.dispose()


def _scripted(cases: list[Case]) -> FakeChatModel:
    by_question = {c.question: c for c in cases}
    by_history = {h: c for c in cases for h in c.history}

    def reply(messages: Sequence[ChatMessage]) -> Any:
        if '{"facts"' in messages[0].content:
            ids = re.findall(r"^(f\d+):", messages[1].content, re.M)
            return {"facts": ids[-6:]}
        question = messages[1].content
        case = by_question.get(question) or by_history[question]
        if case.outcome in ("rejected", "forbidden"):
            return {"intent": "unsupported" if case.outcome == "rejected" else "forbidden"}
        assert case.expect is not None
        spec = spec_of(case.expect)
        if case.outcome == "clarify" and len(messages) == 2:
            draft = {k: v for k, v in spec.items() if k != "metrics"}
            return {"intent": "clarify", "options": ["aov", "units_sold"], "query": draft}
        return {"intent": "query", "query": spec}

    return FakeChatModel(reply, cost=Decimal("0.001"))


def test_runner_with_fake_model(simulated: str, oracle: Oracle) -> None:
    # 同一句上文对应多道题时只留一道。
    seen: set[str] = set()
    cases = []
    for c in SUITE.cases:
        if seen & set(c.history):
            continue
        seen |= set(c.history)
        cases.append(c)
    settings = Settings(database_url=simulated, checkpoint_database_url=plain(simulated))
    with TestClient(create_application(settings=settings, chat_model=_scripted(cases))) as client:
        results = run_suite(client, oracle, cases, workers=4, log=lambda _: None)
        failed = [(r["id"], r["attempts"][0]) for r in results if not r["passed"]]
        assert failed == []
        assert all(len(r["attempts"]) == 2 for r in results)

        assert run_suite(client, oracle, cases[:1], budget=Decimal(0), log=print) == []
    summary = summarize(results)
    assert summary["passed"] == len(cases) and Decimal(summary["cost"]) > 0
    meta = dict.fromkeys(("time", "model", "prompt", "semantic", "code", "suite"), "x")
    text = render(
        {"meta": {**meta, "planned": 1, "workers": 4}, "summary": summary, "results": results}
    )
    assert f"{len(cases)}/{len(cases)}" in text
