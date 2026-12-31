"""对外展示的指标字典。只取语义层定义里的口径信息，不查业务数据，也不含 SQL 片段。"""

from app.core.content import ApiModel
from app.modules.semantic.catalog import Catalog, Unit


class DimensionEntry(ApiModel):
    key: str
    name: str
    description: str
    # 定义里写死的取值编码和名称，动态取值不在这里。
    values: dict[str, str]


class MetricEntry(ApiModel):
    key: str
    name: str
    description: str
    unit: Unit
    unit_label: str
    formula: str
    aliases: list[str]
    dimensions: list[str]


class Dictionary(ApiModel):
    version: str
    metrics: list[MetricEntry]
    dimensions: list[DimensionEntry]


def build_dictionary(catalog: Catalog, version: str) -> Dictionary:
    """可拆维度和公式与提示词、依据面板取自同一处。"""

    return Dictionary(
        version=version,
        metrics=[
            MetricEntry(
                key=key,
                name=m.name,
                description=m.description,
                unit=m.unit,
                unit_label=m.unit_label,
                formula=catalog.formula(key),
                aliases=list(m.aliases),
                dimensions=catalog.allowed_dimensions(key),
            )
            for key, m in catalog.metrics.items()
        ],
        dimensions=[
            DimensionEntry(
                key=key, name=d.name, description=d.description, values=dict(d.values or {})
            )
            for key, d in catalog.dimensions.items()
        ],
    )
