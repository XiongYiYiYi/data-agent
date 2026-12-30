"""按规则应答的演示模型，供本地演示和端到端测试走通主要流程。

只读取提示词里的维度取值、上一轮查询和要点编号，输出仍经过与真实模型相同的校验。
"""

import asyncio
import json
import re
from collections.abc import Sequence
from typing import Any

from app.core.model import ChatMessage, ModelError, ModelReply
from app.modules.analysis.clarify import DEFAULT_OPTIONS
from app.modules.retrieval.recall import PERIOD_WORDS, Lexicon, Retriever, normalize
from app.modules.semantic.catalog import TIME, load_catalog

# 用来演示停止和执行出错的触发词。
SLOW_WORD = "慢速演示"
ERROR_WORD = "故障演示"
SLOW_SECONDS = 20.0

_UNSUPPORTED = re.compile("毛利|利润|库存|复购|城市|预测|同比|为什么|原因|占比|天气")
_VAGUE = re.compile("表现|情况|怎么样|如何|看看|哪个|最好")
_FOLLOW = re.compile("^那|呢[?？。]*$|换成|改成|改为|拆开|拆分|只看|再看|看看每|和上期")
_TREND = re.compile("趋势|走势|每天|每日|按天|逐日")
_COMPARE = re.compile("环比|上期|变化|涨|跌|下降|增长")
_RANK = re.compile("排名|排行|最高|最低|最多|最少|前\\d+")
_OVERVIEW = re.compile("经营情况|经营概览|整体数据|经营状况")
_OVERVIEW_METRICS = ["gmv", "paid_orders", "aov", "visitors", "conversion_rate"]

_DIM_LINE = re.compile(r"^- (\w+)：[^，\n]+，取值：(.+)$", re.M)
_PREVIOUS = re.compile(r"^上一轮查询：(.+)$", re.M)
_CHOSEN = re.compile(r'metrics 只包含 "(\w+)"')
_FACT = re.compile(r"^(f\d+): ", re.M)


def _unsupported(message: str) -> dict[str, Any]:
    return {"intent": "unsupported", "message": message}


class DemoChatModel:
    name = "fake"

    def __init__(self, slow_seconds: float = SLOW_SECONDS) -> None:
        self._slow = slow_seconds
        self._catalog = load_catalog()
        self._retriever = Retriever(self._catalog)
        self._dims = Lexicon(
            (w, k)
            for k, d in self._catalog.dimensions.items()
            if k != TIME
            for w in (d.name, *d.aliases)
            if len(w) > 1
        )
        self._periods = Lexicon((w, k) for k, words in PERIOD_WORDS.items() for w in words)

    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply:
        system, question = messages[0].content, messages[1].content
        if '{"facts"' in system:
            reply: dict[str, Any] = {"facts": _FACT.findall(question)[:3]}
        elif messages[-1].content.startswith("上面的输出无法执行"):
            reply = _unsupported("演示模型无法修正这个查询，请换一种指标和维度的组合。")
        else:
            if ERROR_WORD in question:
                raise ModelError("演示用的模型故障")
            if SLOW_WORD in question:
                await asyncio.sleep(self._slow)
            chosen = _CHOSEN.search(messages[-1].content) if len(messages) > 2 else None
            reply = self._parse(system, question, chosen.group(1) if chosen else None)
        return ModelReply(json.dumps(reply, ensure_ascii=False))

    def _filters(self, system: str, question: str) -> list[dict[str, Any]]:
        values = {d: v.split("、") for d, v in _DIM_LINE.findall(system)}
        lexicon = Lexicon(
            (v, f"{d}:{v}") for d, items in values.items() for v in items if len(v) > 1
        )
        found: dict[str, list[str]] = {}
        for hit in lexicon.match(question):
            dim, value = hit.split(":", 1)
            found.setdefault(dim, []).append(value)
        return [
            {"dimension": d, "op": "eq", "value": v[0]}
            if len(v) == 1
            else {"dimension": d, "op": "in", "value": v}
            for d, v in found.items()
        ]

    def _parse(self, system: str, question: str, chosen: str | None) -> dict[str, Any]:
        text = normalize(question)
        if _UNSUPPORTED.search(text):
            return _unsupported("这个问题超出了当前支持的指标和分析方式。")
        metrics = [chosen] if chosen else self._retriever.recall(question).metrics
        if not metrics and _OVERVIEW.search(text):
            metrics = _OVERVIEW_METRICS
        periods = self._periods.match(question)
        filters = self._filters(system, question)
        single = {f["dimension"] for f in filters if f["op"] == "eq"}
        dims = [d for d in self._dims.match(question) if d not in single]
        dims += [f["dimension"] for f in filters if f["op"] == "in" and f["dimension"] not in dims]
        if _TREND.search(text):
            dims = [TIME]
        dims = dims[:1]

        query: dict[str, Any] = {}
        if periods:
            query["time_range"] = {"preset": periods[0]}
        if filters:
            query["filters"] = filters
        if dims:
            query["dimensions"] = dims
        if _COMPARE.search(text):
            query["compare"] = "previous_period"

        previous = _PREVIOUS.search(system)
        if previous and not chosen and (query or metrics) and _FOLLOW.search(text):
            before = json.loads(previous.group(1))
            if metrics:
                query["metrics"] = metrics
            elif single & set(before.get("dimensions", [])) and not dims:
                query["dimensions"] = []
            self._order(query, text, (metrics or before["metrics"])[0])
            return {"intent": "query", "follow_up": True, "query": query}

        query.setdefault("time_range", {"preset": "last_7_days"})
        if not metrics:
            if not _VAGUE.search(text):
                return _unsupported("没有识别出要查询的指标，可以试试询问销售额或订单数。")
            return {
                "intent": "clarify",
                "message": "你想用哪个指标来衡量？",
                "options": list(DEFAULT_OPTIONS),
                "query": query,
            }
        query["metrics"] = metrics
        self._order(query, text, metrics[0])
        return {"intent": "query", "query": query}

    @staticmethod
    def _order(query: dict[str, Any], text: str, metric: str) -> None:
        dims = query.get("dimensions") or []
        if not dims:
            return
        if dims == [TIME]:
            query["order_by"] = []
            return
        direction = "asc" if re.search("最低|最少", text) else "desc"
        query["order_by"] = [{"field": metric, "direction": direction}]
        top = re.search(r"前(\d{1,2})", text)
        if top and int(top.group(1)):
            query["limit"] = int(top.group(1))
        elif dims == ["product"]:
            query["limit"] = 10
        elif _RANK.search(text) and re.search("哪个", text):
            query["limit"] = 1
