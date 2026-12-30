"""内容块结构。后端定义，前端按类型渲染。"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

ContentKind = Literal[
    "conclusion",
    "evidence",
    "clarification",
    "step",
    "table",
    "notice",
    "rejection",
    "error",
]


class ApiModel(BaseModel):
    """对外结构统一使用驼峰字段名，响应里的字段都视为必填。"""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        json_schema_serialization_defaults_required=True,
    )


class ContentBlock(ApiModel):
    """图节点产出的自定义内容块。"""

    id: str
    kind: ContentKind
    title: str
    body: str
    extra: dict[str, Any] = Field(default_factory=dict)


class StoredContentBlock(ContentBlock):
    """已存库的内容块，带递增序号和所属轮次。"""

    seq: int
    turn_id: str = Field(description="所属轮次，即发起该轮的用户消息号")
