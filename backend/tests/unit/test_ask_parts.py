"""召回、意图解析、范围检查和数字校验。"""

import time
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.agent.prompts import parse_prompt
from app.modules.analysis.intent import ParsedIntent, load_json, merge_query
from app.modules.identity.catalog import Identity
from app.modules.report.answer import CheckError, coverage_notices, render_conclusion, safe_text
from app.modules.report.numbers import has_number
from app.modules.retrieval.recall import Lexicon, Retriever, TemplateHit
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.compiler import ALL_REGIONS, plan_query
from app.modules.semantic.guard import check_question_scope, check_raw_scope
from app.modules.semantic.query import ScopeError, parse_query
from app.modules.semantic.service import QueryResult
from app.modules.semantic.templates import render_template

CATALOG = load_catalog()
RETRIEVER = Retriever(CATALOG)
TODAY = date(2026, 12, 30)
EAST = Identity("east", "华东", "region", "east")
HQ = Identity("hq", "总部", "headquarters")


def test_longest_match() -> None:
    lexicon = Lexicon([("订单", "a"), ("订单金额", "b"), ("uv", "c")])
    assert lexicon.match("订单金额和订单") == ["b", "a"]
    assert lexicon.match("ＵＶ 多少") == ["c"]
    assert lexicon.match("uvx") == []


def test_recall() -> None:
    assert RETRIEVER.recall("平均订单金额和退款率").metrics == ["aov", "refund_rate"]
    assert RETRIEVER.recall("看看roi走势").templates[0] == "metric_trend"
    assert RETRIEVER.recall("热销榜").templates[0] == "top_products"
    assert RETRIEVER.recall("今天天气").metrics == []
    assert RETRIEVER.recall("今天天气").direct is None


def test_direct_template_uses_example_params() -> None:
    hit = RETRIEVER.recall("近30天转化率趋势？").direct
    assert hit == TemplateHit(
        "metric_trend", {"metric": "conversion_rate", "period": "last_30_days"}
    )
    hit = RETRIEVER.recall("上周各品类销量排名").direct
    assert hit == TemplateHit(
        "metric_by_dimension",
        {"metric": "units_sold", "dimension": "category", "period": "last_week"},
    )
    for key, template in CATALOG.templates.items():
        for example in template.examples:
            hit = RETRIEVER.recall(example).direct
            assert hit is not None and hit.key == key
            plan_query(CATALOG, render_template(CATALOG, key, hit.args), ALL_REGIONS, TODAY)


def test_prompt_contains_few_shot() -> None:
    recall = RETRIEVER.recall("客单价走势")
    prompt = parse_prompt(CATALOG, RETRIEVER, recall, TODAY, None, {}, {"metrics": ["aov"]})
    assert "问：近 30 天转化率趋势" in prompt
    assert '"metrics":["conversion_rate"]' in prompt
    assert '上一轮查询：{"metrics":["aov"]}' in prompt


def test_parse_intent() -> None:
    parsed = ParsedIntent.model_validate(
        load_json('```json\n{"intent":"unsupported","message":null,"options":null}\n```')
    )
    assert parsed.message == "" and parsed.options == []
    for bad in ({"intent": "query"}, {"intent": "template"}, {"intent": "sql"}, {"x": 1}):
        with pytest.raises(ValidationError):
            ParsedIntent.model_validate(bad)


def test_merge_query() -> None:
    previous = {
        "metrics": ["gmv"],
        "dimensions": ["product"],
        "filters": [
            {"dimension": "region", "op": "eq", "value": "华东"},
            {"dimension": "channel", "op": "eq", "value": "App"},
        ],
        "time_range": {"preset": "last_week"},
        "order_by": [{"field": "gmv", "direction": "desc"}],
        "limit": 5,
    }
    merged = merge_query(
        previous,
        {
            "metrics": ["aov"],
            "filters": [
                {"dimension": "region", "op": "eq", "value": "华南"},
                {"dimension": "channel", "value": None},
            ],
        },
    )
    assert merged["filters"] == [{"dimension": "region", "op": "eq", "value": "华南"}]
    assert merged["order_by"] == [{"field": "aov", "direction": "desc"}]
    assert merged["time_range"] == previous["time_range"] and merged["limit"] == 5
    merged = merge_query(previous, {"dimensions": ["time"], "filters": []})
    assert merged["filters"] == [] and "limit" not in merged
    typo = {"dimension": "channel", "values": ["web"]}
    assert typo in merge_query(previous, {"filters": [typo]})["filters"]


