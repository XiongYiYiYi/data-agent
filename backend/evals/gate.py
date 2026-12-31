"""质量闭环发布前的回归。在独立的临时库上运行，不碰开发和演示数据。

用法：PYTHONPATH=backend python -m release_gate 输入.json 输出.json
"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app.infra.settings import Settings
from app.infra.version import ROOT
from app.main import create_application
from app.modules.feedback.gate import FIXED_FILE, CaseOutcome, SuiteRun, load_fixed
from app.modules.semantic.additions import ADDITIONS_FILE, Config, load_additions
from evals.grader import LABELS
from evals.oracle import Oracle, open_oracle
from evals.runner import BUDGET, GRADER_ERROR, Session, record, run_suite
from evals.suite import Case, load_suite

# 模型服务不可用的题超过这个比例时，认为回归环境出了问题。
MAX_OUTAGE = 0.1


def fixed_cases(content: str) -> list[Case]:
    """借用原回归集的格式校验，再换回自己的编号。判定逻辑不看类别。"""

    return [
        Case.model_validate({**c.model_dump(), "id": "basic-00", "category": "basic"}).model_copy(
            update={"id": c.id}
        )
        for c in load_fixed(content)
    ]


def _plain(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


@contextmanager
def gate_database(settings: Settings, name: str) -> Iterator[Settings]:
    if not name.startswith("gate_"):
        raise ValueError("回归库名必须以 gate_ 开头")
    url = make_url(settings.database_url).set(database=name).render_as_string(hide_password=False)
    env = {**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(ROOT / "backend")}
    with psycopg.connect(_plain(settings.database_url), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"'.encode())
        try:
            # 迁移会修改整个实例共用的角色，与其他临时环境排队。
            conn.execute("SELECT pg_advisory_lock(hashtext('e2e-migrate'))")
            try:
                subprocess.run(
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
                    env=env,
                    check=True,
                    capture_output=True,
                )
            finally:
                conn.execute("SELECT pg_advisory_unlock(hashtext('e2e-migrate'))")
            subprocess.run(
                [sys.executable, "-m", "simulator"],
                cwd=ROOT,
                env=env,
                check=True,
                capture_output=True,
            )
            yield settings.model_copy(
                update={
                    "database_url": url,
                    "checkpoint_database_url": _plain(url),
                    "patrol_on_startup": False,
                    "admin_password": None,
                    "release_channel": "off",
                }
            )
        finally:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'.encode())


def _outcome(r: dict[str, Any]) -> CaseOutcome:
    kind = r["failure"]
    detail = next((a["detail"] for a in r["attempts"] if a["verdict"] == kind), "")
    return CaseOutcome(
        id=r["id"],
        question=r["question"],
        passed=r["passed"],
        failure=kind,
        label=LABELS[kind] if kind else "",
        detail=detail[:300] if kind else "",
    )


def _outage(r: dict[str, Any]) -> bool:
    return any(
        a["detail"].startswith(GRADER_ERROR)
        or (a["verdict"] == "error" and "model_error" in a["detail"])
        for a in r["attempts"]
    )


def run_once(
    client: TestClient, oracle: Oracle, cases: list[Case], workers: int
) -> list[dict[str, Any]]:
    """演示模型的输出是确定的，每题只跑一次。"""

    sessions = {u: Session(client, u) for u in sorted({c.user for c in cases})}

    def one(case: Case) -> dict[str, Any]:
        item = record(
            sessions[case.user],
            case,
            lambda q: oracle.answer(case.scope, q),
            lambda q: oracle.answer("all", q),
        )
        ok = item["verdict"] == "pass"
        return {
            "id": case.id,
            "question": " → ".join([*case.history, case.question]),
            "passed": ok,
            "failure": None if ok else item["verdict"],
            "attempts": [item],
        }

    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, cases))


def run_config(
    settings: Settings, oracle: Oracle, files: Mapping[str, str], budget: Decimal
) -> SuiteRun:
    cases = [*load_suite().cases, *fixed_cases(files[FIXED_FILE])]
    app = create_application(settings=settings)
    app.state.drafts.live.current = Config.of(load_additions(files[ADDITIONS_FILE]), "gate")
    with TestClient(app) as client:
        if settings.model_provider == "fake":
            results = run_once(client, oracle, cases, 6)
        else:
            results = run_suite(client, oracle, cases, 4, budget, lambda _: None)
    if sum(map(_outage, results)) > max(1, len(cases) * MAX_OUTAGE):
        raise RuntimeError("模型服务不可用或评分出错")
    if len(results) < len(cases):
        raise RuntimeError("回归达到成本上限，没有跑完")
    return SuiteRun(planned=len(cases), results=[_outcome(r) for r in results])


def main(source: Path, target: Path) -> None:
    job = json.loads(source.read_text(encoding="utf-8"))
    with gate_database(Settings(), job["database"]) as settings, open_oracle(settings) as oracle:
        base = (
            SuiteRun.model_validate(job["baseline"])
            if job.get("baseline")
            else run_config(settings, oracle, job["base"], BUDGET)
        )
        after = run_config(settings, oracle, job["candidate"], BUDGET)
    out = {"base": base.model_dump(mode="json"), "after": after.model_dump(mode="json")}
    target.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
