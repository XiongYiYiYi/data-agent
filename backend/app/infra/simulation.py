"""调用仓库里的模拟器追加业务数据。"""

import asyncio
import importlib
import sys
from datetime import date
from typing import Any

import psycopg

from app.infra.db import role_url
from app.infra.settings import Settings
from app.infra.version import ROOT
from app.modules.runtime.advance import DataUnavailableError


def _module() -> Any:
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    return importlib.import_module("simulator.extend")


def _connect(settings: Settings, role: str) -> psycopg.Connection[Any]:
    url = role_url(settings, role).set(drivername="postgresql")
    return psycopg.connect(url.render_as_string(hide_password=False))


class SimulatedData:
    """业务数据用 biz_writer 写入，生成参数用 eval_rw 读写。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _append(self, start: date, until: date, version: int) -> None:
        sim = _module()
        with (
            _connect(self._settings, "biz_writer") as biz,
            _connect(self._settings, "eval_rw") as truth,
        ):
            try:
                sim.append(biz, truth, start, until, version)
            except sim.ExtendError as exc:
                biz.rollback()
                raise DataUnavailableError(str(exc)) from exc

    async def __call__(self, start: date, until: date, version: int) -> None:
        await asyncio.to_thread(self._append, start, until, version)
