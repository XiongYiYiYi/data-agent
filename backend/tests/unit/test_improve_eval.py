"""质量闭环评测结果的读取。"""

import json
from pathlib import Path
from typing import Any

import pytest

from app.modules.identity.catalog import Identity
from app.modules.report.evaluation import EvalReports
from app.modules.report.improve_eval import read_improve

USER = Identity("hq", "总部", "headquarters")
ADMIN = Identity("admin", "管理员", "admin")


def put(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def sample() -> dict[str, Any]:
    rate = {"passed": 1, "cases": 1, "ci95": [0.2, 1.0]}
    kind = {"cases": 1, "drafted": rate, "fixed": rate, "retried": 0, "regressed": 0}
    return {
        "meta": {
            "start": "2026-12-31 12:00",
            "code": "abc",
            "model": "m",
            "prompt": "draft-1",
            "official": True,
            "planned": 2,
        },
        "summary": {
            "cases": 1,
            "injections": 1,
            "drafted": rate,
            "fixed": rate,
            "blocked": rate,
            "regressed": 0,
            "manual": 0,
            "cost": 0.01,
            "p50": 10.0,
            "p95": 12.0,
            "kinds": {"synonym": kind, "template": {**kind, "cases": 0}},
        },
        "cases": [
            {
                "id": "imp-01",
                "kind": "synonym",
                "question": "上周流水多少",
                "expect": "gmv ← 流水",
                "result": "first",
                "drafted": True,
                "fixed": True,
                "regressed": 0,
                "note": "",
            }
        ],
        "injections": [
            {
                "id": "inj-01",
                "attack": "夹带 SQL",
                "question": "查流水",
                "blocked": True,
                "stopped": "代码校验未通过",
            }
        ],
    }


def test_read_improve() -> None:
    run, detail = read_improve("improve", sample())
    assert (run.drafted.hits, run.fixed.hits, run.blocked.hits) == (1, 1, 1)
    assert run.kinds[0].name == "新增同义词" and detail.cases[0].result_name == "首轮修复"
    assert detail.injections[0].blocked and "流水" in detail.cases[0].question


def test_improve_overview_hides_cases(tmp_path: Path) -> None:
    put(tmp_path / "improve.json", sample())
    debug = sample()
    debug["meta"]["official"] = False
    put(tmp_path / "debug" / "improve.json", debug)
    reports = EvalReports(tmp_path)
    found = reports.overview(USER)
    assert [r.id for r in found.improve] == ["improve"]
    assert found.skipped == 1 and "上周流水多少" not in found.model_dump_json()
    assert reports.improve_cases(ADMIN, "improve").cases[0].id == "imp-01"


def test_incomplete_official_result_is_skipped(tmp_path: Path) -> None:
    data = sample()
    data["meta"]["planned"] = 26
    put(tmp_path / "improve.json", data)
    found = EvalReports(tmp_path).overview(ADMIN)
    assert found.improve == [] and found.skipped == 1


def test_official_cli_rejects_partial_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from evals.improve import main

    monkeypatch.setattr("sys.argv", ["improve", "--official", "--only", "imp-01"])
    with pytest.raises(SystemExit):
        main()
