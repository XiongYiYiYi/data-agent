"""评测结果的读取和权限。"""

import json
from pathlib import Path
from typing import Any

import pytest

from app.modules.identity.catalog import Identity
from app.modules.report import evaluation as ev
from evals import attribution, compare, grader, suite, values
from evals.runner import OUT

USER = Identity("hq", "总部", "headquarters")
ADMIN = Identity("admin", "管理员", "admin")


def sample(start: str = "2026-12-30 10:00") -> dict[str, Any]:
    def play(case: attribution.Case, cause: str) -> dict[str, Any]:
        return attribution.evaluate(
            case,
            lambda _: attribution._attempt(cause=cause, cost="0.01", seconds=2.0, detail="说明"),
        )

    cases = [
        attribution.Case("attr-01", 11, "default", "stockout", "gmv", "east"),
        attribution.Case("attr-02", 11, "default", "unknown", "gmv", "south"),
    ]
    seen = {"causes": [], "small": False}
    rows = [
        {
            **attribution.describe(c, seen),
            "system": play(c, c.truth),
            "baseline": play(c, "unknown"),
        }
        for c in cases
    ]
    probe = attribution.Case("clean-01", 11, "clean", "unknown", "gmv", "east")
    clean = [
        {
            **attribution.describe(probe, seen),
            "system": play(probe, "unknown"),
            "baseline": play(probe, "ad_cut"),
        }
    ]
    detection = [{"seed": 11, "start": "", "end": "", "checked": 76, "events": []}]
    meta = {"start": start, "model": "m", "prompt": "p", "code": "c", "seeds": [11]}
    return {
        "meta": meta,
        "summary": attribution.summarize(rows, clean, detection),
        "cases": rows,
        "clean": clean,
        "detection": detection,
    }


def put(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_labels_cover_evals() -> None:
    assert ev.CATEGORIES == suite.CATEGORIES
    assert {*grader.LABELS, *values.LABELS} <= ev.FAILURES.keys()
    assert attribution.LABELS.keys() <= ev.VERDICTS.keys()
    assert ev.SEPARATE == set(compare.SEPARATE)
    low, high = grader.wilson(7, 9)
    got = ev._count(7, 9)
    assert (got.low, got.high) == pytest.approx((low, high))


def test_repository_results_load() -> None:
    found = ev.EvalReports(OUT).overview(USER)
    assert found.skipped == 0
    assert {"attribution", "compare", "regression"} <= {r.kind for r in found.runs}


def test_runs_and_access(tmp_path: Path) -> None:
    put(tmp_path / "attribution.json", sample("2026-12-30 12:00"))
    put(tmp_path / "early" / "attribution.json", sample())
    put(tmp_path / "broken" / "compare.json", {"meta": {}})
    put(tmp_path / "attribution.partial.json", sample())
    reports = ev.EvalReports(tmp_path)
    found = reports.overview(USER)
    assert [r.id for r in found.runs] == ["attribution.early", "attribution"]
    assert found.skipped == 1 and not found.can_view_cases
    assert "attr-01" not in found.model_dump_json() and "为什么" not in found.model_dump_json()

    run = found.runs[0]
    assert run.paired and (run.paired.win, run.paired.both) == (1, 1)
    assert run.baseline and run.baseline.false_alarms and run.baseline.false_alarms.passed == 1
    assert run.groups[0].name == "缺货" and run.groups[0].system.passed == 1

    for run_id in ("attribution", "missing"):
        with pytest.raises(ev.EvalForbiddenError):
            reports.cases(USER, run_id)
    with pytest.raises(ev.EvalNotFoundError):
        reports.cases(ADMIN, "missing")
    cases = reports.cases(ADMIN, "attribution").cases
    assert [c.outcome for c in cases] == ["win", "both", "win"]
    assert cases[0].baseline and cases[0].baseline.note == "说明" and not cases[0].system.note
    assert cases[2].clean and cases[0].system.votes == 2
    assert cases[2].baseline and cases[2].baseline.note == "计为误报。说明"
    assert cases[0].user == "总部"


def test_clean_hard_errors_and_partial_runs(tmp_path: Path) -> None:
    data = sample()
    data["summary"]["clean"]["sides"]["system"]["hard"]["number"] = 1
    put(tmp_path / "attribution.json", data)
    debug = sample()
    debug["meta"]["official"] = False
    put(tmp_path / "debug" / "attribution.json", debug)
    cut = sample()
    cut["meta"]["planned"] = 25
    put(tmp_path / "cut" / "attribution.json", cut)
    full = json.loads((OUT / "regression.json").read_text(encoding="utf-8"))
    put(tmp_path / "regression.json", full)
    full["meta"]["planned"] = full["summary"]["cases"] = 1
    put(tmp_path / "part" / "regression.json", full)
    found = ev.EvalReports(tmp_path).overview(USER)
    assert sorted(r.id for r in found.runs) == ["attribution", "regression"]
    assert found.skipped == 3
    run = next(r for r in found.runs if r.kind == "attribution")
    assert run.system.number_errors == 1


def test_empty(tmp_path: Path) -> None:
    assert ev.EvalReports(tmp_path / "none").overview(ADMIN).runs == []
