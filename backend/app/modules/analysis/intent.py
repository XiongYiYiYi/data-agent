"""校验模型解析出的意图，并在上一轮查询上应用追问的修改。"""

import json
import re
from collections.abc import Mapping
from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

Intent = Literal["query", "template", "clarify", "unsupported", "forbidden"]
# 模型可以声明需要总部口径，区域账号下由代码拒绝。
Coverage = Literal["default", "headquarters"]


def load_json(text: str) -> Any:
    """读取模型输出的 JSON，容忍代码块包裹。"""

    body = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, re.S)
    return json.loads(fenced.group(1) if fenced else body)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TemplateCall(_Strict):
    key: str
    args: dict[str, str] = {}


class ParsedIntent(_Strict):
    intent: Intent
    follow_up: bool = False
    coverage: Coverage = "default"
    # 查询描述留给语义层校验，结构错误也走修正流程。
    query: dict[str, Any] | None = None
    template: TemplateCall | None = None
    message: str = Field(default="", max_length=500)
    options: list[str] = Field(default=[], max_length=10)

    @field_validator("follow_up", "coverage", "message", "options", mode="before")
    @classmethod
    def _null_as_default(cls, value: Any, info: ValidationInfo) -> Any:
        return cls.model_fields[str(info.field_name)].default if value is None else value

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.intent == "query" and self.query is None:
            raise ValueError("intent 为 query 时必须给出 query")
        if self.intent == "template" and self.template is None:
            raise ValueError("intent 为 template 时必须给出 template")
        return self


def merge_query(previous: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    """在上一轮查询上修改。未提到的字段保留，筛选条件按维度替换，值为 null 表示去掉。"""

    merged = {**previous, **patch}
    old, new = previous.get("filters") or [], patch.get("filters")
    if isinstance(new, list) and all(isinstance(f, dict) for f in new):
        if new:
            touched = [f.get("dimension") for f in new]
            kept = [f for f in old if f.get("dimension") not in touched]
            merged["filters"] = kept + [f for f in new if f.get("value") is not None]

    if "order_by" not in patch and ("metrics" in patch or "dimensions" in patch):
        metrics, dims = merged.get("metrics"), merged.get("dimensions") or []
        if isinstance(metrics, list) and isinstance(dims, list):
            orders: list[dict[str, Any]] = []
            for order in previous.get("order_by") or []:
                target = order["field"]
                if target not in metrics and target not in dims:
                    # 换了指标时沿用原来的排序方向。
                    if target not in previous.get("metrics", []) or not metrics:
                        continue
                    target = metrics[0]
                if all(o["field"] != target for o in orders):
                    orders.append({**order, "field": target})
            merged["order_by"] = orders
    if "limit" not in patch and "dimensions" in patch:
        if patch["dimensions"] != previous.get("dimensions"):
            merged.pop("limit", None)
    return merged
