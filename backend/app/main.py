"""组装入口：连接具体实现并创建应用。"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from app.agent.ask import AskAgent, Limits
from app.agent.attribution import PATROL_PROMPTS, Attributor, PatrolAnalyst
from app.agent.graph import build_verify_graph
from app.agent.prompts import PROMPT_VERSION
from app.agent.turns import TurnRunner
from app.api.app import create_app
from app.core.clock import Clock
from app.core.model import ChatModel, ModelClient
from app.infra.clock import FakeClock, SystemClock
from app.infra.db import (
    APP_ROLE,
    create_engine,
    create_lock_engine,
    create_read_engines,
    create_session_factory,
    ensure_restricted,
    role_url,
)
from app.infra.demo_model import DemoChatModel
from app.infra.demo_reset import reset_demo
from app.infra.model import FakeModelClient, OpenAIChatModel, build_chat_model
from app.infra.release_gate import SubprocessGate, build_channel
from app.infra.release_github import GitHubChannel
from app.infra.settings import Settings
from app.infra.simulation import SimulatedData
from app.infra.version import ROOT, code_version
from app.modules.actions.service import TaskService
from app.modules.analysis.anomalies import AnomalyService
from app.modules.analysis.patrol import PATROL, PatrolService
from app.modules.feedback.drafts import DraftService
from app.modules.feedback.gate import Gate
from app.modules.feedback.releases import Channel, ReleaseService
from app.modules.identity.service import AuthService
from app.modules.report.evaluation import EvalReports
from app.modules.runtime.advance import ClockService
from app.modules.runtime.demo import DemoGuard, DemoLimits
from app.modules.runtime.jobs import JobQueue, JobWorker
from app.modules.runtime.runlog import RunLog, Versions
from app.modules.runtime.service import MAX_CONCURRENT_RUNS, RuntimeService
from app.modules.semantic.access import ScopedQueries

# 限制检查点反序列化范围，避免数据库被篡改后执行任意代码。
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")
CN_TZ = timezone(timedelta(hours=8))


async def _daily_reset(settings: Settings, patrol: PatrolService, worker: JobWorker) -> None:
    """每天北京时间 3 点重置演示数据。"""

    log = logging.getLogger(__name__)
    while True:
        now = datetime.now(CN_TZ)
        target = now.replace(hour=3, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        try:
            await reset_demo(settings)
            await patrol.schedule_auto()
            worker.wake()
            log.info("演示数据已按日重置")
        except Exception:
            log.exception("演示数据每日重置失败")


def create_application(
    model: ModelClient | None = None,
    clock: Clock | None = None,
    settings: Settings | None = None,
    chat_model: ChatModel | None = None,
    channel: Channel | None = None,
    gate: Gate | None = None,
) -> FastAPI:
    """创建可运行的应用，并在生命周期内打开检查点连接池。"""

    settings = settings or Settings()
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    lock_engine = create_lock_engine(settings, MAX_CONCURRENT_RUNS)
    runtime = RuntimeService(session_factory, create_session_factory(lock_engine))
    app_clock = clock or FakeClock()
    app_model = model or FakeModelClient()
    auth = AuthService(session_factory, SystemClock(), isolate_sessions=settings.demo_protect)
    demo = (
        DemoGuard(
            session_factory,
            DemoLimits(
                ip_api_per_minute=settings.demo_ip_api_per_minute,
                ip_ask_per_minute=settings.demo_ip_ask_per_minute,
                session_ask_per_minute=settings.demo_session_ask_per_minute,
                ip_concurrent_asks=settings.demo_ip_concurrent_asks,
                daily_cost=settings.demo_daily_cost_limit,
            ),
        )
        if settings.demo_protect
        else None
    )
    versions = Versions(
        code=code_version(settings.code_version),
        prompt="verify-1",
        model="fake" if model is None else type(model).__name__,
    )
    run_log = RunLog(session_factory, SystemClock(), versions)
    read_engines = create_read_engines(settings)
    queries = ScopedQueries(read_engines, runtime.business_date, app_clock)
    owned: OpenAIChatModel | None = None
    if chat_model is None:
        if settings.model_provider == "openai":
            chat_model = owned = build_chat_model(settings)
        else:
            chat_model = DemoChatModel()
    jobs = JobQueue(session_factory, SystemClock())
    attributor = Attributor(
        chat_model,
        queries,
        jobs,
        Limits(
            settings.attribution_max_steps,
            settings.attribution_timeout_seconds,
            settings.attribution_max_cost,
        ),
    )
    ask_agent = AskAgent(
        chat_model,
        queries,
        runtime,
        RunLog(
            session_factory, SystemClock(), Versions(versions.code, PROMPT_VERSION, chat_model.name)
        ),
        app_clock,
        Limits(settings.ask_max_steps, settings.ask_timeout_seconds, settings.ask_max_cost),
        attributor,
    )
    drafts = DraftService(run_log, chat_model, queries, ask_agent.live, ask_agent.trial)
    channel = channel or build_channel(settings)
    releases = ReleaseService(
        run_log,
        drafts,
        channel,
        gate or SubprocessGate(settings),
        f"{versions.code}:{PROMPT_VERSION}:{chat_model.name}",
    )
    checkpoint_url = role_url(settings, APP_ROLE, settings.checkpoint_database_url)
    holder: dict[str, Any] = {}
    pool = AsyncConnectionPool(
        conninfo=checkpoint_url.render_as_string(hide_password=False),
        min_size=1,
        max_size=5,
        open=False,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            "options": "-c search_path=checkpoint,public",
        },
    )

    def get_graph() -> Any:
        graph = holder.get("graph")
        if graph is None:
            raise RuntimeError("验证图尚未就绪")
        return graph

    turns = TurnRunner(runtime, run_log, app_clock, get_graph, ask_agent)
    patrol_log = RunLog(
        session_factory,
        SystemClock(),
        Versions(versions.code, PATROL_PROMPTS + PROMPT_VERSION, chat_model.name),
    )
    analyst = PatrolAnalyst(attributor, runtime, patrol_log, app_clock)
    patrol = PatrolService(jobs, runtime, queries, analyst=analyst)
    worker = JobWorker(jobs, {PATROL: patrol.run})
    tasks = TaskService(session_factory, queries, SystemClock(), analyst.again)

    async def patrol_after_advance() -> str | None:
        # 先验证再巡检。验证失败也照常登记巡检，再抛出错误，留待下次补做。
        try:
            await tasks.verify_due()
        finally:
            job = await patrol.schedule_auto()
            worker.wake()
        return job.job_id if job else None

    business_clock = ClockService(
        session_factory,
        SystemClock(),
        SimulatedData(settings),
        patrol_after_advance,
        tasks.on_advance,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await ensure_restricted(engine)
        admin = settings.admin_password
        await auth.configure_admin(admin.get_secret_value() or None if admin else None)
        await pool.open()
        checkpointer = AsyncPostgresSaver(cast(AsyncConnectionPool[AsyncConnection[DictRow]], pool))
        await checkpointer.setup()
        holder["graph"] = build_verify_graph(app_model, app_clock, checkpointer)
        ask_agent.attach(checkpointer)
        if channel.name != "off":
            try:
                await releases.start()
            except Exception:
                logging.getLogger(__name__).exception("恢复发布状态失败")
        try:
            await business_clock.resume()
        except Exception:
            logging.getLogger(__name__).exception("补完中断的时钟推进失败")
        try:
            await tasks.verify_due()
        except Exception:
            logging.getLogger(__name__).exception("补做效果验证失败")
        if settings.patrol_on_startup:
            try:
                await patrol.schedule_auto()
            except Exception:
                # 巡检登记失败不影响后端启动。
                logging.getLogger(__name__).exception("自动巡检登记失败")
            worker.wake()
        reset_task: asyncio.Task[None] | None = None
        if settings.demo_protect:
            reset_task = asyncio.create_task(_daily_reset(settings, patrol, worker))
        try:
            yield
        finally:
            if reset_task is not None:
                reset_task.cancel()
            await worker.stop()
            await releases.stop()
            if isinstance(channel, GitHubChannel):
                await channel.aclose()
            # 先等运行结束，再关闭它们用到的连接。
            await turns.drain()
            holder.clear()
            if owned:
                await owned.aclose()
            await pool.close()
            await engine.dispose()
            await lock_engine.dispose()
            for read_engine in read_engines.values():
                await read_engine.dispose()

    origins = [item.strip() for item in settings.cors_origins.split(",") if item.strip()]
    application = create_app(
        auth=auth,
        run_log=run_log,
        cookie_secure=settings.cookie_secure,
        turns=turns,
        patrol=patrol,
        anomalies=AnomalyService(jobs, runtime, queries),
        worker=worker,
        clock=business_clock,
        tasks=tasks,
        drafts=drafts,
        releases=releases,
        evaluations=EvalReports(Path(settings.eval_results_dir or ROOT / "backend/evals/results")),
        cors_origins=origins,
        lifespan=lifespan,
        demo=demo,
        trusted_proxy=settings.trusted_proxy,
    )
    # 供测试直接使用分析查询。
    application.state.queries = queries
    application.state.turns = turns
    application.state.drafts = drafts
    application.state.releases = releases
    return application


app = create_application()
