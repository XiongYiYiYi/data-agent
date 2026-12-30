"""把参数填入查询模板。"""

from collections.abc import Mapping
from typing import Any

from app.modules.semantic.catalog import Catalog
from app.modules.semantic.query import PRESETS, QueryError, QuerySpec, parse_query


def _fill(node: Any, values: Mapping[str, str]) -> Any:
    if isinstance(node, dict):
        return {k: _fill(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill(v, values) for v in node]
    if isinstance(node, str) and node.startswith("{") and node.endswith("}"):
        return values[node[1:-1]]
    return node


def render_template(catalog: Catalog, key: str, args: Mapping[str, str] | None = None) -> QuerySpec:
    """只生成查询描述，执行时仍走 SemanticService.run 的校验。"""

    template = catalog.templates.get(key)
    if template is None:
        raise QueryError(
            "unknown_template", f"没有查询模板 {key}，可用：{'、'.join(catalog.templates)}"
        )
    args = args or {}
    extra = set(args) - set(template.params)
    if extra:
        raise QueryError(
            "invalid_param", f"模板 {template.name} 没有参数 {'、'.join(sorted(extra))}"
        )
    choices = {"metric": catalog.metrics, "dimension": catalog.dimensions, "period": PRESETS}
    values: dict[str, str] = {}
    for name, param in template.params.items():
        value = args.get(name, param.default)
        if value not in choices[param.type]:
            raise QueryError(
                "invalid_param",
                f"参数 {name} 的值 {value} 不合法，可选：{'、'.join(choices[param.type])}",
            )
        values[name] = value
    return parse_query(_fill(template.query, values))
