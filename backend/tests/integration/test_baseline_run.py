"""基线的只读执行和对比流程，不调用真实模型。"""

import asyncio
import threading
from collections.abc import Iterator, Sequence
from contextlib import ExitStack
from datetime import date
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.core.model import ChatMessage, ModelError
from app.infra.db import READ_ROLES
from app.infra.model import FakeChatModel
from app.infra.settings import Settings
from app.main import create_application
from evals.baseline import EXAMPLES, PLAIN, Baseline, Executor, SqlError
from evals.compare import baseline_once, run_both, summarize, system_once
from evals.oracle import Oracle, Query, build_sql, open_oracle
from evals.runner import Session
from evals.suite import Case, load_suite
from evals.values import compare_values
from tests.db_support import plain, temp_database
from tests.integration.test_regression_suite import _scripted
from tests.simulator_support import gen, loader

pytestmark = pytest.mark.integration
SUITE = load_suite()
TODAY = date(2026, 12, 30)


@pytest.fixture(scope="module")
def url() -> Iterator[str]:
    with temp_database() as u:
        with psycopg.connect(plain(u)) as conn:
            loader.load(conn, gen.generate(scale=0.2))
        yield u


@pytest.fixture(scope="module")
def db(url: str) -> Iterator[Executor]:
    with ExitStack() as stack:
        yield Executor(Settings(database_url=url), stack)


@pytest.fixture(scope="module")
def oracle(url: str) -> Iterator[Oracle]:
    with open_oracle(Settings(database_url=url)) as o:
        yield o


def inline(url: str, q: Query) -> str:
    sql, params = build_sql(q)
    with psycopg.connect(plain(url)) as conn:
        return psycopg.ClientCursor(conn).mogrify(sql.encode(), params)


def test_executor_is_restricted(db: Executor, url: str) -> None:
    for scope, role in READ_ROLES.items():
        assert db.run(scope, "SELECT current_user").rows == [[role]]
    assert db.run("east", "SELECT DISTINCT region_id FROM biz.order_items").rows == [["east"]]
    assert db.run("all", "SELECT 'a%' LIKE 'a%'").rows == [[True]]
    for bad in (
        "SELECT 1; SELECT 2",
        "SELECT 1) t; COMMIT; SELECT (1",
        "WITH d AS (DELETE FROM biz.orders RETURNING 1) SELECT * FROM d",
        "SELECT * FROM eval.ground_truth",
        "SELECT unit_cost FROM biz.products",
        "SELECT g FROM generate_series(1, 501) g",
    ):
        with pytest.raises(SqlError):
            db.run("east", bad)
    assert db.run("east", "SELECT 1").rows == [[1]]
    assert "unit_cost" not in db.schema("all") and "biz.order_items(" in db.schema("east")


def test_executor_timeout(db: Executor, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("evals.baseline.STATEMENT_TIMEOUT", "50ms")
    with pytest.raises(SqlError, match="timeout"):
        db.run("all", "SELECT count(*) FROM generate_series(1, 1000000000)")


def test_examples_run(db: Executor) -> None:
    for _, sql in [*PLAIN, *EXAMPLES]:
        assert db.run("all", sql).rows


def test_every_expectation_matches_itself(db: Executor, oracle: Oracle, url: str) -> None:
    for case in SUITE.cases:
        e = case.expect
        if e is None:
            continue
        q = Query.of(e)
        sql = inline(url, q)
        if e.rank:
            sql = f"SELECT * FROM ({sql}) t ORDER BY {e.rank.by} {e.rank.order} LIMIT {e.rank.top}"
        table = db.run(case.scope, sql)
        if not e.rank:
            table.rows.reverse()
        assert compare_values(e, oracle.answer(case.scope, q), table).ok, case.id


async def test_conversation_flow(db: Executor) -> None:
    model = FakeChatModel(
        [
            "不是 JSON",
            {"intent": "query", "sql": "SELECT nope FROM biz.regions"},
            {"intent": "query", "sql": "SELECT 1 AS gmv"},
            {"intent": "clarify", "options": ["gmv", "aov"]},
            {"intent": "query", "sql": "SELECT 2 AS aov"},
            {"intent": "query", "coverage": "headquarters"},
            *[{"intent": "query", "sql": "SELECT nope"}] * 3,
            ModelError("x"),
        ],
        cost=Decimal("0.01"),
    )
    talk = Baseline(model, db, TODAY).session("east")
    first = await talk.ask("上周GMV")
    assert (first.status, first.calls, first.cost) == ("succeeded", 3, Decimal("0.03"))
    asked = await talk.ask("表现如何")
    assert asked.status == "interrupted" and asked.options == ["gmv", "aov"]
    assert "上一轮 SQL：SELECT 1 AS gmv" in model.calls[-1][0].content
    done = await talk.choose("aov")
    assert done.table and done.table.rows == [[2]] and "(aov)" in model.calls[-1][-1].content
    assert (await talk.ask("全国")).status == "forbidden"
    failed = await talk.ask("坏查询")
    assert (failed.status, failed.calls) == ("rejected", 3)
    assert (await talk.ask("出错")).status == "failed"


def test_compare_end_to_end(db: Executor, oracle: Oracle, url: str) -> None:
    ids = {"basic-01", "rank-01", "follow_up-01", "clarify-01", "reject-01", "forbidden-01"}
    cases = [c for c in SUITE.cases if c.id in ids | {"coverage-01", "compare-05"}]
    by_q: dict[str, Case] = {q: c for c in cases for q in (*c.history, c.question)}

    def reply(messages: Sequence[ChatMessage]) -> Any:
        c = by_q[messages[1].content]
        if c.expect is None:
            return {"intent": "forbidden" if c.outcome == "forbidden" else "unsupported"}
        if c.outcome == "clarify" and len(messages) == 2:
            return {"intent": "clarify", "options": ["gmv", "aov"]}
        sql = inline(url, Query.of(c.expect))
        if c.expect.rank:
            sql = f"SELECT * FROM ({sql}) t ORDER BY gmv DESC LIMIT {c.expect.rank.top}"
        return {"intent": "query", "sql": sql, "notice": c.notice}

    settings = Settings(database_url=url, checkpoint_database_url=plain(url))
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    base = Baseline(FakeChatModel(reply), db, TODAY)
    with TestClient(create_application(settings=settings, chat_model=_scripted(cases))) as client:
        sessions = {u: Session(client, u) for u in {c.user for c in cases}}
        res = run_both(
            cases,
            {
                "system": system_once(sessions, oracle, {}),
                "baseline": baseline_once(base, loop, oracle, {}),
            },
            log=lambda _: None,
        )
    loop.call_soon_threadsafe(loop.stop)
    s = summarize(res)
    assert s["all"]["both"] == len(cases), res
    assert s["original"]["passed"] == len(cases)
