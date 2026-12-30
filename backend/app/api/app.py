"""组装 FastAPI 应用。依赖由 main 注入。"""

from collections.abc import AsyncIterator, Callable
from typing import Any

from ag_ui.core import EventType, RunAgentInput
from ag_ui.encoder import EventEncoder
from ag_ui_langgraph import LangGraphAgent
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.sanitize import sanitize_run_input
from app.core.clock import Clock
from app.core.content import ContentBlock
from app.modules.identity.catalog import (
    IDENTITY_COOKIE,
    TEST_IDENTITIES,
    get_test_identity,
)
from app.modules.runtime.service import RuntimeService, ThreadAccessError


class IdentityBody(BaseModel):
    """切换测试身份。"""

    identity_id: str


def _message_text(message: object) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    return ""


def create_app(
    *,
    runtime: RuntimeService,
    clock: Clock,
    get_graph: Callable[[], Any],
    cors_origins: list[str],
    lifespan: Any = None,
) -> FastAPI:
    """创建应用。图在启动完成后才可用。"""

    app = FastAPI(title="data-agent", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def current_identity(request: Request):
        identity = get_test_identity(request.cookies.get(IDENTITY_COOKIE))
        if identity is None:
            raise HTTPException(status_code=401, detail="请先选择测试身份")
        return identity

    def current_agent() -> LangGraphAgent:
        return LangGraphAgent(
            name="verify",
            graph=get_graph(),
            emit_raw_events=False,
            emit_interrupt_outcome=True,
            enable_legacy_on_interrupt_event=False,
        )

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/identities")
    async def list_identities() -> dict[str, list[dict[str, str]]]:
        return {
            "items": [
                {
                    "id": item.id,
                    "displayName": item.display_name,
                    "role": item.role,
                }
                for item in TEST_IDENTITIES.values()
            ]
        }

    @app.post("/api/test-identity")
    async def set_identity(body: IdentityBody, response: Response) -> dict[str, str]:
        identity = get_test_identity(body.identity_id)
        if identity is None:
            raise HTTPException(status_code=400, detail="未知测试身份")
        response.set_cookie(
            IDENTITY_COOKIE,
            identity.id,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return {
            "id": identity.id,
            "displayName": identity.display_name,
            "role": identity.role,
        }

    @app.get("/api/me")
    async def me(request: Request) -> dict[str, str]:
        identity = current_identity(request)
        return {
            "id": identity.id,
            "displayName": identity.display_name,
            "role": identity.role,
        }

    @app.get("/api/threads/{thread_id}")
    async def get_thread(thread_id: str, request: Request) -> dict[str, Any]:
        identity = current_identity(request)
        try:
            return await runtime.load_thread(thread_id, identity.id)
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/agui")
    async def agui(request: Request) -> StreamingResponse:
        identity = current_identity(request)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="请求体必须是对象")
        # 先丢掉客户端状态、工具、上下文和 forwardedProps，再校验剩余字段。
        body = {
            **body,
            "state": {},
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        raw = RunAgentInput.model_validate(body)
        payload = sanitize_run_input(raw)
        if not payload.thread_id:
            raise HTTPException(status_code=400, detail="缺少会话号")
        try:
            await runtime.ensure_thread(payload.thread_id, identity.id, clock.now())
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        if payload.messages:
            last = payload.messages[-1]
            await runtime.save_message(
                payload.thread_id,
                getattr(last, "id", payload.run_id),
                "user",
                _message_text(last),
                clock.now(),
            )
        if payload.resume:
            await runtime.clear_interrupt(payload.thread_id)

        encoder = EventEncoder(accept=request.headers.get("accept") or "text/event-stream")
        request_agent = current_agent().clone()

        async def event_stream() -> AsyncIterator[str]:
            assistant_chunks: list[str] = []
            assistant_id = f"assistant-{payload.run_id}"
            async for event in request_agent.run(payload):
                event_type = getattr(event, "type", None)
                custom_name = getattr(event, "name", "")
                if event_type == EventType.CUSTOM and custom_name == "content_block":
                    value = getattr(event, "value", {}) or {}
                    block = ContentBlock.model_validate(value)
                    await runtime.save_block(payload.thread_id, block, clock.now())
                if event_type == EventType.TEXT_MESSAGE_START:
                    assistant_id = getattr(event, "message_id", assistant_id)
                if event_type == EventType.TEXT_MESSAGE_CONTENT:
                    assistant_chunks.append(getattr(event, "delta", "") or "")
                if event_type == EventType.RUN_FINISHED:
                    outcome = getattr(event, "outcome", None)
                    interrupted = (
                        outcome is not None and getattr(outcome, "type", None) == "interrupt"
                    )
                    if interrupted:
                        interrupts = []
                        for item in getattr(outcome, "interrupts", []) or []:
                            interrupts.append(
                                item.model_dump(by_alias=True)
                                if hasattr(item, "model_dump")
                                else item
                            )
                        await runtime.save_interrupt(
                            payload.thread_id,
                            {"interrupts": interrupts},
                            clock.now(),
                        )
                    else:
                        await runtime.clear_interrupt(payload.thread_id)
                        if assistant_chunks:
                            await runtime.save_message(
                                payload.thread_id,
                                assistant_id,
                                "assistant",
                                "".join(assistant_chunks),
                                clock.now(),
                            )
                yield encoder.encode(event)

        return StreamingResponse(event_stream(), media_type=encoder.get_content_type())

    return app
