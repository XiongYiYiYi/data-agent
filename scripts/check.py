"""云端和 CI 共用的检查入口。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def run(command: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print(f"\n==> {' '.join(command)}", flush=True)
    merged = os.environ.copy()
    if env:
        merged.update(env)
    completed = subprocess.run(command, cwd=cwd or ROOT, env=merged, check=False)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def ensure_postgres() -> None:
    database_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://data_agent:data_agent@127.0.0.1:5432/data_agent",
    )
    os.environ["DATABASE_URL"] = database_url
    os.environ.setdefault(
        "CHECKPOINT_DATABASE_URL",
        "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent",
    )
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import os, psycopg; "
                "url=os.environ['DATABASE_URL'].replace("
                "'postgresql+psycopg://','postgresql://'); "
                "conn=psycopg.connect(url); conn.close()"
            ),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if probe.returncode == 0:
        return
    if shutil.which("docker") is None:
        raise SystemExit("PostgreSQL 不可用，且未找到 Docker，集成测试不能跳过。")
    run(["docker", "compose", "up", "-d", "--wait"])
    for _ in range(30):
        retry = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import os, psycopg; "
                    "url=os.environ['DATABASE_URL'].replace("
                    "'postgresql+psycopg://','postgresql://'); "
                    "conn=psycopg.connect(url); conn.close()"
                ),
            ],
            cwd=ROOT,
            check=False,
        )
        if retry.returncode == 0:
            return
        time.sleep(1)
    raise SystemExit("PostgreSQL 启动后仍无法连接，集成测试不能跳过。")


def main() -> None:
    os.chdir(ROOT)
    os.environ["PYTHONPATH"] = str(ROOT / "backend")
    ensure_postgres()
    run(["uv", "run", "ruff", "check", "backend", "scripts"])
    run(["uv", "run", "ruff", "format", "--check", "backend", "scripts"])
    run(["uv", "run", "pyright"])
    run(["uv", "run", "lint-imports"])
    run(["uv", "run", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"])
    run(["uv", "run", "alembic", "-c", "backend/alembic.ini", "check"])
    run(["uv", "run", "pytest", "backend/tests/unit", "-q"])
    # 不加 -m 过滤，漏标的用例也会执行；出现 skip 时由 backend/tests/conftest.py 判失败。
    run(["uv", "run", "pytest", "backend/tests/integration", "-q", "-rs"])
    if not (FRONTEND / "node_modules").exists():
        run(["pnpm", "install", "--frozen-lockfile"], cwd=FRONTEND)
    run(["uv", "run", "python", "scripts/gen_api.py", "--check"])
    run(["pnpm", "typecheck"], cwd=FRONTEND)
    run(["pnpm", "lint"], cwd=FRONTEND)
    run(["pnpm", "depcruise"], cwd=FRONTEND)
    run(["pnpm", "build"], cwd=FRONTEND)
    # 浏览器已安装时这一步很快返回。
    run(["pnpm", "exec", "playwright", "install", "chromium"], cwd=FRONTEND)
    run(["pnpm", "test:e2e"], cwd=FRONTEND)
    print("\n全部检查通过。")


if __name__ == "__main__":
    main()
