"""效果验证评测的计分和报告。"""

from typing import Any

import pytest

from evals import attribution
from evals import effects as ev
from tests.action_examples import cases


def row(truth: str, verdict: str, action: str = "restock") -> dict[str, Any]:
    unknown = verdict == "inconclusive"
    g = {"change": 0.5}
    return {
        "id": "effect-01",
        "seed": 1,
        "action": action,
        "region": "east",
        "target": "甲",
        "truth": truth,
        "delay": 4 if truth == "delayed" else 0,
        "shared": False,
        "verdict": verdict,
        "reason": "no_control" if unknown else None,
        "kind": ev.classify(truth, verdict),
        "net": None if unknown else 0.4,
        "treated": g,
        "control": None if unknown else {"change": 0.1},
        "controls": [] if unknown else [g],
        "summary": "说明",
    }


def pair(r: dict[str, Any]) -> list[int]:
    return [r["passed"], r["cases"]]


@cases("scores")
def test_score_example(case: dict[str, Any]) -> None:
    rows = [row(t, v) for t, v, n in case["cases"] for _ in range(n)]
    got = ev.score(rows)
    assert {k: pair(got[k]) for k in case["expect"]} == case["expect"]
    assert pair(got["correct"]) == [47, 60] and got["miss"]["undecided"] == 4
    low, high = got["miss"]["ci95"]
    assert low < 6 / 48 < high

    s = ev.summarize(rows)
    assert {k: pair(v) for k, v in s["split"].items()} == {
        "miss_immediate": [2, 36],
        "miss_delayed": [4, 12],
        "false_positive_rebound": [3, 6],
        "false_positive_shared": [0, 0],
        "false_positive_alone": [3, 6],
        "false_positive_plain": [0, 6],
    }
    assert s["matrix"]["delayed"] == {"effective": 8, "ineffective": 4, "inconclusive": 0}
    assert s["reasons"] == {"no_control": 4}


def test_report() -> None:
    rows = [
        row("delayed", "ineffective"),
        row("rebound", "effective", "investigate_quality"),
        {
            "id": "effect-03",
            "seed": 1,
            "action": "adjust_budget",
            "region": "east",
            "target": "App",
            "skipped": "无法创建",
        },
    ]
    s = ev.summarize(rows)
    assert (s["planned"], s["skipped"], s["cases"]) == (3, 1, 2)
    assert pair(s["actions"]["restock"]["miss"]) == [1, 1]
    assert s["actions"]["investigate_quality"]["gains"]["rebound"]["net"] == -0.4
    meta = {"start": "a", "end": "b", "code": "c", "semantic": "d", "seeds": [1], "official": False}
    text = ev.render({"meta": meta, "summary": s, "cases": rows})
    assert "| 延迟生效的漏判率 | 100.0%（1/1）" in text
    assert "—（0/0）" in text and "未创建" in text
    lines = text.splitlines()
    head = next(x for x in lines if x.startswith("| 编号"))
    assert all(x.count("|") == head.count("|") for x in lines[lines.index(head) :])


def test_reserved_seeds(monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(set(ev.SEEDS)) == 20 and not set(ev.SEEDS) & set(attribution.SEEDS)
    for argv in (["--seeds", str(ev.SEEDS[0]), "--out", "/tmp/x"], ["--seeds", "11"]):
        monkeypatch.setattr("sys.argv", ["effects", *argv])
        with pytest.raises(SystemExit):
            ev.main()
