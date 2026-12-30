"""内容块结构。后端定义，前端按类型渲染。"""

from typing import Any, Literal

from pydantic import BaseModel, Field

ContentKind = Literal["conclusion", "evidence", "clarification", "step"]


class ContentBlock(BaseModel):
    """一条可持久化的自定义内容块。"""

    id: str
    kind: ContentKind
    title: str
    body: str
    extra: dict[str, Any] = Field(default_factory=dict)
