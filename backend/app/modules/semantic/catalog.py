"""加载并校验语义层定义。"""

import hashlib
from functools import cache
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, PrivateAttr, model_validator

DEFINITIONS = Path(__file__).parent / "definitions"
TIME = "time"
REGION = "region"

Unit = Literal["money", "count", "ratio", "multiple"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(_Strict):
    table: str
    date: str
    where: str | None = None
    has_product: bool = False


class Dimension(_Strict):
    name: str
    description: str
    aliases: list[str] = []
    column: str | None = None
    values: dict[str, str] | None = None
    needs_product: bool = False


class Metric(_Strict):
    name: str
    description: str
    unit: Unit
    unit_label: str
    formula: str | None = None
    aliases: list[str] = []
    source: str | None = None
    expr: str | None = None
    numerator: str | None = None
    denominator: str | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        base = (self.source is not None, self.expr is not None)
        ratio = (self.numerator is not None, self.denominator is not None)
        if (base, ratio) not in (((True, True), (False, False)), ((False, False), (True, True))):
            raise ValueError(f"指标 {self.name} 必须只定义来源表达式或分子分母之一")
        return self

    @property
    def parts(self) -> tuple[str, ...]:
        if self.numerator and self.denominator:
            return (self.numerator, self.denominator)
        return ()


class TemplateParam(_Strict):
    type: Literal["metric", "dimension", "period"]
    default: str


class Template(_Strict):
    name: str
    examples: list[str]
    keywords: list[str] = []
    params: dict[str, TemplateParam] = {}
    query: dict[str, Any]


class Catalog(_Strict):
    sources: dict[str, Source]
    dimensions: dict[str, Dimension]
    metrics: dict[str, Metric]
    templates: dict[str, Template] = {}
    # 来自增量配置的同义词（词 → 目标）和模板编号。
    _added_words: dict[str, str] = PrivateAttr(default_factory=dict)
    _added_templates: tuple[str, ...] = PrivateAttr(default=())

    @property
    def added_words(self) -> dict[str, str]:
        return self._added_words

    @property
    def added_templates(self) -> tuple[str, ...]:
        return self._added_templates

    @model_validator(mode="after")
    def _check_refs(self) -> Self:
        if TIME not in self.dimensions or REGION not in self.dimensions:
            raise ValueError("必须定义 time 和 region 维度")
        for key, dim in self.dimensions.items():
            if key != TIME and not dim.column:
                raise ValueError(f"维度 {key} 缺少 column")
        for key, metric in self.metrics.items():
            if metric.source is not None and metric.source not in self.sources:
                raise ValueError(f"指标 {key} 引用了未知来源 {metric.source}")
            for part in metric.parts:
                if part not in self.metrics or self.metrics[part].source is None:
                    raise ValueError(f"指标 {key} 的分子分母必须是基础指标：{part}")
        return self

    def base_metrics(self, key: str) -> tuple[str, ...]:
        return self.metrics[key].parts or (key,)

    def allowed_dimensions(self, key: str) -> list[str]:
        """比率指标只能按分子分母都支持的维度拆分。"""

        has_product = all(
            self.sources[str(self.metrics[b].source)].has_product for b in self.base_metrics(key)
        )
        return [d for d, dim in self.dimensions.items() if has_product or not dim.needs_product]

    def formula(self, key: str) -> str:
        metric = self.metrics[key]
        if metric.parts:
            num, den = (self.metrics[p].name for p in metric.parts)
            return f"{num} ÷ {den}"
        return metric.formula or f"汇总{metric.name}"


def _read(name: str) -> dict[str, Any]:
    return yaml.safe_load((DEFINITIONS / name).read_text(encoding="utf-8"))


@cache
def load_catalog() -> Catalog:
    return Catalog.model_validate({**_read("model.yaml"), **_read("templates.yaml")})


@cache
def semantic_version() -> str:
    """定义文件内容的摘要，用来标明查询结果依据的口径版本。"""

    digest = hashlib.sha256()
    for name in ("model.yaml", "templates.yaml"):
        digest.update((DEFINITIONS / name).read_bytes())
    return digest.hexdigest()[:12]
