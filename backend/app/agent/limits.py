"""单次执行的上限和带记账的模型调用。"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.core.model import ChatMessage, ChatModel, ModelReply
from app.modules.runtime.runlog import RunRecorder


@dataclass(frozen=True)
class Limits:
    """单次执行的上限。"""

    max_steps: int = 12
    timeout: float = 45.0
    max_cost: Decimal = Decimal("0.1")


class LimitError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


async def recorded_chat(
    model: ChatModel,
    recorder: RunRecorder,
    name: str,
    messages: Sequence[ChatMessage],
    spent: Decimal,
    limit: Decimal,
) -> ModelReply:
    if spent >= limit:
        raise LimitError("max_cost", "本次分析的费用已达上限，已停止。请简化问题后重试。")
    async with recorder.step("model", name, model=model.name) as step:
        reply = await model.chat(messages)
        recorder.add_usage(reply.tokens, reply.cost)
        step.detail |= {
            "input_tokens": reply.input_tokens,
            "cached_tokens": reply.cached_tokens,
            "output_tokens": reply.output_tokens,
            "cost": reply.cost,
            "attempts": reply.attempts,
        }
    return reply
