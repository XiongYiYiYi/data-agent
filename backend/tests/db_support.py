"""为需要独立数据的测试创建临时数据库。"""

import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from sqlalchemy.engine import make_url

from app.infra.db import role_url
from app.infra.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


def plain(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


def connect_as(url: str, role: str) -> psycopg.Connection[Any]:
    target = role_url(Settings(database_url=url), role, plain(url))
    return psycopg.connect(target.render_as_string(hide_password=False), autocommit=True)


def migrate(url: str, *args: str) -> None:
    subprocess.run(
        ["uv", "run", "alembic", "-c", "backend/alembic.ini", *args],
        cwd=ROOT,
        env={**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(ROOT / "backend")},
        check=True,
        capture_output=True,
    )


@contextmanager
def temp_database() -> Iterator[str]:
    """建一个已迁移到最新版本的临时库，结束后删除。"""

    base = os.environ["DATABASE_URL"]
    name = f"test_{uuid4().hex[:10]}"
    url = make_url(base).set(database=name).render_as_string(hide_password=False)
    with psycopg.connect(plain(base), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"'.encode())
        try:
            migrate(url, "upgrade", "head")
            yield url
        finally:
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)'.encode())
