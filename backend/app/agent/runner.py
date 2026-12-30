"""复用 ag-ui-langgraph 的事件转换，并收窄发给浏览器的事件。"""

import logging
from collections.abc import AsyncIterator
from typing import Any

from ag_ui.core import (
    CustomEvent,
    EventType,
    RunAgentInput,
    RunErrorEvent,
    StateSnapshotEvent,
)
from ag_ui_langgraph import LangGraphAgent

from app.agent.graph import PUBLIC_STATE_KEYS

logger = logging.getLogger(__name__)

CONTENT_BLOCK_EVENT = "content_block"
RUN_ERROR_MESSAGE = "运行失败，请稍后重试"

_ALLOWED_EVENTS = {
    EventType.RUN_STARTED,
    EventType.RUN_FINISHED,
    EventType.STEP_STARTED,
    EventType.STEP_FINISHED,
}


def build_adapter(graph: Any) -> LangGraphAgent:
    """每次运行使用独立的适配器实例。"""

    return LangGraphAgent(
        name="verify",
        graph=graph,
        emit_raw_events=False,
        emit_interrupt_outcome=True,
        enable_legacy_on_interrupt_event=False,
    )


async def stream_events(graph: Any, payload: RunAgentInput) -> AsyncIterator[Any]:
    """只放行白名单事件。

    历史由数据库接口提供，因此不转发 MESSAGES_SNAPSHOT，
    否则只含用户消息的快照会冲掉页面上的内容块。
    """

    async for event in build_adapter(graph).run(payload):
        if event.type in _ALLOWED_EVENTS:
            yield event
        elif isinstance(event, CustomEvent) and event.name == CONTENT_BLOCK_EVENT:
            yield event
        elif isinstance(event, StateSnapshotEvent):
            snapshot = event.snapshot if isinstance(event.snapshot, dict) else {}
            public = {key: snapshot[key] for key in PUBLIC_STATE_KEYS if key in snapshot}
            yield StateSnapshotEvent(snapshot=public)
        elif isinstance(event, RunErrorEvent):
            logger.error("运行失败：%s", event.message)
            yield RunErrorEvent(message=RUN_ERROR_MESSAGE)
