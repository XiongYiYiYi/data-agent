"""效果验证评测结果的读取和权限。"""

import json
from pathlib import Path

import pytest

from app.modules.actions.checker import criteria
from app.modules.actions.rules import BY_ACTION
from app.modules.report import effect_eval as ee
from app.modules.report import evaluation as ev
from evals import effects
from evals.runner import OUT
from tests.unit.test_eval_reports import ADMIN, USER, put


def saved() -> dict:
    return json.loads((OUT / "effects.json").read_text(encoding="utf-8"))


def test_labels_match() -> None:
    assert ee.TRUTHS == effects.TRUTHS
    assert ee.ACTIONS.keys() == BY_ACTION.keys()
    for key, (name, note) in ee.ACTIONS.items():
        assert name == BY_ACTION[key].name and note.endswith(f"{BY_ACTION[key].days} 天")
    assert ee.SPLITS.keys() == saved()["summary"]["split"].keys()


def test_reads_saved_result() -> None:
    raw = saved()
    reports = ev.EvalReports(OUT)
    found = reports.overview(USER)
    run = next(r for r in found.effects if r.id == "effects")
    s = raw["summary"]
    assert run.cases == s["cases"] and run.seeds == len(raw["meta"]["seeds"])
    assert (run.miss.hits, run.miss.cases) == (s["miss"]["passed"], s["miss"]["cases"])
    assert [run.miss.low, run.miss.high] == s["miss"]["ci95"]
    assert sum(r.effective + r.ineffective + r.inconclusive for r in run.matrix) == run.cases
    assert sum(a.cases for a in run.actions) == run.cases
    # 汇总里不含逐个任务的明细。
    assert raw["cases"][0]["id"] not in found.model_dump_json()
    with pytest.raises(ev.EvalForbiddenError):
        reports.effect_cases(USER, "effects")
    with pytest.raises(ev.EvalForbiddenError):
        reports.effect_cases(USER, "missing")
    with pytest.raises(ev.EvalNotFoundError):
        reports.effect_cases(ADMIN, "missing")
    cases = reports.effect_cases(ADMIN, "effects").cases
    assert len(cases) == run.cases
    assert sum(c.kind == "miss" for c in cases) == run.miss.hits


def test_skips_debug_and_broken(tmp_path: Path) -> None:
    raw = saved()
    put(tmp_path / "effects.json", {**raw, "meta": {**raw["meta"], "official": False}})
    put(tmp_path / "broken" / "effects.json", {"meta": {}})
    put(tmp_path / "later" / "effects.json", raw)
    found = ev.EvalReports(tmp_path).overview(USER)
    assert [r.id for r in found.effects] == ["effects.later"] and found.skipped == 2


def test_criteria_follow_thresholds() -> None:
    assert criteria(BY_ACTION["restock"]) == ("净恢复不少于 30 个百分点", "后窗口销量至少 20 件")
    assert criteria(BY_ACTION["adjust_budget"])[1] == "后窗口访客数至少 500 人"
    assert criteria(BY_ACTION["investigate_quality"]) == (
        "净下降不少于 10 个百分点",
        "前后窗口各至少 10 单",
    )
