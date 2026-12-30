"""指标字典与语义层、提示词保持一致。"""

import json
from datetime import date

from app.agent.prompts import parse_prompt
from app.modules.retrieval.recall import Recall, Retriever
from app.modules.semantic.catalog import load_catalog, semantic_version
from app.modules.semantic.dictionary import build_dictionary

CATALOG = load_catalog()
DICTIONARY = build_dictionary(CATALOG, semantic_version())
ENTRIES = {m.key: m for m in DICTIONARY.metrics}


def test_matches_prompt() -> None:
    prompt = parse_prompt(
        CATALOG, Retriever(CATALOG), Recall([], []), date(2026, 12, 30), "华东", {}, None
    )
    lines = prompt.splitlines()
    assert list(ENTRIES) == list(CATALOG.metrics)
    for m in DICTIONARY.metrics:
        expected = (
            f"- {m.key}：{m.name}（{'、'.join(m.aliases)}）。{m.description}"
            f"可用维度：{','.join(m.dimensions)}"
        )
        assert expected in lines
    assert [d.key for d in DICTIONARY.dimensions] == list(CATALOG.dimensions)


def test_formula_and_dimensions() -> None:
    assert ENTRIES["gmv"].formula == "Σ 实付金额"
    assert ENTRIES["ad_roi"].formula == "GMV ÷ 广告花费"
    assert ENTRIES["ad_roi"].dimensions == ["time", "region", "channel"]
    assert "product" in ENTRIES["aov"].dimensions
    assert DICTIONARY.version == semantic_version()


def test_follows_catalog_changes() -> None:
    changed = CATALOG.metrics["gmv"].model_copy(update={"name": "新名称", "aliases": ["新叫法"]})
    catalog = CATALOG.model_copy(update={"metrics": {**CATALOG.metrics, "gmv": changed}})
    entries = {m.key: m for m in build_dictionary(catalog, "v").metrics}
    assert (entries["gmv"].name, entries["gmv"].aliases) == ("新名称", ["新叫法"])
    assert entries["aov"].formula == "新名称 ÷ 支付订单数"


def test_hides_internal_sql() -> None:
    text = json.dumps(DICTIONARY.model_dump(), ensure_ascii=False)
    for source in CATALOG.sources.values():
        assert source.table not in text
    for metric in CATALOG.metrics.values():
        assert metric.expr is None or metric.expr not in text
    assert "f.channel" not in text and "SELECT" not in text
