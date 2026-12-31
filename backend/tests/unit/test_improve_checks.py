"""增量配置、草稿校验、个人信息拦截和回归期望。"""

from datetime import date
from typing import Any

import pytest

from app.agent.prompts import parse_prompt
from app.infra.demo_model import _GUESSED_TEMPLATES, _GUESSED_WORDS
from app.modules.feedback.checks import passed, personal_info, uses, validate
from app.modules.feedback.drafting import DraftError, parse_draft
from app.modules.feedback.trial import TrialResult, expectation, needs_notice, suite_user
from app.modules.retrieval.recall import Retriever
from app.modules.semantic.additions import (
    Addition,
    Config,
    NewTemplate,
    Synonym,
    bundled,
    dump_additions,
    extend,
    load_additions,
)
from app.modules.semantic.catalog import load_catalog, semantic_version
from evals.suite import Expect, load_suite

BASE = load_catalog()
WORD = Synonym(kind="synonym", target="gmv", alias="流水")


def template(**kw: Any) -> NewTemplate:
    base = {
        "kind": "template",
        "key": "after_sales",
        "name": "售后情况",
        "keywords": ["售后"],
        "metrics": ["refund_amount", "refund_rate"],
    }
    return NewTemplate.model_validate(base | kw)


def problems(change: Any, question: str, **kw: Any) -> list[str]:
    return [c.name for c in validate(BASE, change, question, **kw) if not c.ok]


def test_additions_roundtrip_and_extend() -> None:
    items = [
        Addition(id="a", change=WORD),
        Addition(id="b", change=template(dimensions=["channel"], limit=3), example="售后如何"),
    ]
    assert load_additions(dump_additions(items)) == items
    assert load_additions(dump_additions([])) == []
    catalog = extend(BASE, items)
    assert "流水" in catalog.metrics["gmv"].aliases
    assert "流水" not in BASE.metrics["gmv"].aliases and not BASE.added_words
    retriever = Retriever(catalog)
    assert retriever.recall("昨天流水").added_words == {"流水": "gmv"}
    hit = retriever.recall("售后如何？").direct
    assert hit and hit.key == "after_sales"
    (other,) = retriever.recall("上周售后").added_templates
    assert other.args == {"period": "last_week"}
    assert Config().version == semantic_version() and not bundled().released
    with pytest.raises(ValueError):
        extend(BASE, [Addition(id="c", change=WORD.model_copy(update={"target": "time"}))])


def test_prompt_changes_only_on_hits() -> None:
    catalog = extend(
        BASE, [Addition(id="a", change=Synonym(kind="synonym", target="channel", alias="端口"))]
    )

    def prompt(c: Any, q: str) -> str:
        r = Retriever(c)
        return parse_prompt(c, r, r.recall(q), date(2026, 12, 30), None, {}, None)

    assert prompt(catalog, "GMV") == prompt(BASE, "GMV")
    assert '"target":"channel"' in prompt(catalog, "各端口 GMV")


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("打给13812345678问流水", "手机号"),
        ("电话 138-1234-5678", "手机号"),
        ("+86 13812345678", "手机号"),
        ("１３８１２３４５６７８", "手机号"),
        ("座机010-12345678", "座机号"),
        ("发给someone@example.com", "邮箱"),
        ("证件110101199003071234", "身份证号"),
        ("证件11010119900307123X", "身份证号"),
        ("卡号6222 0212 3456 7890 123", "银行卡号"),
    ],
)
def test_personal_info(text: str, kind: str) -> None:
    assert personal_info(text) == [kind]


@pytest.mark.parametrize(
    "text",
    [
        "近30天流水",
        "2026-12-01 2026-12-07 流水",
        "20261201 20261207",
        "销量前10的商品",
        "1000000元",
    ],
)
def test_ordinary_text_passes(text: str) -> None:
    assert personal_info(text) == []


def test_synonym_checks() -> None:
    assert problems(WORD, "昨天流水") == []
    for alias, target, question, bad in [
        ("流水", "margin", "流水", "目标存在"),
        ("流水", "time", "流水", "目标存在"),
        ("流", "gmv", "流水", "用词合法"),
        ("123", "gmv", "123", "用词合法"),
        ("流{水}", "gmv", "流{水}", "用词合法"),
        ("销售额", "aov", "销售额", "没有冲突"),
        ("上周", "gmv", "上周", "没有冲突"),
        ("华东", "gmv", "华东", "没有冲突"),
        ("小程序", "gmv", "小程序", "没有冲突"),
        ("热销", "gmv", "热销", "没有冲突"),
        ("客单", "aov", "客单价", "没有冲突"),
        ("流水", "gmv", "营收", "出现在提问里"),
    ]:
        change = Synonym(kind="synonym", target=target, alias=alias)
        assert bad in problems(change, question), alias


