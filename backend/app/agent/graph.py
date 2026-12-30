"""骨架验证图：假数据、一次中断和恢复。"""

from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import interrupt

from app.core.clock import Clock
from app.core.model import ModelClient


class VerifyState(TypedDict):
    """图状态保持最小，不放身份和提示词。"""

    messages: Annotated[list[Any], add_messages]
    question: str
    metric: str


def _last_user_text(messages: list[Any]) -> str:
    for message in reversed(messages):
        content = getattr(message, "content", None)
        role = getattr(message, "type", None) or getattr(message, "role", None)
        if role in {"human", "user"} and isinstance(content, str) and content.strip():
            return content.strip()
    return "验证骨架"


def build_verify_graph(
    model: ModelClient,
    clock: Clock,
    checkpointer: BaseCheckpointSaver,
):
    """编译验证图。节点直接调用 core 模型接口，不走聊天模型封装。"""

    async def ingest(state: VerifyState, config: RunnableConfig) -> dict[str, str]:
        question = _last_user_text(state.get("messages") or [])
        summary = await model.complete(question)
        await adispatch_custom_event(
            "content_block",
            {
                "id": f"evidence-{uuid4()}",
                "kind": "evidence",
                "title": "假数据依据",
                "body": summary,
                "extra": {"source": "fake-model"},
            },
            config=config,
        )
        return {"question": question}

    async def clarify(state: VerifyState, config: RunnableConfig) -> dict[str, str]:
        # 澄清节点只做中断，写操作放到后续节点，避免恢复时重复执行。
        answer = interrupt(
            {
                "reason": "clarification",
                "message": "请确认本次验证使用的指标名称",
                "responseSchema": {
                    "type": "object",
                    "properties": {
                        "metric": {"type": "string", "title": "指标名称"},
                    },
                    "required": ["metric"],
                },
            }
        )
        metric = "GMV"
        if isinstance(answer, dict):
            if answer.get("__agui_cancelled__"):
                metric = "已取消"
            else:
                raw = answer.get("metric")
                if isinstance(raw, str) and raw.strip():
                    metric = raw.strip()
        elif isinstance(answer, str) and answer.strip():
            metric = answer.strip()
        return {"metric": metric}

    async def finish(state: VerifyState, config: RunnableConfig) -> dict[str, str]:
        now = clock.now().isoformat()
        metric = state.get("metric") or "GMV"
        question = state.get("question") or "验证骨架"
        await adispatch_custom_event(
            "content_block",
            {
                "id": f"conclusion-{uuid4()}",
                "kind": "conclusion",
                "title": "验证结论",
                "body": f"已根据「{question}」完成骨架验证，确认指标为 {metric}。",
                "extra": {"metric": metric, "checkedAt": now},
            },
            config=config,
        )
        return {}

    builder = StateGraph(VerifyState)
    builder.add_node("ingest", ingest)
    builder.add_node("clarify", clarify)
    builder.add_node("finish", finish)
    builder.add_edge(START, "ingest")
    builder.add_edge("ingest", "clarify")
    builder.add_edge("clarify", "finish")
    builder.add_edge("finish", END)
    return builder.compile(checkpointer=checkpointer)
