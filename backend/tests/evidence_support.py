"""取证测试共用的数据和请求。"""

import inspect
import json
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any

from app.core.model import ChatMessage, ModelReply
from app.infra.demo_model import DemoChatModel
from app.modules.analysis.attribution import AttrRequest
from app.modules.analysis.decompose import AttrMetric
from app.modules.identity.catalog import REGIONS
from app.modules.semantic.query import DateRange
from tests.detection_support import target_of
from tests.simulator_support import gen

WINDOW = DateRange(
    start=gen.DEFAULT_TODAY - timedelta(days=7), end=gen.DEFAULT_TODAY - timedelta(1)
)
LABELS = {"app": "App", "mini_program": "小程序", "web": "网页"}


def trimmed(seed: int = gen.DEFAULT_SEED, scenario: str = "default") -> Any:
    """只保留基期和本期用得到的数据。"""

    data = gen.generate(seed, scenario=scenario)
    first = WINDOW.start - timedelta(days=28)
    t = data.tables
    t["biz.orders"] = [r for r in t["biz.orders"] if r[5] and r[5] >= first]
    t["biz.order_items"] = [r for r in t["biz.order_items"] if r[5] and r[5] >= first]
    kept = {r[0] for r in t["biz.order_items"]}
    t["biz.refunds"] = [r for r in t["biz.refunds"] if r[1] in kept]
    t["biz.quality_feedback"] = [r for r in t["biz.quality_feedback"] if r[3] in kept]
    for name in ("biz.traffic_daily", "biz.ad_spend_daily", "biz.inventory_daily"):
        t[name] = [r for r in t[name] if r[0] >= first]
    return data


def request_for(anomaly: Any, metric: AttrMetric | None = None) -> AttrRequest:
    kind, obj = target_of(anomaly)
    filters = {"region": REGIONS[anomaly.region]}
    if kind != "region":
        filters[kind] = LABELS.get(obj, obj)
    chosen: AttrMetric = metric or ("refund_rate" if anomaly.kind == "quality_issue" else "gmv")
    return AttrRequest(chosen, WINDOW, filters)


STAGES = {
    "hypothesize": '"hypotheses"',
    "investigate": '"status"',
    "infer": '"reason"',
    "review": '"verdict"',
}


class Scripted:
    """按提示词里的标记应答，其余交给演示模型。"""

    name = "fake"

    def __init__(self, cost: Decimal = Decimal(0), **script: Any) -> None:
        self.demo = DemoChatModel()
        self.script = script
        self.cost = cost
        self.calls: list[tuple[str, str]] = []

    def seen(self, stage: str) -> list[str]:
        return [body for s, body in self.calls if s == stage]

    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply:
        system, body = messages[0].content, messages[1].content
        stage = next((k for k, mark in STAGES.items() if mark in system), "parse")
        self.calls.append((stage, body))
        reply = self.script.get(stage)
        if isinstance(reply, list):
            reply = reply.pop(0) if reply else None
        if callable(reply):
            reply = reply(body)
        if isinstance(reply, BaseException):
            raise reply
        if inspect.isawaitable(reply):
            reply = await reply
        if reply is None:
            text = (await self.demo.chat(messages)).text
        else:
            text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return ModelReply(text, input_tokens=10, output_tokens=5, cost=self.cost)