def test_load_json_unclosed_fence() -> None:
    start = time.monotonic()
    with pytest.raises(ValueError):
        load_json("```json" + "\n" * 20000 + "x")
    assert time.monotonic() - start < 1


@pytest.mark.parametrize(
    "question",
    [
        "总部汇总的GMV",
        "全国总销量",
        "华东占全国的比例",
        "全 国 GMV",
        "华南上周GMV",
        "各区域对比",
        "公司的总GMV",
        "华东占整体的比例",
    ],
)
def test_question_scope(question: str) -> None:
    with pytest.raises(ScopeError):
        check_question_scope(EAST, question)
    check_question_scope(HQ, question)


def test_question_in_scope() -> None:
    check_question_scope(EAST, "华东上周各渠道的GMV和整体情况")
    check_raw_scope(EAST, {"filters": [{"dimension": "region", "value": "华东"}]})
    with pytest.raises(ScopeError):
        check_raw_scope(EAST, {"filters": {"region": "华南"}})


def make_result(**kw: Any) -> QueryResult:
    spec = parse_query(
        {
            "metrics": ["gmv", "conversion_rate"],
            "time_range": {"start": "2026-12-28", "end": "2026-12-29"},
            "compare": "previous_period",
            **kw,
        }
    )
    row = {
        "gmv": Decimal("1234.5"),
        "conversion_rate": Decimal("0.02"),
        "gmv__previous": Decimal(1000),
        "gmv__change": Decimal("0.2345"),
        "conversion_rate__previous": Decimal("0.03"),
        "conversion_rate__change": Decimal("-0.01"),
    }
    plan = plan_query(CATALOG, spec, ALL_REGIONS, TODAY)
    return QueryResult(plan, tuple(row), [row], False, "", date(2026, 12, 29))


def test_render_conclusion() -> None:
    text = render_conclusion(
        CATALOG,
        make_result(),
        "{{period}}，GMV 为 {{0.gmv}}，环比{{0.gmv__change}}；"
        "转化率 {{0.conversion_rate}}，环比{{0.conversion_rate__change}}。",
    )
    assert text == (
        "2026-12-28 至 2026-12-29，GMV 为 1,234.50元，环比上升 23.45%；"
        "转化率 2.00%，环比下降 1.00个百分点。"
    )


@pytest.mark.parametrize(
    "draft",
    [
        "",
        "表现不错",
        "{{period}}表现不错",
        "GMV 为 1234.5 元",
        "GMV 为 {{0.gmv}}，增长 20%",
        "GMV 为 {{0.gmv}}，约一千二百元",
        "GMV 为 {{0.gmv}}，翻倍了",
        "GMV 为 {{9.gmv}}",
        "GMV 为 {{0.profit}}",
        "GMV 为 {{0.gmv}} {gmv}",
    ],
)
def test_render_rejects(draft: str) -> None:
    with pytest.raises(CheckError):
        render_conclusion(CATALOG, make_result(), draft)


@pytest.mark.parametrize(
    "text",
    [
        "约3成",
        "３",
        "③",
        "三成",
        "五十",
        "一半",
        "第一",
        "two",
        "翻一番",
        "腰斩",
        "对半",
        "双位数",
        "一个半",
        "sixty",
        "fifteen",
    ],
)
def test_has_number(text: str) -> None:
    assert has_number(text)
    assert safe_text(text, "固定") == "固定"


@pytest.mark.parametrize(
    "text", ["请进一步说明你想看哪一个指标。", "暂不支持毛利率，可以查看 GMV。", "统一口径一致"]
)
def test_plain_text(text: str) -> None:
    assert safe_text(text, "固定") == text


def test_coverage_notices() -> None:
    result = make_result()
    assert coverage_notices(result, date(2026, 12, 26)) == []
    (notice,) = coverage_notices(result, date(2026, 12, 27))
    assert notice.startswith("对比期") and "部分日期" in notice and "2026-12-27" in notice
    current, previous = coverage_notices(result, date(2026, 12, 29))
    assert current.startswith("本期") and "整段" in previous
    assert coverage_notices(result, None)
