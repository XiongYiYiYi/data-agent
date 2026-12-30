"""模型假实现。第 1 步不调用真实模型。"""


class FakeModelClient:
    """返回固定中文文本，便于验证编排。"""

    async def complete(self, prompt: str) -> str:
        cleaned = prompt.strip() or "空问题"
        return f"假模型已收到：{cleaned}"
