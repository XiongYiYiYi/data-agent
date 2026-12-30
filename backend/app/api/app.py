"""组装 FastAPI 应用。依赖由 main 注入。"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from typing import Annotated, Any, Literal

from ag_ui.core import (
    CustomEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    StepFinishedEvent,
    StepStartedEvent,
    UserMessage,
)
from ag_ui.encoder import EventEncoder
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.ask import AskAgent
from app.agent.runner import RUN_ERROR_MESSAGE, stream_events
from app.api.sanitize import (
    ID_PATTERN,
    MAX_ID_LENGTH,
    InvalidRunInputError,
    message_text,
    parse_run_input,
)
from app.core.clock import Clock
from app.core.content import ApiModel, ContentBlock
from app.modules.identity.catalog import SESSION_COOKIE, Identity
from app.modules.identity.service import (
    SESSION_TTL,
    AuthService,
    LoginError,
    TooManyAttemptsError,
)
from app.modules.runtime.runlog import (
    MAX_PAGE_SIZE,
    EndStatus,
    Reader,
    RunDetail,
    RunLog,
    RunPage,
    RunRecorder,
    RunStatus,
    StoredQuery,
    elapsed_ms,
)
from app.modules.runtime.service import (
    DuplicateMessageError,
    PendingInterrupt,
    RuntimeService,
    ThreadAccessError,
    ThreadBusyError,
    ThreadInterrupt,
    ThreadSnapshot,
    TooManyRunsError,
)

logger = logging.getLogger(__name__)
MAX_BODY_BYTES = 256 * 1024


class IdentityBody(BaseModel):
    """切换演示账号。"""

    identity_id: str = Field(max_length=64, pattern=ID_PATTERN)


class AdminLoginBody(BaseModel):
    """管理员密码登录。"""

    password: str = Field(min_length=1, max_length=256)


class HealthResponse(ApiModel):
    status: Literal["ok"]


class IdentityResponse(ApiModel):
    id: str
    display_name: str
    role: str
    scope: str = Field(description="数据范围：all 或区域编号")
    scope_label: str


class IdentityListResponse(ApiModel):
    items: list[IdentityResponse]


def _identity_response(identity: Identity) -> IdentityResponse:
    return IdentityResponse(
        id=identity.id,
        display_name=identity.display_name,
        role=identity.role,
        scope=identity.scope,
        scope_label=f"仅{identity.region_name}" if identity.region_name else "全部区域",
    )


async def _read_run_input(request: Request) -> RunAgentInput:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="请求体过大")
    try:
        raw = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON") from exc
    try:
        return parse_run_input(raw)
    except InvalidRunInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _final_status(terminal: Any, payload: RunAgentInput) -> EndStatus:
    if not isinstance(terminal, RunFinishedEvent):
        return "failed"
    if isinstance(terminal.outcome, RunFinishedInterruptOutcome):
        return "interrupted"
    if any(entry.status == "cancelled" for entry in payload.resume or []):
        return "cancelled"
    return "succeeded"


def create_app(
    *,
    runtime: RuntimeService,
    auth: AuthService,
    run_log: RunLog,
    clock: Clock,
    get_graph: Callable[[], Any],
    cors_origins: list[str],
    lifespan: Any = None,
    cookie_secure: bool = False,
    ask_agent: AskAgent | None = None,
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
    # 持有后台运行任务的引用，客户端断开后运行仍会完成并落库。
    running: set[asyncio.Task[None]] = set()

    async def current_identity(request: Request) -> Identity:
        identity = await auth.resolve(request.cookies.get(SESSION_COOKIE))
        if identity is None:
            raise HTTPException(status_code=401, detail="请先登录")
        return identity

    async def start_session(
        request: Request, response: Response, login: tuple[Identity, str]
    ) -> IdentityResponse:
        identity, token = login
        await auth.logout(request.cookies.get(SESSION_COOKIE))
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=int(SESSION_TTL.total_seconds()),
            httponly=True,
            samesite="lax",
            secure=cookie_secure,
            path="/",
        )
        return _identity_response(identity)

    @app.get("/api/health")
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/api/identities")
    async def list_identities() -> IdentityListResponse:
        return IdentityListResponse(
            items=[_identity_response(item) for item in await auth.demo_accounts()]
        )

    @app.post("/api/auth/demo")
    # 旧路径保留给骨架阶段的测试，走同一套登录逻辑。
    @app.post("/api/test-identity", include_in_schema=False)
    async def demo_login(
        body: IdentityBody, request: Request, response: Response
    ) -> IdentityResponse:
        try:
            login = await auth.login_demo(body.identity_id)
        except LoginError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await start_session(request, response, login)

    @app.post("/api/auth/admin")
    async def admin_login(
        body: AdminLoginBody, request: Request, response: Response
    ) -> IdentityResponse:
        try:
            login = await auth.login_admin(body.password)
        except LoginError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except TooManyAttemptsError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        return await start_session(request, response, login)

    @app.post("/api/auth/logout", status_code=204)
    async def logout(request: Request, response: Response) -> None:
        await auth.logout(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(
            SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=cookie_secure
        )

    @app.get("/api/me")
    async def me(request: Request) -> IdentityResponse:
        return _identity_response(await current_identity(request))

    @app.get("/api/threads/{thread_id}")
    async def get_thread(
        thread_id: Annotated[str, Path(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)],
        request: Request,
    ) -> ThreadSnapshot:
        identity = await current_identity(request)
        try:
            return await runtime.load_thread(
                thread_id, identity.id, identity.scope, any_owner=identity.is_admin
            )
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    async def reader(request: Request) -> Reader:
        identity = await current_identity(request)
        return Reader(identity.id, identity.scope, all_users=identity.is_admin)

    @app.get("/api/runs")
    async def list_runs(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
        status: RunStatus | None = None,
        thread_id: Annotated[
            str | None, Query(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)
        ] = None,
        client_run_id: Annotated[
            str | None, Query(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)
        ] = None,
    ) -> RunPage:
        return await run_log.list_runs(
            await reader(request), page, page_size, status, thread_id, client_run_id
        )

    @app.get("/api/runs/{run_id}")
    async def get_run(
        run_id: Annotated[str, Path(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)],
        request: Request,
    ) -> RunDetail:
        try:
            return await run_log.get_run(await reader(request), run_id)
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.get("/api/query-results/{query_id}")
    async def get_query_result(
        query_id: Annotated[str, Path(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)],
        request: Request,
    ) -> StoredQuery:
        try:
            return await run_log.get_query(await reader(request), query_id)
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    async def prepare_turn(payload: RunAgentInput) -> str:
        """在会话锁内校验本轮请求，返回所属轮次。"""

        pending = await runtime.get_interrupt(payload.thread_id)
        if payload.resume:
            if pending is None:
                raise HTTPException(status_code=409, detail="当前没有待恢复的中断")
            answered = [entry.interrupt_id for entry in payload.resume]
            expected = {item.id for item in pending.interrupts}
            if len(answered) != len(expected) or set(answered) != expected:
                raise HTTPException(status_code=409, detail="恢复内容与待处理中断不匹配")
            return pending.turn_id
        if pending is not None:
            raise HTTPException(status_code=409, detail="请先处理待确认的中断")
        message = payload.messages[-1] if payload.messages else None
        if not isinstance(message, UserMessage):
            raise HTTPException(status_code=422, detail="缺少用户消息")
        await runtime.add_user_message(
            payload.thread_id, message.id, message_text(message), clock.now()
        )
        return message.id

    async def persist(event: Any, thread_id: str, turn_id: str) -> Any:
        """先落库再推送。只有成功结束才清除中断。"""

        if isinstance(event, CustomEvent):
            block = ContentBlock.model_validate(event.value)
            stored = await runtime.save_block(thread_id, turn_id, block, clock.now())
            return CustomEvent(name=event.name, value=stored.model_dump(by_alias=True))
        if isinstance(event, RunFinishedEvent):
            if isinstance(event.outcome, RunFinishedInterruptOutcome):
                interrupts = [
                    PendingInterrupt(
                        id=item.id,
                        reason=item.reason,
                        message=item.message,
                        response_schema=item.response_schema,
                    )
                    for item in event.outcome.interrupts
                ]
                await runtime.save_interrupt(
                    thread_id,
                    ThreadInterrupt(turn_id=turn_id, interrupts=interrupts),
                    clock.now(),
                )
            else:
                await runtime.clear_interrupt(thread_id)
        return event

    async def execute(
        events: AsyncIterator[Any],
        payload: RunAgentInput,
        turn_id: str,
        stack: AsyncExitStack,
        queue: asyncio.Queue[str | None],
        recorder: RunRecorder | None,
        record_steps: bool = True,
    ) -> None:
        encoder = EventEncoder()
        terminal: Any = None
        steps: dict[str, float] = {}
        try:
            async for event in events:
                event = await persist(event, payload.thread_id, turn_id)
                if recorder and record_steps and isinstance(event, StepStartedEvent):
                    steps[event.step_name] = time.monotonic()
                elif recorder and isinstance(event, StepFinishedEvent):
                    if event.step_name in steps:
                        spent = elapsed_ms(steps.pop(event.step_name))
                        await recorder.event("step", event.step_name, "ok", spent)
                if isinstance(event, RunFinishedEvent | RunErrorEvent):
                    terminal = event
                else:
                    queue.put_nowait(encoder.encode(event))
        except Exception:
            logger.exception("运行处理失败")
            terminal = RunErrorEvent(message=RUN_ERROR_MESSAGE)
        finally:
            # 先写完日志、释放锁，再推送结束事件，客户端收到后可以立刻发起下一次请求。
            try:
                try:
                    if recorder:
                        status = _final_status(terminal, payload)
                        for name, started in steps.items():
                            outcome = "error" if status == "failed" else "ok"
                            await recorder.event("step", name, outcome, elapsed_ms(started))
                        await recorder.finish(status)
                finally:
                    await stack.aclose()
            finally:
                if terminal is not None:
                    queue.put_nowait(encoder.encode(terminal))
                queue.put_nowait(None)

    async def launch(
        payload: RunAgentInput,
        identity: Identity,
        log: RunLog,
        open_events: Callable[[RunRecorder | None], AsyncIterator[Any]],
        ask_flow: bool = False,
    ) -> StreamingResponse:
        """校验归属、持有会话锁并在后台执行。"""

        stack = AsyncExitStack()
        try:
            if payload.resume:
                await runtime.require_owner(payload.thread_id, identity.id, identity.scope)
                payload = payload.model_copy(update={"messages": []})
            else:
                await runtime.ensure_thread(
                    payload.thread_id, identity.id, identity.scope, clock.now()
                )
            await stack.enter_async_context(runtime.run_lock(payload.thread_id))
            turn_id = await prepare_turn(payload)
            recorder = await log.start(
                payload.thread_id, turn_id, identity.id, identity.scope, payload.run_id
            )
            if recorder is None and ask_flow:
                # 查询结果必须挂在执行记录下，登记失败就不执行。
                await runtime.drop_message(payload.thread_id, turn_id)
                raise HTTPException(status_code=503, detail="服务暂时不可用，请稍后重试")
            events = open_events(recorder)
        except ThreadAccessError as exc:
            await stack.aclose()
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ThreadBusyError, DuplicateMessageError) as exc:
            await stack.aclose()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except TooManyRunsError as exc:
            await stack.aclose()
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except BaseException:
            await stack.aclose()
            raise

        queue: asyncio.Queue[str | None] = asyncio.Queue()
        task = asyncio.create_task(
            execute(events, payload, turn_id, stack, queue, recorder, not ask_flow)
        )
        running.add(task)
        task.add_done_callback(running.discard)

        async def event_stream() -> AsyncIterator[str]:
            while (chunk := await queue.get()) is not None:
                yield chunk

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post(
        "/api/agui",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def agui(request: Request) -> StreamingResponse:
        identity = await current_identity(request)
        payload = await _read_run_input(request)
        graph = get_graph()
        if payload.resume:
            payload = payload.model_copy(update={"messages": []})
        return await launch(payload, identity, run_log, lambda _: stream_events(graph, payload))

    @app.post(
        "/api/ask",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def ask(request: Request) -> StreamingResponse:
        """问答入口。请求和事件格式与 /api/agui 相同，暂不支持恢复。"""

        identity = await current_identity(request)
        if ask_agent is None:
            raise HTTPException(status_code=503, detail="问答服务未启用")
        payload = await _read_run_input(request)
        if payload.resume:
            raise HTTPException(status_code=422, detail="问答暂不支持恢复")
        message = payload.messages[-1] if payload.messages else None
        if not isinstance(message, UserMessage):
            raise HTTPException(status_code=422, detail="缺少用户消息")
        agent = ask_agent

        def open_events(recorder: RunRecorder | None) -> AsyncIterator[Any]:
            assert recorder is not None
            return agent.stream(payload, identity, recorder, message_text(message).strip())

        return await launch(payload, identity, agent.run_log, open_events, ask_flow=True)

    return app
