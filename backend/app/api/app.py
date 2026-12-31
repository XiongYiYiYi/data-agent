"""组装 FastAPI 应用。依赖由 main 注入。"""

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent.ask import TurnError
from app.agent.turns import ASK_PROMPTS, TurnRunner
from app.api.actions import Conflict, actions_router, conflict_response
from app.api.improve import improve_router
from app.api.sanitize import (
    ID_PATTERN,
    MAX_ID_LENGTH,
    InvalidRunInputError,
    parse_run_input,
)
from app.core.content import ApiModel
from app.modules.actions.service import TaskService
from app.modules.analysis.anomalies import (
    AnomalyDetail,
    AnomalyList,
    AnomalyNotFoundError,
    AnomalyService,
    AttrOptions,
)
from app.modules.analysis.patrol import (
    LatestPatrol,
    PatrolCreated,
    PatrolForbiddenError,
    PatrolService,
    PatrolUnavailableError,
)
from app.modules.feedback.drafts import DraftService
from app.modules.feedback.releases import ReleaseService
from app.modules.feedback.service import Feedback, FeedbackBody, FeedbackError
from app.modules.identity.catalog import SESSION_COOKIE, Identity
from app.modules.identity.service import (
    SESSION_TTL,
    AuthService,
    LoginError,
    TooManyAttemptsError,
)
from app.modules.report.effect_eval import EffectCases
from app.modules.report.evaluation import (
    EvalCases,
    EvalForbiddenError,
    EvalNotFoundError,
    EvalOverview,
    EvalReports,
)
from app.modules.report.improve_eval import ImproveCases
from app.modules.runtime.activity import ThreadActivity, ThreadPage
from app.modules.runtime.advance import ClockService
from app.modules.runtime.demo import (
    DemoCase,
    DemoCaseList,
    DemoGuard,
    DemoStatus,
    client_ip,
    load_cases,
)
from app.modules.runtime.jobs import JobWorker
from app.modules.runtime.runlog import (
    MAX_PAGE_SIZE,
    Reader,
    RunDetail,
    RunLog,
    RunPage,
    RunStatus,
    StoredQuery,
)
from app.modules.runtime.service import ThreadAccessError, ThreadSnapshot
from app.modules.semantic.dictionary import Dictionary, build_dictionary

MAX_BODY_BYTES = 256 * 1024
IdPath = Annotated[str, Path(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)]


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
    demo_account: str | None = Field(default=None, description="登录页上的演示账号编号")


class IdentityListResponse(ApiModel):
    items: list[IdentityResponse]


class StopResponse(ApiModel):
    stopped: bool = Field(description="是否向进行中的执行发出了停止请求")


