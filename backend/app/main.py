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
from app.infra.clock import FakeClock
from app.infra.db import create_engine, create_lock_engine, create_session_factory
from app.infra.model import FakeModelClient
from app.infra.settings import Settings
from app.modules.runtime.service import MAX_CONCURRENT_RUNS, RuntimeService

# 限制检查点反序列化范围，避免数据库被篡改后执行任意代码。
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")


def create_application(model: ModelClient | None = None, clock: Clock | None = None) -> FastAPI:
    """创建可运行的应用，并在生命周期内打开检查点连接池。"""

    settings = Settings()
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    lock_engine = create_lock_engine(settings, MAX_CONCURRENT_RUNS)
    runtime = RuntimeService(session_factory, create_session_factory(lock_engine))
    app_clock = clock or FakeClock()
    app_model = model or FakeModelClient()
    holder: dict[str, Any] = {}
    pool = AsyncConnectionPool(
        conninfo=settings.checkpoint_database_url,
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

    def get_graph() -> Any:
        graph = holder.get("graph")
        if graph is None:
            raise RuntimeError("验证图尚未就绪")
        return graph

    origins = [item.strip() for item in settings.cors_origins.split(",") if item.strip()]
    return create_app(
        runtime=runtime,
        clock=app_clock,
        get_graph=get_graph,
        cors_origins=origins,
        lifespan=lifespan,
    )


app = create_application()
