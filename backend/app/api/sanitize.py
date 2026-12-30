"""AG-UI 请求清洗：只保留会话号、最后一条用户消息和恢复内容。"""

from ag_ui.core import RunAgentInput


def _is_user_message(message: object) -> bool:
    role = getattr(message, "role", None)
    return role == "user"


def sanitize_run_input(payload: RunAgentInput) -> RunAgentInput:
    """丢弃客户端状态、工具、上下文和 forwardedProps。"""

    last_user = None
    for message in reversed(payload.messages or []):
        if _is_user_message(message):
            last_user = message
            break
    return RunAgentInput(
        thread_id=payload.thread_id,
        run_id=payload.run_id,
        protocol_version=payload.protocol_version,
        parent_run_id=payload.parent_run_id,
        messages=[last_user] if last_user is not None else [],
        resume=payload.resume,
        state={},
        tools=[],
        context=[],
        forwarded_props={},
    )
