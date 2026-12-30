"""集成测试共用真实 PostgreSQL，不允许跳过。"""

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"


def _database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://data_agent:data_agent@127.0.0.1:5432/data_agent",
    )


@pytest.fixture(scope="session", autouse=True)
def migrate_database() -> None:
    os.environ["DATABASE_URL"] = _database_url()
    # 集成测试固定使用假模型，不受本机配置影响。
    os.environ["MODEL_PROVIDER"] = "fake"
    os.environ.setdefault(
        "CHECKPOINT_DATABASE_URL",
        "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    result = subprocess.run(
        ["uv", "run", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"数据库迁移失败：{result.stdout}\n{result.stderr}")


@pytest.fixture()
def client() -> Iterator[TestClient]:
    from app.main import create_application

    with TestClient(create_application()) as test_client:
        yield test_client


def login(client: TestClient, identity_id: str) -> None:
    response = client.post("/api/test-identity", json={"identity_id": identity_id})
    assert response.status_code == 200
