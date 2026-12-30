"""组装入口：连接具体实现并创建应用。"""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

from fastapi import FastAPI
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from app.agent.graph import build_verify_graph
from app.api.app import create_app
from app.core.clock import Clock
from app.core.model import ModelClient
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
from app.infra.model import FakeModelClient
from app.infra.settings import Settings
from app.infra.version import code_version
from app.modules.identity.service import AuthService
from app.modules.runtime.runlog import RunLog, Versions
from app.modules.runtime.service import MAX_CONCURRENT_RUNS, RuntimeService
from app.modules.semantic.access import ScopedQueries

# 限制检查点反序列化范围，避免数据库被篡改后执行任意代码。
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")


def create_application(
    model: ModelClient | None = None,
    clock: Clock | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    """创建可运行的应用，并在生命周期内打开检查点连接池。"""

    settings = settings or Settings()
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    lock_engine = create_lock_engine(settings, MAX_CONCURRENT_RUNS)
    runtime = RuntimeService(session_factory, create_session_factory(lock_engine))
    app_clock = clock or FakeClock()
    app_model = model or FakeModelClient()
    auth = AuthService(session_factory, SystemClock())
    versions = Versions(
        code=code_version(settings.code_version),
        prompt="verify-1",
        model="fake" if model is None else type(model).__name__,
    )
    run_log = RunLog(session_factory, SystemClock(), versions)
    read_engines = create_read_engines(settings)
    queries = ScopedQueries(read_engines, runtime.business_date, app_clock)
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

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await ensure_restricted(engine)
        admin = settings.admin_password
        await auth.configure_admin(admin.get_secret_value() or None if admin else None)
        await pool.open()
        checkpointer = AsyncPostgresSaver(cast(AsyncConnectionPool[AsyncConnection[DictRow]], pool))
        await checkpointer.setup()
        holder["graph"] = build_verify_graph(app_model, app_clock, checkpointer)
        try:
            yield
        finally:
            holder.clear()
            await pool.close()
            await engine.dispose()
            await lock_engine.dispose()
            for read_engine in read_engines.values():
                await read_engine.dispose()

    def get_graph() -> Any:
        graph = holder.get("graph")
        if graph is None:
            raise RuntimeError("验证图尚未就绪")
        return graph

    origins = [item.strip() for item in settings.cors_origins.split(",") if item.strip()]
    application = create_app(
        runtime=runtime,
        auth=auth,
        run_log=run_log,
        cookie_secure=settings.cookie_secure,
        clock=app_clock,
        get_graph=get_graph,
        cors_origins=origins,
        lifespan=lifespan,
    )
    # 分析查询入口，接入执行日志和模型后再对外提供。
    application.state.queries = queries
    return application


app = create_application()
