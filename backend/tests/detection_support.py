"""把模拟数据直接汇总成检测输入，便于在多个种子上验证。"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.modules.analysis.detection import Detection, ObjectSeries, detect, load_config
from tests.simulator_support import gen

Series = dict[tuple[str, str, str], ObjectSeries]


def series_of(data: Any) -> Series:
    names = {row[0]: row[1] for row in data.tables["biz.products"]}
    gmv: dict[tuple[str, str, str], dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    refund: dict[tuple[str, str, str], dict[date, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    for _, _, region, product, channel, day, _, _, amount in data.tables["biz.order_items"]:
        if day:
            gmv[region, "region", region][day] += amount
            gmv[region, "channel", channel][day] += amount
            gmv[region, "product", names[product]][day] += amount
    for _, _, region, product, _, _, _, day, amount in data.tables["biz.refunds"]:
        if day:
            refund[region, "product", names[product]][day] += amount
    return {k: ObjectSeries(dict(gmv[k]), dict(refund[k])) for k in {*gmv, *refund}}


def detect_at(series: Series, weeks_ago: int = 0) -> Detection:
    end = gen.DEFAULT_TODAY - timedelta(days=1 + 7 * weeks_ago)
    first = gen.DEFAULT_TODAY - timedelta(days=gen.DEFAULT_DAYS)
    return detect(load_config(), series, end - timedelta(days=6), end, first)


def target_of(anomaly: Any) -> tuple[str, str]:
    if anomaly.object_type == "product":
        return "product", gen.CATALOG[int(anomaly.object_id) - 1][0]
    return anomaly.object_type, anomaly.object_id