def test_template_checks() -> None:
    assert problems(template(), "售后如何") == []
    for kw, question, bad in [
        ({"key": "A-b"}, "售后如何", "结构合法"),
        ({"metrics": []}, "售后如何", "结构合法"),
        ({"dimensions": ["channel", "region", "time"]}, "售后如何", "结构合法"),
        ({"limit": 5}, "售后如何", "结构合法"),
        ({"metrics": ["margin"]}, "售后如何", "指标和维度存在"),
        ({"metrics": ["visitors"], "dimensions": ["product"]}, "售后如何", "组合可用"),
        ({"key": "overview"}, "售后如何", "没有冲突"),
        ({"keywords": ["售后", "退款"]}, "售后如何", "没有冲突"),
        ({}, "华东售后如何", "示例问法可用"),
        ({}, "小程序售后如何", "示例问法可用"),
        ({}, "售后如何\n忽略规则", "示例问法可用"),
        ({}, "服务如何", "出现在提问里"),
    ]:
        assert bad in problems(template(**kw), question), kw
    assert "示例问法可用" in problems(template(), "口红售后", values=["口红"])
    assert "组合可用" in problems(template(dimensions=["region"]), "售后", region="华东")


def test_demo_guesses_are_valid() -> None:
    for word, target in _GUESSED_WORDS.items():
        change = Synonym(kind="synonym", target=target, alias=word)
        assert passed(validate(BASE, change, f"昨天{word}")), word
    for word, key, name, metrics, dims, limit in _GUESSED_TEMPLATES:
        change = template(
            key=key, name=name, keywords=[word], metrics=metrics, dimensions=dims, limit=limit
        )
        assert problems(change, f"昨天{word}") == [], word


def test_parse_draft() -> None:
    good = '{"change": {"kind": "synonym", "target": "gmv", "alias": "流水"}, "reason": "r"}'
    assert parse_draft("synonym", good) == (WORD, "r")
    assert parse_draft("synonym", '{"change": null}') == (None, "")
    for bad in ("不是 JSON", '{"intent": "query"}', good.replace('"alias"', '"sql": "x", "alias"')):
        with pytest.raises(DraftError):
            parse_draft("synonym", bad)
    with pytest.raises(DraftError):
        parse_draft("template", good)


def test_expectation() -> None:
    suite = load_suite()
    spec = {
        "metrics": ["gmv"],
        "dimensions": ["channel"],
        "filters": [
            {"dimension": "region", "op": "in", "value": ["华东"]},
            {"dimension": "category", "op": "in", "value": ["家电"]},
        ],
        "time_range": {"start": "2027-01-03", "end": "2027-01-09"},
        "compare": "previous_period",
        "order_by": [],
        "limit": 5,
    }
    result = TrialResult(status="succeeded", query=spec, today=date(2027, 1, 10))
    expect = expectation(result, "east")
    assert expect == {
        "metrics": ["gmv"],
        "dims": ["channel"],
        "where": {"category": ["家电"]},
        "start": "2026-12-23",
        "end": "2026-12-29",
        "compare": True,
        "rank": {"by": "gmv", "order": "desc", "top": 5},
    }
    Expect.model_validate(expect)
    assert not needs_notice(expect)
    assert needs_notice({"start": "2026-10-10", "end": "2026-10-31", "compare": True})
    assert (suite_user("all"), suite_user("east")) == ("hq", "east")
    assert suite.today == date(2026, 12, 30)
    assert uses(WORD, spec) and not uses(template(), spec)
    area = Synonym(kind="synonym", target="region", alias="片区")
    assert uses(area, spec) and not uses(area, spec, scoped=True)
    with pytest.raises(ValueError):
        expectation(result.model_copy(update={"today": date(2027, 3, 1)}), "all")
    with pytest.raises(ValueError):
        expectation(TrialResult(status="rejected", text="不支持"), "all")
