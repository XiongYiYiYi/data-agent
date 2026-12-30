"""归因评测的执行流程，不调用真实模型。"""

import asyncio
from collections.abc import Iterator
from contextlib import ExitStack
from decimal import Decimal
from typing import Any

import pytest

from app.core.model import ModelError
from app.infra.demo_model import DemoChatModel
from app.infra.model import FakeChatModel
from app.infra.settings import Settings
from evals import attribution as ev
from evals.attr_baseline import MAX_ROWS, AttrBaseline, examples, run_sql
from evals.baseline import Executor, SqlError
from evals.oracle import open_oracle
from evals.suite import DATA_START, REGIONS
from tests.db_support import plain, temp_database
from tests.evidence_support import trimmed
from tests.simulator_support import gen

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    with temp_database() as url:
        s = Settings(database_url=url, checkpoint_database_url=plain(url))
        ev.load_data(s, trimmed())
        yield s


def planned() -> list[ev.Case]:
    seed = gen.DEFAULT_SEED
    return ev.make_cases(
        seed,
        0,
        {
            "default": gen.plan_anomalies(seed, ev.TODAY),
            "campaign": gen.plan_campaign(seed, ev.TODAY),
        },
    )


def test_examples_run(settings: Settings) -> None:
    with ExitStack() as stack:
        db = Executor(settings, stack, MAX_ROWS)
        for scope in ("all", "east"):
            for _, sql in examples(ev.TODAY, "east"):
                run_sql(db, scope, sql)
        run_sql(db, "all", "WITH orders AS (SELECT 1 AS orders) SELECT orders FROM orders")
        # 默认数据里华南空气炸锅断货，只问该商品时贡献占比为 1。
        cond = "AND product_id = (SELECT product_id FROM biz.products WHERE name = '空气炸锅')"
        sql = examples(ev.TODAY, "south")[3][1].replace("/*范围*/", cond)
        (row,) = run_sql(db, "all", sql).rows
        assert row[:2] == ["空气炸锅", 7] and row[4] == 1
        with pytest.raises(SqlError):
            run_sql(db, "all", "SELECT unit_cost FROM biz.products")


def ask(settings: Settings, replies: list[Any], cost: str = "0.01") -> Any:
    with ExitStack() as stack:
        model = FakeChatModel(replies, Decimal(cost))
        base = AttrBaseline(
            model, Executor(settings, stack, MAX_ROWS), ev.TODAY, DATA_START, settings, ["east"]
        )
        return asyncio.run(base.ask("east", "为什么")), model


def test_baseline_loop(settings: Settings) -> None:
    got, model = ask(
        settings,
        [
            {"queries": ["SELECT region_id FROM biz.regions", "SELECT nope"]},
            {"cause": "unknown"},
            {"cause": "unknown", "before": "100", "after": 80, "reason": "没有证据"},
        ],
    )
    assert (got.cause, got.before, got.after, got.steps, got.calls) == ("unknown", 100, 80, 1, 3)
    assert got.trace[0]["rows"] == [["east"]] and "error" in got.trace[1]
    assert "inventory_daily" in model.calls[0][0].content
    assert "还可取数 5 轮" in model.calls[1][-1].content
    assert ask(settings, ["x"] * 3)[0].error == "invalid_output"
    assert ask(settings, [ModelError("x")])[0].error == "model_error"
    assert ask(settings, [{"queries": ["SELECT 1"]}], "0.2")[0].error == "max_cost"


def test_play(settings: Settings) -> None:
    cases = [c for c in planned() if c.scenario == "default"]
    seen, _ = asyncio.run(ev.inspect(settings, cases, None))
    assert [ev.case_problem(c, s) for c, s in zip(cases, seen, strict=True)] == [""] * 4
    rows = [ev.describe(c, s) for c, s in zip(cases, seen, strict=True)]
    with open_oracle(settings) as oracle, ExitStack() as stack:
        known = {c.question: (c.truth, *ev.truth_values(oracle, c.metric, c.where)) for c in cases}

        def reply(messages: Any) -> dict[str, Any]:
            cause, before, after = known[messages[1].content]
            return {"cause": cause, "before": before, "after": after}

        run = ev.Run(
            settings, FakeChatModel(reply), ev.Loop(stack), chat_model=DemoChatModel(), log=print
        )
        run._play(cases, rows, oracle)
        probes = ev.clean_cases(oracle, 1, 0)
        run.budget = Decimal(0)
        rest = [ev.describe(cases[0], seen[0])]
        run._play(cases[:1], rest, oracle)
        assert run.stopped and "system" not in rest[0]
    assert all(r["system"]["passed"] and r["baseline"]["passed"] for r in rows), rows
    assert len(probes) == 5 and all(p.region in REGIONS for p in probes)
