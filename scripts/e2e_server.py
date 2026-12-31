"""为端到端测试启动一套独立环境：临时数据库、完整规模的模拟数据、演示模型和自动巡检。

同一端口提供接口和已构建的前端。标准输入关闭后退出并删除临时库。
用法：uv run python scripts/e2e_server.py（管理员密码从 E2E_ADMIN_PASSWORD 读取）
设置 E2E_NO_DATA=1 时不生成模拟数据，也不巡检。
E2E_OVERRIDES 可指定干预的真实效果，格式同 simulator.intervene.check_overrides。
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import uvicorn
from sqlalchemy.engine import make_url
from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
DEFAULT_URL = "postgresql+psycopg://data_agent:data_agent@127.0.0.1:5432/data_agent"


def with_frontend(app: Any) -> Any:
    dist = ROOT / "frontend" / "dist"
    assets = StaticFiles(directory=dist / "assets")

    async def serve(scope: Any, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or path.startswith("/api/"):
            await app(scope, receive, send)
        elif path.startswith("/assets/"):
            await assets({**scope, "root_path": "/assets"}, receive, send)
        else:
            await FileResponse(dist / "index.html")(scope, receive, send)

    return serve


def main() -> None:
    base = os.environ.get("DATABASE_URL", DEFAULT_URL)
    empty = os.environ.get("E2E_NO_DATA") == "1"
    name = f"e2e_{uuid4().hex[:10]}"
    url = make_url(base).set(database=name).render_as_string(hide_password=False)
    plain = url.replace("postgresql+psycopg://", "postgresql://")
    admin = base.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"'.encode())
        try:
            os.environ.update(
                DATABASE_URL=url,
                CHECKPOINT_DATABASE_URL=plain,
                MODEL_PROVIDER="fake",
                RELEASE_CHANNEL="local",
                RELEASE_DIR=os.path.join(tempfile.gettempdir(), f"release-{name}"),
                PATROL_ON_STARTUP="false" if empty else "true",
                ADMIN_PASSWORD=os.environ["E2E_ADMIN_PASSWORD"],
            )
            # 迁移会修改整个实例共用的角色，多套环境同时启动时排队。
            conn.execute("SELECT pg_advisory_lock(hashtext('e2e-migrate'))")
            try:
                done = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "alembic",
                        "-c",
                        "backend/alembic.ini",
                        "upgrade",
                        "head",
                    ],
                    cwd=ROOT,
                    env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
                    capture_output=True,
                    text=True,
                )
            finally:
                conn.execute("SELECT pg_advisory_unlock(hashtext('e2e-migrate'))")
            if done.returncode:
                raise SystemExit(f"迁移失败：{done.stderr[-2000:]}")
            if not empty:
                from simulator.generate import generate
                from simulator.load import load

                with psycopg.connect(plain) as data:
                    load(data, generate())
                    if forced := os.environ.get("E2E_OVERRIDES"):
                        from simulator.intervene import check_overrides

                        check_overrides(json.loads(forced))
                        data.execute("UPDATE eval.sim_runs SET overrides = %s", (forced,))

            from app.main import app

            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            server = uvicorn.Server(
                uvicorn.Config(with_frontend(app), log_level="warning", timeout_graceful_shutdown=3)
            )

            def watch() -> None:
                sys.stdin.read()
                server.should_exit = True

            threading.Thread(target=watch, daemon=True).start()
            print(f"READY http://127.0.0.1:{sock.getsockname()[1]}", flush=True)
            server.run(sockets=[sock])
        finally:
            shutil.rmtree(os.path.join(tempfile.gettempdir(), f"release-{name}"), True)
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)'.encode())


if __name__ == "__main__":
    main()
