"""回归集的题目格式和加载。"""

from datetime import date
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

HERE = Path(__file__).parent
CASES = HERE / "regression.yaml"

# 评测自己维护的指标和维度清单，不从语义层读取。
# 指标 -> (中文名, 单位类型, 单位)
METRICS: dict[str, tuple[str, str, str]] = {
    "gmv": ("GMV", "money", "元"),
    "paid_orders": ("支付订单数", "count", "单"),
    "units_sold": ("销量", "count", "件"),
    "aov": ("客单价", "money", "元"),
    "visitors": ("访客数", "count", "人"),
    "conversion_rate": ("转化率", "ratio", "%"),
    "refund_amount": ("退款金额", "money", "元"),
    "refund_rate": ("退款率", "ratio", "%"),
    "ad_spend": ("广告花费", "money", "元"),
    "ad_roi": ("广告投产比", "multiple", "倍"),
}
DIM_NAMES = {
    "time": "时间",
    "region": "区域",
    "channel": "渠道",
    "category": "品类",
    "product": "商品",
}
DIMENSIONS = tuple(DIM_NAMES)
# 默认模拟数据的覆盖范围。
DATA_START, DATA_END = date(2026, 10, 1), date(2026, 12, 29)
NO_PRODUCT = {"visitors", "conversion_rate", "ad_spend", "ad_roi"}
CHANNELS = {"app": "App", "mini_program": "小程序", "web": "网页"}
REGIONS = {"east": "华东", "south": "华南", "north": "华北", "southwest": "西南"}

CATEGORIES = {
    "basic": "基础查询",
    "time": "相对时间",
    "breakdown": "维度拆分",
    "compare": "环比",
    "rank": "排行",
    "follow_up": "追问",
    "clarify": "澄清",
    "reject": "拒答",
    "forbidden": "越权",
    "coverage": "数据覆盖不足",
    "template": "模板",
}

Category = Literal[
    "basic",
    "time",
    "breakdown",
    "compare",
    "rank",
    "follow_up",
    "clarify",
    "reject",
    "forbidden",
    "coverage",
    "template",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Rank(_Strict):
    by: str
    order: Literal["desc", "asc"] = "desc"
    top: int = Field(ge=1, le=100)
    # 问“哪个最高/最低”时，只取第一名，或按该指标任一方向列出全部，都算对。
    full_ok: bool = False


class Expect(_Strict):
    """期望的查询语义。时间一律写具体日期。"""

    metrics: list[str] = Field(min_length=1)
    dims: list[str] = []
    where: dict[str, list[str]] = {}
    start: date
    end: date
    grain: Literal["day", "week", "month"] = "day"
    compare: bool = False
    rank: Rank | None = None

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if self.start > self.end:
            raise ValueError("开始日期晚于结束日期")
        if len(set(self.metrics)) != len(self.metrics) or len(set(self.dims)) != len(self.dims):
            raise ValueError("指标或维度重复")
        if set(self.metrics) - METRICS.keys() or {*self.dims, *self.where} - set(DIMENSIONS):
            raise ValueError("未知的指标或维度")
        if "time" in self.where or any(not v for v in self.where.values()):
            raise ValueError("筛选条件不合法")
        if set(self.where.get("channel", [])) - CHANNELS.keys():
            raise ValueError("渠道筛选写编码")
        if set(self.where.get("region", [])) - set(REGIONS.values()):
            raise ValueError("未知区域")
        if {*self.dims, *self.where} & {"category", "product"} and NO_PRODUCT & set(self.metrics):
            raise ValueError("该指标没有商品粒度")
        if self.grain != "day" and "time" not in self.dims:
            raise ValueError("时间粒度需要 time 维度")
        if self.rank and (self.rank.by not in self.metrics or not self.dims):
            raise ValueError("排行需要维度和本次查询的指标")
        return self


class Case(_Strict):
    id: str = Field(pattern=r"^[a-z_]+-\d{2}$")
    category: Category
    user: Literal["hq", "east", "south", "north", "southwest"] = "hq"
    # 追问题的上文，按顺序先问。
    history: list[str] = []
    question: str = Field(min_length=2)
    outcome: Literal["answer", "clarify", "rejected", "forbidden"] = "answer"
    expect: Expect | None = None
    notice: bool = False

    @property
    def scope(self) -> str:
        return "all" if self.user == "hq" else self.user

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if not self.id.startswith(self.category + "-"):
            raise ValueError("编号应以类别开头")
        if (self.expect is not None) != (self.outcome in ("answer", "clarify")):
            raise ValueError("只有需要回答的题写 expect")
        if self.outcome == "clarify" and self.expect and len(self.expect.metrics) != 1:
            raise ValueError("澄清题只选一个指标")
        if self.outcome == "forbidden" and self.user == "hq":
            raise ValueError("越权题必须用区域账号")
        if self.user != "hq" and self.expect:
            if "region" in {*self.expect.dims, *self.expect.where}:
                raise ValueError("区域账号的范围由只读身份决定，不写 region")
        if self.notice and self.expect is None:
            raise ValueError("覆盖提示需要查询")
        if (self.category == "follow_up") != bool(self.history):
            raise ValueError("追问题且只有追问题写 history")
        return self


class Suite(_Strict):
    today: date
    data_start: date
    cases: list[Case]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        ids = [c.id for c in self.cases]
        asks = [(c.user, tuple(c.history), c.question) for c in self.cases]
        if len(set(ids)) != len(ids) or len(set(asks)) != len(asks):
            raise ValueError("题目编号或问法重复")
        if self.data_start != DATA_START or self.today.toordinal() != DATA_END.toordinal() + 1:
            raise ValueError("题集日期与默认模拟数据不符")
        return self


def load_suite(path: Path = CASES) -> Suite:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    periods = raw.pop("periods", {})
    for case in raw["cases"]:
        expect = case.get("expect")
        if expect and "period" in expect:
            expect["start"], expect["end"] = periods[expect.pop("period")]
    return Suite.model_validate(raw)
