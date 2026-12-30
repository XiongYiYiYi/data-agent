"""骨架验证图：假数据、一次中断和恢复。"""

from typing import Annotated, Any, NotRequired, TypedDict

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import interrupt

from app.core.clock import Clock
from app.core.model import ModelClient

DEFAULT_METRIC = "GMV"
# 只有这些字段可以出现在发给浏览器的状态快照里。
PUBLIC_STATE_KEYS = ("question", "metric")


class VerifyState(TypedDict):
    """图状态保持最小，不放身份和提示词。"""

    messages: Annotated[list[Any], add_messages]
    question: NotRequired[str]
    metric: NotRequired[str]


def _last_user_message(messages: list[Any]) -> tuple[str, str]:
    for message in reversed(messages):
        content = getattr(message, "content", None)
        if getattr(message, "type", None) == "human" and isinstance(content, str):
            return str(getattr(message, "id", "") or ""), content.strip()
    raise ValueError("缺少用户消息")


def _block_id(kind: str, state: VerifyState) -> str:
    # 同一轮同类内容块编号固定，失败重试时按编号幂等写入。
    turn_id, _ = _last_user_message(state["messages"])
    return f"{turn_id}:{kind}"


def build_verify_graph(
    model: ModelClient,
    clock: Clock,
    checkpointer: BaseCheckpointSaver,
):
    """编译验证图。节点直接调用 core 模型接口，不走聊天模型封装。"""

    async def ingest(state: VerifyState, config: RunnableConfig) -> dict[str, str]:
        _, question = _last_user_message(state["messages"])
        summary = await model.complete(question)
        await adispatch_custom_event(
            "content_block",
            {
                "id": _block_id("evidence", state),
                "kind": "evidence",
                "title": "假数据依据",
                "body": summary,
                "extra": {"source": "fake-model"},
            },
            config=config,
        )
        return {"question": question}

    async def clarify(state: VerifyState) -> dict[str, str]:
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
        if isinstance(answer, dict):
            if answer.get("__agui_cancelled__"):
                return {"metric": "已取消"}
            raw = answer.get("metric")
            if isinstance(raw, str) and raw.strip():
                return {"metric": raw.strip()}
        return {}

    async def finish(state: VerifyState, config: RunnableConfig) -> dict[str, str]:
        now = clock.now().isoformat()
        metric = state.get("metric") or DEFAULT_METRIC
        question = state.get("question", "")
        await adispatch_custom_event(
            "content_block",
            {
                "id": _block_id("conclusion", state),
                "kind": "conclusion",
                "title": "验证结论",
                "body": f"已根据「{question}」完成骨架验证，确认指标为 {metric}。",
                "extra": {"metric": metric, "checkedAt": now},
            },
            config=config,
        )
        # 清空本轮指标，避免带入下一轮。
        return {"metric": ""}

    builder = StateGraph(VerifyState)
    builder.add_node("ingest", ingest)
    builder.add_node("clarify", clarify)
    builder.add_node("finish", finish)
    builder.add_edge(START, "ingest")
    builder.add_edge("ingest", "clarify")
    builder.add_edge("clarify", "finish")
    builder.add_edge("finish", END)
    return builder.compile(checkpointer=checkpointer)
