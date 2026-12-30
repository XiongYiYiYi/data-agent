"""OpenAI 兼容客户端：用量、成本、超时和重试。不访问网络。"""

import asyncio
import json
import os
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.model import ChatMessage, ModelError
from app.infra.model import OpenAIChatModel, Pricing, build_chat_model
from app.infra.settings import Settings

MESSAGES = [ChatMessage("user", "你好")]
PRICING = Pricing(Decimal(2), Decimal("0.04"), Decimal(8))


def completion(**usage: Any) -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500, **usage},
    }


def client(handler: Callable[[httpx.Request], Any], **kw: Any) -> OpenAIChatModel:
    return OpenAIChatModel(
        api_key="test-key",
        base_url="https://model.test/v1/",
        model="m1",
        pricing=PRICING,
        backoff=0,
        transport=httpx.MockTransport(handler),
        **kw,
    )


@pytest.mark.parametrize(
    "usage",
    [{"prompt_tokens_details": {"cached_tokens": 400}}, {"prompt_cache_hit_tokens": 400}],
)
async def test_usage_and_cost(usage: dict[str, Any]) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=completion(**usage))

    reply = await client(handler, reasoning_effort="none").chat(MESSAGES)
    assert (reply.text, reply.tokens, reply.cached_tokens) == ("{}", 1500, 400)
    # (600*2 + 400*0.04 + 500*8) / 1e6
    assert reply.cost == Decimal("0.005216")
    assert str(seen[0].url) == "https://model.test/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer test-key"
    body = json.loads(seen[0].content)
    assert body["model"] == "m1" and body["reasoning_effort"] == "none"
    assert body["response_format"] == {"type": "json_object"}


async def test_retries_transient_errors() -> None:
    replies = [httpx.Response(429), httpx.Response(503), httpx.Response(200, json=completion())]
    reply = await client(lambda _: replies.pop(0)).chat(MESSAGES)
    assert reply.attempts == 3


async def test_retry_limit_and_fatal_errors() -> None:
    calls: list[int] = []

    def status(code: int) -> Callable[[httpx.Request], httpx.Response]:
        def handler(_: httpx.Request) -> httpx.Response:
            calls.append(code)
            return httpx.Response(code, text="secret test-key")

        return handler

    with pytest.raises(ModelError, match="HTTP 500") as info:
        await client(status(500), max_retries=1).chat(MESSAGES)
    assert len(calls) == 2 and "test-key" not in str(info.value)
    calls.clear()
    with pytest.raises(ModelError, match="HTTP 401"):
        await client(status(401)).chat(MESSAGES)
    assert len(calls) == 1
    with pytest.raises(ModelError, match="格式"):
        await client(lambda _: httpx.Response(200, json={"choices": []})).chat(MESSAGES)


async def test_timeout() -> None:
    calls = []

    async def slow(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        await asyncio.sleep(5)
        return httpx.Response(200, json=completion())

    with pytest.raises(ModelError, match="TimeoutError"):
        await client(slow, timeout=0.02, max_retries=1).chat(MESSAGES)
    assert len(calls) == 2


def test_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith("MODEL_") or name == "DEEPSEEK_API_KEY":
            monkeypatch.delenv(name)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    settings = Settings()
    # 只有密钥不会启用真实模型。
    assert settings.model_provider == "fake"
    assert build_chat_model(settings).name == "deepseek-flash"

    other = Settings(model_base_url="https://model.test", model_name="m2")
    with pytest.raises(RuntimeError):
        build_chat_model(other)
    other = other.model_copy(update={"model_api_key": SecretStr("k2")})
    assert build_chat_model(other).name == "m2"
