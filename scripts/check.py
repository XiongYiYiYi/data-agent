"""云端和 CI 共用的检查入口。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
NODE_BIN = Path("/opt/node24/bin")
MIN_NODE_MAJOR = 24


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


def ensure_node() -> None:
    # 云端由 .cursor/install.sh 安装的 Node 优先于镜像自带的旧版本。
    if (NODE_BIN / "node").exists():
        os.environ["PATH"] = f"{NODE_BIN}{os.pathsep}{os.environ.get('PATH', '')}"
    if shutil.which("node") is None:
        raise SystemExit(f"未找到 Node，需要 Node {MIN_NODE_MAJOR} 或更高版本。")
    version = subprocess.run(
        ["node", "--version"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if int(version.lstrip("v").split(".")[0]) < MIN_NODE_MAJOR:
        raise SystemExit(f"需要 Node {MIN_NODE_MAJOR} 或更高版本，当前为 {version}。")


def run_e2e() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "e2e.json"
        run(
            ["pnpm", "test:e2e", "--reporter=list,json"],
            cwd=FRONTEND,
            env={"PLAYWRIGHT_JSON_OUTPUT_FILE": str(report)},
        )
        stats = json.loads(report.read_text(encoding="utf-8"))["stats"]
    if stats["skipped"]:
        raise SystemExit(f"端到端测试不允许跳过，共跳过 {stats['skipped']} 个。")
    if not stats["expected"]:
        raise SystemExit("没有执行任何端到端测试。")


def main() -> None:
    ensure_node()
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
    run_e2e()
    print("\n全部检查通过。")


if __name__ == "__main__":
    main()
