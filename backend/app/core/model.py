"""模型调用接口。"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol


class ModelClient(Protocol):
    """验证流程使用的文本补全入口。"""

    async def complete(self, prompt: str) -> str:
        """根据提示词返回文本。"""
        ...


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class ModelReply:
    """一次对话调用的结果和用量。cost 的币种与配置的单价一致。"""

    text: str
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal(0)
    attempts: int = 1

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ModelError(Exception):
    """模型调用失败。信息只含状态码或异常类型，不含密钥和响应正文。"""


class ChatModel(Protocol):
    """问答流程使用的对话模型，要求返回 JSON 文本。"""

    @property
    def name(self) -> str: ...

    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply: ...
