"""增量配置：在基础定义之上新增同义词和查询模板。"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.modules.semantic.catalog import (
    DEFINITIONS,
    TIME,
    Catalog,
    Template,
    TemplateParam,
    load_catalog,
    semantic_version,
)
from app.modules.semantic.query import Preset

ADDITIONS_FILE = "backend/app/modules/semantic/definitions/additions.yaml"
HEADER = "# 质量闭环发布的增量配置，由系统生成。不要手工修改。\n"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Synonym(_Strict):
    kind: Literal["synonym"]
    target: str = Field(max_length=64)
    alias: str = Field(max_length=64)


class NewTemplate(_Strict):
    kind: Literal["template"]
    key: str = Field(max_length=64)
    name: str = Field(max_length=64)
    keywords: list[str] = Field(max_length=10)
    metrics: list[str] = Field(max_length=10)
    dimensions: list[str] = Field(default=[], max_length=5)
    period: Preset = "last_7_days"
    compare: bool = False
    limit: int | None = None

    def template(self, example: str) -> Template:
        query: dict[str, Any] = {
            "metrics": list(self.metrics),
            "time_range": {"preset": "{period}"},
        }
        if self.dimensions:
            query["dimensions"] = list(self.dimensions)
        if self.compare:
            query["compare"] = "previous_period"
        if self.limit is not None and self.metrics:
            query["order_by"] = [{"field": self.metrics[0], "direction": "desc"}]
            query["limit"] = self.limit
        return Template(
            name=self.name,
            examples=[example],
            keywords=list(self.keywords),
            params={"period": TemplateParam(type="period", default=self.period)},
            query=query,
        )


Change = Annotated[Synonym | NewTemplate, Field(discriminator="kind")]


class Addition(_Strict):
    """一条已发布的变更。example 是模板的示例问法。"""

    id: str
    change: Change
    example: str = ""


class _File(_Strict):
    additions: list[Addition] = []


def dump_additions(items: Sequence[Addition]) -> str:
    body = {"additions": [a.model_dump(mode="json", exclude_defaults=True) for a in items]}
    return HEADER + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000)


def load_additions(content: str) -> list[Addition]:
    return list(_File.model_validate(yaml.safe_load(content) or {}).additions)


def extend(base: Catalog, items: Sequence[Addition]) -> Catalog:
    """把增量叠加到基础定义上。引用不存在的目标时抛出 ValueError。"""

    if not items:
        return base
    metrics, dims, templates = dict(base.metrics), dict(base.dimensions), dict(base.templates)
    words: dict[str, str] = {}
    added: list[str] = []
    for item in items:
        c = item.change
        if isinstance(c, Synonym):
            if c.target in metrics:
                m = metrics[c.target]
                metrics[c.target] = m.model_copy(update={"aliases": [*m.aliases, c.alias]})
            elif c.target in dims and c.target != TIME:
                d = dims[c.target]
                dims[c.target] = d.model_copy(update={"aliases": [*d.aliases, c.alias]})
            else:
                raise ValueError(f"没有可加同义词的目标 {c.target}")
            words[c.alias] = c.target
        else:
            if c.key in templates or not item.example:
                raise ValueError(f"模板 {c.key} 重复或缺少示例")
            templates[c.key] = c.template(item.example)
            added.append(c.key)
    catalog = base.model_copy(
        update={"metrics": metrics, "dimensions": dims, "templates": templates}
    )
    catalog._added_words = words
    catalog._added_templates = tuple(added)
    return catalog


@dataclass(frozen=True)
class Config:
    """某一时刻生效的语义配置。version 为发布提交号，未发布过时为定义文件摘要。"""

    catalog: Catalog = field(default_factory=load_catalog)
    version: str = field(default_factory=semantic_version)
    additions: tuple[Addition, ...] = ()
    released: bool = False

    @classmethod
    def of(cls, items: Sequence[Addition], version: str, released: bool = True) -> "Config":
        return cls(extend(load_catalog(), items), version, tuple(items), released)


def bundled() -> Config:
    """随代码发布的增量配置。"""

    path = DEFINITIONS / "additions.yaml"
    items = load_additions(path.read_text(encoding="utf-8")) if path.exists() else []
    return Config.of(items, semantic_version(), False) if items else Config()


class LiveConfig:
    """当前生效的配置。每次问答开始时取一份，执行期间不变。"""

    def __init__(self, config: Config | None = None) -> None:
        self.current = config or bundled()
