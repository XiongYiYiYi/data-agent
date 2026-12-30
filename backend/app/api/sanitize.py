"""AG-UI 请求清洗：只保留会话号、最后一条用户消息和恢复内容。"""

from typing import Annotated, Any

from ag_ui.core import ResumeEntry, RunAgentInput, TextPart, UserMessage
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

MAX_ID_LENGTH = 128
MAX_INPUT_LENGTH = 2000
MAX_METRIC_LENGTH = 64
ID_PATTERN = r"^[A-Za-z0-9_.:-]+$"

Identifier = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)
]


class InvalidRunInputError(ValueError):
    """请求内容不符合约定。"""


class _Identifiers(BaseModel):
    values: list[Identifier]


class ResumePayload(BaseModel):
    """澄清恢复内容。问答流程必须给出候选指标，验证流程省略时使用默认值。"""

    model_config = ConfigDict(extra="forbid")

    metric: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_METRIC_LENGTH),
        ]
        | None
    ) = None


def parse_run_input(body: Any) -> RunAgentInput:
    """只从原始请求体里取允许的字段，其余字段不参与校验也不向后传递。"""

    if not isinstance(body, dict):
        raise InvalidRunInputError("请求体必须是 JSON 对象")
    messages = body.get("messages")
    if isinstance(messages, list):
        # 只校验最后一条用户消息，客户端回传的历史一律忽略。
        messages = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"][-1:]
    picked = {
        "threadId": body.get("threadId"),
        "runId": body.get("runId"),
        "messages": messages,
        "resume": body.get("resume"),
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    try:
        parsed = RunAgentInput.model_validate(picked)
    except ValidationError as exc:
        raise InvalidRunInputError("请求不符合 AG-UI 输入格式") from exc
    return sanitize_run_input(parsed)


def message_text(message: UserMessage) -> str:
    """取出用户消息的纯文本。"""

    if isinstance(message.content, str):
        return message.content
    parts = [part.text for part in message.content if isinstance(part, TextPart)]
    if len(parts) != len(message.content):
        raise InvalidRunInputError("只支持文本消息")
    return "".join(parts)


def _check_text(value: str) -> None:
    if "\x00" in value:
        raise InvalidRunInputError("输入包含非法字符")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InvalidRunInputError("输入包含非法字符") from exc


def _clean_resume(entry: ResumeEntry) -> ResumeEntry:
    if entry.status == "cancelled":
        return ResumeEntry(interrupt_id=entry.interrupt_id, status="cancelled")
    raw = entry.payload if entry.payload is not None else {}
    if not isinstance(raw, dict):
        raise InvalidRunInputError("恢复内容必须是对象")
    try:
        payload = ResumePayload.model_validate(raw)
    except ValidationError as exc:
        raise InvalidRunInputError("恢复内容不合法") from exc
    metric = payload.metric or ""
    _check_text(metric)
    # 固定传非空对象，避免 LangGraph 把空值或空字典当成其他恢复形式。
    return ResumeEntry(
        interrupt_id=entry.interrupt_id, status="resolved", payload={"metric": metric}
    )


def sanitize_run_input(payload: RunAgentInput) -> RunAgentInput:
    """丢弃客户端状态、工具、上下文和 forwardedProps。"""

    last_user = next((m for m in reversed(payload.messages) if isinstance(m, UserMessage)), None)
    resume = list(payload.resume or [])
    ids = [payload.thread_id, payload.run_id, *(entry.interrupt_id for entry in resume)]
    if last_user is not None:
        ids.append(last_user.id)
    try:
        _Identifiers(values=ids)
    except ValidationError as exc:
        raise InvalidRunInputError(
            f"编号只能包含字母、数字和 _.:-，长度不超过 {MAX_ID_LENGTH}"
        ) from exc

    messages: list[Any] = []
    if last_user is not None:
        content = message_text(last_user)
        _check_text(content)
        if not content.strip():
            raise InvalidRunInputError("消息不能为空")
        if len(content) > MAX_INPUT_LENGTH:
            raise InvalidRunInputError(f"消息长度不能超过 {MAX_INPUT_LENGTH}")
        messages.append(UserMessage(id=last_user.id, content=content))

    return RunAgentInput(
        thread_id=payload.thread_id,
        run_id=payload.run_id,
        messages=messages,
        resume=[_clean_resume(entry) for entry in resume] or None,
        state={},
        tools=[],
        context=[],
        forwarded_props={},
    )
