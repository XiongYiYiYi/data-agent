"""演示环境每日重置：恢复默认模拟数据，并清掉访客会话。"""

from __future__ import annotations

import asyncio
import importlib
import sys
from typing import Any

import psycopg

from app.infra.settings import Settings
from app.infra.version import ROOT
from app.modules.identity.service import DEMO_ORDER

# 业务数据由模拟器重写。这里清掉访客产生的应用数据，保留模板账号和管理员。
_APP_TABLES = (
    "app.failure_occurrences",
    "app.failure_cases",
    "app.releases",
    "app.change_drafts",
    "app.feedback",
    "app.query_results",
    "app.run_events",
    "app.runs",
    "app.interrupts",
    "app.content_blocks",
    "app.messages",
    "app.threads",
    "app.jobs",
    "app.auth_sessions",
)
_CHECKPOINT_TABLES = (
    "checkpoint.checkpoint_writes",
    "checkpoint.checkpoint_blobs",
    "checkpoint.checkpoints",
)


def _connect(settings: Settings) -> psycopg.Connection[Any]:
    url = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
    return psycopg.connect(url)


def _reload_sync(settings: Settings) -> None:
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    generate = importlib.import_module("simulator.generate")
    load = importlib.import_module("simulator.load")
    data = generate.generate(
        generate.DEFAULT_SEED,
        generate.DEFAULT_TODAY,
        generate.DEFAULT_DAYS,
        1.0,
        scenario="default",
    )
    keep = ("admin", *DEMO_ORDER)
    with _connect(settings) as conn:
        load.load(conn, data)
        for table in _APP_TABLES:
            conn.execute(f"DELETE FROM {table}")
        for table in _CHECKPOINT_TABLES:
            exists = conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()
            if exists and exists[0]:
                conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM app.users WHERE id <> ALL(%s)", (list(keep),))
        conn.commit()


async def reset_demo(settings: Settings) -> None:
    """在线程里重置演示数据，避免阻塞事件循环。"""

    await asyncio.to_thread(_reload_sync, settings)
