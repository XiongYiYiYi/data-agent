"""校验模型解析出的意图，并在上一轮查询上应用追问的修改。"""

import json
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

from app.modules.semantic.catalog import TIME

Intent = Literal["query", "attribution", "template", "clarify", "unsupported", "forbidden"]
# 模型可以声明需要总部口径，区域账号下由代码拒绝。
Coverage = Literal["default", "headquarters"]
# 合法的查询描述最多四层：query → filters → 条件 → 取值列表。
MAX_DEPTH = 6


def load_json(text: str) -> Any:
    """读取模型输出的 JSON，容忍代码块包裹。"""

    body = text.strip()
    if len(body) >= 6 and body.startswith("```") and body.endswith("```"):
        body = body[3:-3].removeprefix("json").strip()
    return json.loads(body)


def _too_deep(value: Any, depth: int = 0) -> bool:
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        return False
    return depth >= MAX_DEPTH or any(_too_deep(v, depth + 1) for v in value)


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

    @field_validator("query")
    @classmethod
    def _shallow(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if _too_deep(value):
            raise ValueError("query 嵌套过深")
        return value

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.intent in ("query", "attribution") and self.query is None:
            raise ValueError(f"intent 为 {self.intent} 时必须给出 query")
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
            # 只有显式的 null 才表示去掉，写错的条件留给校验报错。
            added = [
                f
                for f in new
                if not (
                    "value" in f and f["value"] is None and set(f) <= {"dimension", "op", "value"}
                )
            ]
            merged["filters"] = kept + added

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
            if dims == [TIME] and previous.get("dimensions") != dims:
                # 从对比或排行改看趋势时，按时间先后排列。
                merged["order_by"] = []
    if "limit" not in patch and "dimensions" in patch:
        if patch["dimensions"] != previous.get("dimensions"):
            merged.pop("limit", None)
    return merged
