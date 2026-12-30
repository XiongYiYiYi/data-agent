"""模型的假实现和 OpenAI 兼容实现。"""

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.model import ChatMessage, ModelError, ModelReply
from app.infra.settings import Settings

MILLION = Decimal(1_000_000)
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}


class FakeModelClient:
    """返回固定中文文本，便于验证编排。"""

    async def complete(self, prompt: str) -> str:
        cleaned = prompt.strip() or "空问题"
        return f"假模型已收到：{cleaned}"


class FakeChatModel:
    """按脚本依次返回内容，不访问网络。没有脚本时一律拒答。"""

    name = "fake"

    def __init__(
        self,
        replies: Sequence[Any] | Callable[[Sequence[ChatMessage]], Any] = (),
        cost: Decimal = Decimal(0),
    ) -> None:
        self._handler = replies if callable(replies) else None
        self._replies = [] if callable(replies) else list(replies)
        self._cost = cost
        self.calls: list[list[ChatMessage]] = []

    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply:
        self.calls.append(list(messages))
        if self._handler:
            reply = self._handler(messages)
        elif self._replies:
            reply = self._replies.pop(0)
        else:
            reply = {"intent": "unsupported", "message": "当前使用假模型，尚未启用真实模型。"}
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return ModelReply(text, input_tokens=10, output_tokens=5, cost=self._cost)


@dataclass(frozen=True)
class Pricing:
    """每百万 token 的单价。"""

    input: Decimal
    cached_input: Decimal
    output: Decimal

    def cost(self, input_tokens: int, cached: int, output_tokens: int) -> Decimal:
        total = (input_tokens - cached) * self.input + cached * self.cached_input
        return (total + output_tokens * self.output) / MILLION


class _Details(BaseModel):
    cached_tokens: int | None = Field(default=None, ge=0)


class _Usage(BaseModel):
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    prompt_tokens_details: _Details | None = None
    prompt_cache_hit_tokens: int | None = Field(default=None, ge=0)


class _Message(BaseModel):
    content: str | None = None


class _Choice(BaseModel):
    message: _Message
    finish_reason: str | None = None


class _Completion(BaseModel):
    choices: list[_Choice] = Field(min_length=1)
    # 缺少用量就无法控制成本，按失败处理。
    usage: _Usage


class OpenAIChatModel:
    """调用 OpenAI 兼容的 /chat/completions。"""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        pricing: Pricing,
        timeout: float = 20.0,
        max_retries: int = 2,
        max_tokens: int = 800,
        reasoning_effort: str = "",
        backoff: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._model = model
        self._pricing = pricing
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff = backoff
        self._params: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        if reasoning_effort:
            self._params["reasoning_effort"] = reasoning_effort
        if reasoning_effort in ("", "none"):
            self._params["temperature"] = 0
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    @property
    def name(self) -> str:
        return self._model

    async def aclose(self) -> None:
        await self._http.aclose()

    async def chat(self, messages: Sequence[ChatMessage]) -> ModelReply:
        body = self._params | {
            "messages": [{"role": m.role, "content": m.content} for m in messages]
        }
        failure = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                await asyncio.sleep(self._backoff * 2 ** (attempt - 1))
            try:
                # 服务端排队时会持续发送空行，需要限制整次请求的时长。
                async with asyncio.timeout(self._timeout):
                    response = await self._http.post("/chat/completions", json=body)
            except (TimeoutError, httpx.TransportError) as exc:
                failure = type(exc).__name__
                continue
            except httpx.HTTPError as exc:
                raise ModelError(f"模型调用失败：{type(exc).__name__}") from None
            if response.status_code in RETRY_STATUSES:
                failure = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                raise ModelError(f"模型调用失败：HTTP {response.status_code}")
            try:
                done = _Completion.model_validate_json(response.content)
            except ValidationError:
                raise ModelError("模型响应格式不正确") from None
            choice = done.choices[0]
            if choice.finish_reason == "insufficient_system_resource":
                failure = choice.finish_reason
                continue
            return self._reply(done, attempt + 1)
        raise ModelError(f"模型调用失败：{failure}")

    def _reply(self, done: _Completion, attempts: int) -> ModelReply:
        usage = done.usage
        details = usage.prompt_tokens_details
        cached = (details.cached_tokens if details else None) or usage.prompt_cache_hit_tokens or 0
        cached = min(cached, usage.prompt_tokens)
        return ModelReply(
            text=done.choices[0].message.content or "",
            input_tokens=usage.prompt_tokens,
            cached_tokens=cached,
            output_tokens=usage.completion_tokens,
            cost=self._pricing.cost(usage.prompt_tokens, cached, usage.completion_tokens),
            attempts=attempts,
        )


def build_chat_model(settings: Settings) -> OpenAIChatModel:
    """按配置创建真实模型客户端。"""

    deepseek = urlsplit(settings.model_base_url).hostname == "api.deepseek.com"
    # DeepSeek 的密钥不发给其他服务商。
    keys = [settings.model_api_key, settings.deepseek_api_key if deepseek else None]
    secret = next((v for k in keys if k and (v := k.get_secret_value().strip())), "")
    if not secret:
        raise RuntimeError("启用真实模型需要配置 DEEPSEEK_API_KEY 或 MODEL_API_KEY")
    effort = settings.model_reasoning_effort
    if effort is None:
        # DeepSeek 默认开启思考，问数关闭它以节省时间和费用；其他服务商不发送该参数。
        effort = "none" if deepseek else ""
    return OpenAIChatModel(
        api_key=secret,
        base_url=settings.model_base_url,
        model=settings.model_name,
        pricing=Pricing(
            settings.model_price_input,
            settings.model_price_cached_input,
            settings.model_price_output,
        ),
        timeout=settings.model_timeout_seconds,
        max_retries=settings.model_max_retries,
        max_tokens=settings.model_max_tokens,
        reasoning_effort=effort,
    )
