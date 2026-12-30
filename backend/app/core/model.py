"""模型调用接口。第 1 步只使用假实现。"""

from typing import Protocol


class ModelClient(Protocol):
    """OpenAI 兼容模型的统一入口。"""

    async def complete(self, prompt: str) -> str:
        """根据提示词返回文本。"""
        ...
