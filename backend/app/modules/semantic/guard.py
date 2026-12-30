"""自然语言提问的范围检查，补上查询描述表达不了的越权意图。"""

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from app.modules.identity.catalog import REGIONS, Identity
from app.modules.semantic.catalog import REGION
from app.modules.semantic.query import ScopeError

_AREA = "(区域|地区|大区|片区)"
_HQ = re.compile(
    "|".join(
        [
            "全国",
            "全网",
            "全公司",
            "整个公司",
            "公司(的)?(整体|总|全部|层面|大盘|平均|均值)",
            "公司的",
            "(占|在)(我们)?公司",
            "占(整体|总体|大盘|总gmv|总销售|总成交|总量|全体)",
            "集团",
            "总部",
            "全域",
            "全站",
            "跨区",
            f"(所有|全部|各个|每个|其他|其它|别的|其余|四大|四个|4个|哪些|哪个|各){_AREA}",
            f"{_AREA}(间|之间|对比|排名|排行)",
            "nationwide",
            "national",
            "headquarter",
            "allregions",
            "companywide",
            "company-wide",
        ]
    )
)


def _deny(region: str) -> ScopeError:
    return ScopeError("out_of_scope", f"当前账号只能查看{region}的数据，不能查看其他区域或总部汇总")


def check_question_scope(identity: Identity, question: str) -> None:
    """区域账号问总部汇总、全国总量、占全国比例或其他区域时拒绝。"""

    region = identity.region_name
    if region is None:
        return
    text = "".join(unicodedata.normalize("NFKC", question).lower().split())
    others = [name for name in REGIONS.values() if name != region]
    if _HQ.search(text) or any(name in text for name in others):
        raise _deny(region)


def check_raw_scope(identity: Identity, query: Mapping[str, Any]) -> None:
    """在结构校验之前检查范围，避免格式有误的越权查询进入修正流程。"""

    region = identity.region_name
    if region is None:
        return
    dims = query.get("dimensions")
    if dims == REGION or (isinstance(dims, list) and REGION in dims):
        raise _deny(region)
    filters = query.get("filters")
    if isinstance(filters, Mapping):
        filters = [{"dimension": k, "value": v} for k, v in filters.items()]
    for item in filters if isinstance(filters, list) else []:
        if not isinstance(item, Mapping) or item.get("dimension") != REGION:
            continue
        for value in (item.get("value"), item.get("values")):
            values = value if isinstance(value, list) else [value]
            if any(v is not None and v != region for v in values):
                raise _deny(region)
