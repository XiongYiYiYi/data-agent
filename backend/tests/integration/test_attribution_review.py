"""归因复核与重试。"""

import asyncio
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

from app.agent.attribution import Attributor, PatrolAnalyst
from app.core.model import ModelError
from app.infra.clock import SystemClock
from app.modules.analysis.attribution import AttrRequest
from app.modules.runtime.runlog import RunLog, Versions
from tests.db_support import temp_database
from tests.evidence_support import WINDOW, Scripted, trimmed
from tests.integration.test_agui import new_thread
from tests.integration.test_ask import Turn, app
from tests.integration.test_attribution_flow import STOCKOUT, Env, attr, detail
from tests.integration.test_clarify import HQ, sql
from tests.integration.test_detection_patrol import reload

pytestmark = pytest.mark.integration
FAIL = {"verdict": "fail", "issue": "提到了证据之外的供应商"}
PASS = {"verdict": "pass", "issue": ""}


def said(reason: str) -> dict[str, Any]:
    return {"cause": "stockout", "evidence": ["e1"], "reason": reason}


FIRST, SECOND = said("供应商停产导致断货"), said("断货导致无法成交，{units_change}")


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    data = trimmed()
    rows = data.tables["biz.quality_feedback"]
    data.tables["biz.quality_feedback"] = [(*r[:7], "反馈原文样例") for r in rows]
    with temp_database() as url:
        reload(url, data)
        yield url


def run(db_url: str, model: Scripted, question: str = STOCKOUT, **kw: Any) -> Turn:
    with app(db_url, model, **kw) as client:
        return Turn(client, new_thread(), question, "u1")


def names(turn: Turn) -> list[str]:
    return [e["name"] for e in turn.run["events"]]


def test_review_passes(db_url: str) -> None:
    model = Scripted(parse=attr("refund_rate", region="华东", product="羊毛大衣"))
    turn = run(db_url, model, "用户原话为什么")
    assert detail(turn)["cause"] == "quality_issue" and detail(turn)["retried"] is False
    steps = names(turn)
    assert steps.index("check_evidence") < steps.index("review_cause") < steps.index("review")
    assert "反馈原文样例" in model.seen("infer")[0]
    (body,) = model.seen("review")
    assert "指标口径：退款率" in body
    assert "商品质量问题" in body and detail(turn)["reason"] in body
    assert "反馈原文样例" not in body and "用户原话" not in body


def test_retry_can_gather_more(db_url: str) -> None:
    model = Scripted(
        infer=[FIRST, SECOND],
        review=[FAIL, PASS],
        investigate=[{"tool": None}, {"tool": "budget"}],
    )
    turn = run(db_url, model)
    found = detail(turn)
    assert found["reason"] == "断货导致无法成交，销量下降 100.00%"
    assert '"销量":"下降 100.00%"' in model.seen("review")[1]
    assert FIRST["reason"] not in str(turn.blocks)
    assert (found["status"], found["retried"]) == ("ok", True)
    assert [c["tool"] for c in found["calls"]] == ["inventory", "budget"]
    assert FAIL["issue"] in model.seen("investigate")[1]
    assert FAIL["issue"] in model.seen("infer")[1]
    assert "retry_infer" in names(turn)


def test_retry_after_bad_numbers(db_url: str) -> None:
    bad = {"cause": "stockout", "evidence": ["e1"], "reason": "断货 7 天"}
    model = Scripted(infer=[bad])
    turn = run(db_url, model, attribution_max_steps=1)
    assert detail(turn)["status"] == "ok"
    # 步数用完后直接重新推断。
    assert not model.seen("investigate") and len(model.seen("review")) == 1


def test_review_fails_twice(db_url: str) -> None:
    model = Scripted(infer=FIRST, review=FAIL)
    turn = run(db_url, model)
    assert FIRST["reason"] not in str(turn.blocks) and "缺货" not in str(turn.blocks)
    assert len(model.seen("infer")) == len(model.seen("review")) == 2
    assert turn.run["status"] == "invalid" and "conclusion" not in turn.blocks
    assert turn.blocks["error"]["title"] == "复核未通过"
    assert "重试一次后仍未通过" in turn.body("error")
    found = detail(turn)
    assert found["breakdown"] and found["cause"] is None and found["reason"] == ""
    assert not (found["evidence"] or found["hypotheses"] or found["calls"] or found["cited"])
    assert FAIL["issue"] not in str(turn.blocks)


@pytest.mark.parametrize("reply", ["不是 JSON", {"verdict": "maybe"}])
def test_garbled_review(db_url: str, reply: Any) -> None:
    assert detail(run(db_url, Scripted(review=[reply, PASS])))["status"] == "ok"
    model = Scripted(review=reply)
    turn = run(db_url, model)
    assert len(model.seen("infer")) == 1 and len(model.seen("review")) == 2
    assert turn.run["status"] == "invalid" and "复核未能完成" in turn.body("error")


async def hang() -> None:
    await asyncio.sleep(30)


@pytest.mark.parametrize(
    ("kw", "limits"),
    [
        ({"infer": [FIRST, ModelError("x")]}, {}),
        ({"cost": Decimal("0.01")}, {"attribution_max_cost": Decimal("0.05")}),
        ({"infer": [FIRST, lambda _: hang()]}, {"attribution_timeout_seconds": 4}),
    ],
)
def test_retry_interrupted(db_url: str, kw: dict[str, Any], limits: dict[str, Any]) -> None:
    turn = run(db_url, Scripted(review=FAIL, **kw), **limits)
    assert turn.run["status"] == "invalid" and "重试未能完成" in turn.body("error")
    assert detail(turn)["breakdown"] and not detail(turn)["evidence"]


def test_unknown_skips_review(db_url: str) -> None:
    model = Scripted(review=[FAIL], infer=[None, {"cause": "unknown"}])
    turn = run(db_url, model)
    assert detail(turn)["status"] == "unknown" and len(model.seen("review")) == 1


def test_model_error_in_review(db_url: str) -> None:
    turn = run(db_url, Scripted(review=ModelError("x")))
    assert turn.blocks["error"]["extra"]["code"] == "model_error"
    assert "table" in turn.blocks and "conclusion" not in turn.blocks


async def test_patrol_review_failure(db_url: str) -> None:
    env = Env(db_url)
    try:
        log = RunLog(env.sessions, SystemClock(), Versions("t", "patrol-t", "fake"))
        analyst = PatrolAnalyst(
            Attributor(Scripted(review=FAIL), env.queries, env.queue),
            env.runtime,
            log,
            SystemClock(),
        )
        request = AttrRequest("gmv", WINDOW, {"region": "华南", "product": "空气炸锅"})
        cause, evidence = await analyst(HQ, request, "job")
        assert cause is None and evidence["status"] == "invalid" and not evidence["evidence"]
        assert sql(db_url, "SELECT status FROM app.runs WHERE run_id = %s", evidence["runId"]) == [
            ("invalid",)
        ]
    finally:
        await env.close()