def _identity_response(identity: Identity) -> IdentityResponse:
    return IdentityResponse(
        id=identity.id,
        display_name=identity.display_name,
        role=identity.role,
        scope=identity.scope,
        scope_label=f"仅{identity.region_name}" if identity.region_name else "全部区域",
        demo_account=identity.demo_account,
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


def _sse(events: AsyncIterator[Any], done: Any = None) -> StreamingResponse:
    encoder = EventEncoder()

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for event in events:
                yield encoder.encode(event)
        finally:
            if done is not None:
                done()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def create_app(
    *,
    auth: AuthService,
    run_log: RunLog,
    turns: TurnRunner,
    patrol: PatrolService,
    anomalies: AnomalyService,
    worker: JobWorker,
    evaluations: EvalReports,
    clock: ClockService,
    tasks: TaskService,
    drafts: DraftService,
    releases: ReleaseService,
    cors_origins: list[str],
    lifespan: Any = None,
    cookie_secure: bool = False,
    demo: DemoGuard | None = None,
    trusted_proxy: bool = False,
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

    def source_ip(request: Request) -> str:
        host = request.client.host if request.client else "unknown"
        return client_ip(request.headers, host, trusted_proxy)

    def too_many(detail: str) -> JSONResponse:
        return JSONResponse(status_code=429, content={"detail": detail})

    @app.middleware("http")
    async def demo_limits(request: Request, call_next: Any) -> Any:
        if demo is None or not request.url.path.startswith("/api/"):
            return await call_next(request)
        if request.url.path == "/api/health":
            return await call_next(request)
        ip = source_ip(request)
        if not demo.windows.allow(f"api:{ip}", demo.limits.ip_api_per_minute, 60):
            return too_many("请求过于频繁，请稍后再试")
        return await call_next(request)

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

    @app.get("/api/demo/status")
    async def demo_status() -> DemoStatus:
        """演示保护状态。未开启保护时 overBudget 为 false。"""

        if demo is None:
            return DemoStatus(protect=False, over_budget=False)
        return await demo.status(True)

    @app.get("/api/demo/cases")
    async def demo_cases() -> DemoCaseList:
        """预置案例目录，无需登录。数字来自语义层查询。"""

        if demo is None:
            catalog, _cases = load_cases()
            return catalog
        return demo.case_list()

    @app.get("/api/demo/cases/{case_id}")
    async def demo_case(case_id: IdPath) -> DemoCase:
        """一条预置案例。"""

        found = None
        if demo is None:
            _catalog, cases = load_cases()
            found = cases.get(case_id)
        else:
            found = demo.case(case_id)
        if found is None:
            raise HTTPException(status_code=404, detail="没有这个预置案例")
        return found

    async def enforce_ask(request: Request) -> str:
        """提问前检查预算、IP 和会话限额。返回访客地址供并发计数。"""

        ip = source_ip(request)
        if demo is None:
            return ip
        if await demo.over_budget():
            raise HTTPException(status_code=429, detail="今日模型额度已用完，请查看预置案例。")
        if not demo.windows.allow(f"ask-ip:{ip}", demo.limits.ip_ask_per_minute, 60):
            raise HTTPException(status_code=429, detail="提问过于频繁，请稍后再试")
        token = request.cookies.get(SESSION_COOKIE) or ip
        if not demo.windows.allow(f"ask-session:{token}", demo.limits.session_ask_per_minute, 60):
            raise HTTPException(status_code=429, detail="这个会话提问过于频繁，请稍后再试")
        if not demo.concurrent.acquire(ip, demo.limits.ip_concurrent_asks):
            raise HTTPException(status_code=429, detail="当前提问过多，请稍后再试")
        return ip

    def release_ask(ip: str) -> None:
        if demo is not None:
            demo.concurrent.release(ip)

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
            login = await auth.login_admin(body.password, source_ip(request))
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

    @app.get("/api/metrics")
    async def get_metrics(request: Request) -> Dictionary:
        """指标字典。口径对所有已登录账号相同。"""

        await current_identity(request)
        config = drafts.live.current
        return build_dictionary(config.catalog, config.version)

    @app.get("/api/threads")
    async def list_threads(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    ) -> ThreadPage:
        """本人的问答会话，最近使用的在前。"""

        return await turns.list_threads(await current_identity(request), page, page_size)

    @app.get("/api/threads/{thread_id}/turns")
    async def get_turns(thread_id: IdPath, request: Request) -> ThreadActivity:
        """会话里每次执行的状态、步骤和评价。"""

        identity = await current_identity(request)
        try:
            return await turns.activity(identity, thread_id)
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/threads/{thread_id}/stop")
    async def stop_thread(thread_id: IdPath, request: Request) -> StopResponse:
        """终止会话里正在进行的问答，等它收尾后返回。"""

        identity = await current_identity(request)
        try:
            return StopResponse(stopped=await turns.stop(thread_id, identity))
        except TurnError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message) from exc

    @app.get("/api/threads/{thread_id}")
    async def get_thread(
        thread_id: Annotated[str, Path(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)],
        request: Request,
    ) -> ThreadSnapshot:
        identity = await current_identity(request)
        try:
            return await turns.load_thread(thread_id, identity)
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
        flow: Annotated[
            Literal["ask"] | None, Query(description="为 ask 时只列问答流程的执行")
        ] = None,
    ) -> RunPage:
        return await run_log.list_runs(
            await reader(request),
            page,
            page_size,
            status,
            thread_id,
            client_run_id,
            ASK_PROMPTS if flow == "ask" else None,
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

    @app.put("/api/runs/{run_id}/feedback")
    async def save_feedback(run_id: IdPath, body: FeedbackBody, request: Request) -> Feedback:
        """评价本人的一次回答，rating 为空时撤销。"""

        try:
            return await turns.feedback.save(await reader(request), run_id, body)
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FeedbackError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/query-results/{query_id}")
    async def get_query_result(
        query_id: Annotated[str, Path(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)],
        request: Request,
    ) -> StoredQuery:
        try:
            return await run_log.get_query(await reader(request), query_id)
        except ThreadAccessError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/patrols", status_code=202)
    async def rerun_patrol(request: Request) -> PatrolCreated:
        """管理员手动重跑巡检。已有未完成的巡检时返回它，created 为 false。"""

        identity = await current_identity(request)
        try:
            created = await patrol.rerun(identity)
        except PatrolForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except PatrolUnavailableError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        worker.wake()
        return created

    @app.get("/api/patrols/latest")
    async def latest_patrol(request: Request) -> LatestPatrol:
        """最近一次巡检的状态，仅管理员可读。"""

        identity = await current_identity(request)
        try:
            return await patrol.latest(identity)
        except PatrolForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.get("/api/anomalies")
    async def list_anomalies(request: Request) -> AnomalyList:
        """当前身份可见的异常事件和最近巡检时间。"""

        found = await anomalies.overview(await current_identity(request))
        if found.latest and found.latest.status in ("queued", "running") and not worker.awake:
            found.stalled = True
        return found

    @app.get("/api/anomalies/{event_id}")
    async def get_anomaly(event_id: IdPath, request: Request) -> AnomalyDetail:
        identity = await current_identity(request)
        try:
            return await anomalies.get(identity, event_id)
        except AnomalyNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/evaluations")
    async def list_evaluations(request: Request) -> EvalOverview:
        """历次评测的汇总，所有登录账号可读。"""

        return evaluations.overview(await current_identity(request))

    @app.get("/api/evaluations/{run_id}/cases")
    async def eval_cases(run_id: IdPath, request: Request) -> EvalCases:
        """一轮评测的逐题明细，仅管理员可读。"""

        identity = await current_identity(request)
        try:
            return evaluations.cases(identity, run_id)
        except EvalForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except EvalNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/evaluations/{run_id}/effects")
    async def effect_cases(run_id: IdPath, request: Request) -> EffectCases:
        """一轮效果验证评测的逐个任务明细，仅管理员可读。"""

        identity = await current_identity(request)
        try:
            return evaluations.effect_cases(identity, run_id)
        except EvalForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except EvalNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/evaluations/{run_id}/improve")
    async def improve_cases(run_id: IdPath, request: Request) -> ImproveCases:
        """一轮质量闭环评测的逐例明细，仅管理员可读。"""

        identity = await current_identity(request)
        try:
            return evaluations.improve_cases(identity, run_id)
        except EvalForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except EvalNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/attribution/options")
    async def attribution_options(request: Request) -> AttrOptions:
        """按条件发起归因时可选的指标、日期和范围。"""

        return await anomalies.options(await current_identity(request))

    @app.post(
        "/api/agui",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def agui(request: Request) -> StreamingResponse:
        identity = await current_identity(request)
        payload = await _read_run_input(request)
        ip = await enforce_ask(request)
        try:
            return _sse(await turns.start_verify(payload, identity), lambda: release_ask(ip))
        except TurnError as exc:
            release_ask(ip)
            raise HTTPException(status_code=exc.status, detail=exc.message) from exc
        except Exception:
            release_ask(ip)
            raise

    @app.post(
        "/api/ask",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def ask(request: Request) -> StreamingResponse:
        """问答入口。请求和事件格式与 /api/agui 相同，用 resume 回答或取消澄清。"""

        identity = await current_identity(request)
        if not turns.ask_enabled:
            raise HTTPException(status_code=503, detail="问答服务未启用")
        payload = await _read_run_input(request)
        ip = await enforce_ask(request)
        try:
            return _sse(await turns.start_ask(payload, identity), lambda: release_ask(ip))
        except TurnError as exc:
            release_ask(ip)
            raise HTTPException(status_code=exc.status, detail=exc.message) from exc
        except Exception:
            release_ask(ip)
            raise

    app.add_exception_handler(Conflict, conflict_response)
    app.include_router(actions_router(current_identity, clock, tasks))
    app.include_router(improve_router(current_identity, turns.feedback.cases, drafts, releases))
    return app
