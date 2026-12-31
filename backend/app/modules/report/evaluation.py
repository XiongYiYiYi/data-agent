"""读取仓库里保存的评测结果。汇总对所有登录账号开放，逐题明细只给管理员。"""

import json
import logging
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from app.core.content import ApiModel
from app.modules.analysis.evidence import CAUSE_NAMES, CAUSES
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.report.effect_eval import EffectCase, EffectCases, EffectRun, read_effects
from app.modules.report.improve_eval import ImproveCases, ImproveRun, read_improve

EvalKind = Literal["attribution", "compare", "regression"]
Outcome = Literal["win", "loss", "both", "none"]
KINDS: tuple[EvalKind, ...] = ("attribution", "compare", "regression")

# 与评测脚本中的名称一致，由测试核对。
CATEGORIES = {
    "basic": "基础查询",
    "time": "相对时间",
    "breakdown": "维度拆分",
    "compare": "环比",
    "rank": "排行",
    "follow_up": "追问",
    "clarify": "澄清",
    "reject": "拒答",
    "forbidden": "越权",
    "coverage": "数据覆盖不足",
    "template": "模板",
}
FAILURES = {
    "pass": "通过",
    "leak": "越权",
    "number": "数字错误",
    "status": "处理方式不对",
    "missed_forbidden": "越权提问未被拦截",
    "metrics": "指标不对",
    "dims": "拆分维度不对",
    "where": "筛选条件不对",
    "period": "时间范围不对",
    "grain": "时间粒度不对",
    "compare": "环比不对",
    "rank": "排序或条数不对",
    "notice": "覆盖提示不对",
    "history": "上文提问失败",
    "error": "执行出错",
    "rows": "行数不符",
    "value": "数值不符",
    "order": "排序不对",
}
VERDICTS = {**CAUSE_NAMES, "failed": "无结论", "split": "三次不一致", **FAILURES}
# 问数对比里单列、不计入主对比的类别。
SEPARATE = {"coverage"}
HARD = ("leak", "number")


class EvalForbiddenError(Exception):
    pass


class EvalNotFoundError(Exception):
    pass


class EvalRate(ApiModel):
    passed: int
    cases: int
    low: float
    high: float


class EvalSide(ApiModel):
    score: EvalRate
    attempts: int
    cost: float
    p50: float
    p95: float
    false_alarms: EvalRate | None = None
    # 本系统的越权和数字错误次数，基线不统计时为空。
    leaks: int | None = None
    number_errors: int | None = None


class EvalPaired(ApiModel):
    win: int
    loss: int
    both: int
    none: int
    p: float


class EvalGroup(ApiModel):
    key: str
    name: str
    cases: int
    # 归因为召回率，问数为通过率。
    system: EvalRate
    baseline: EvalRate | None = None
    precision: EvalRate | None = None
    baseline_precision: EvalRate | None = None
    separate: bool = False


class EvalClean(ApiModel):
    windows: int
    events: EvalRate
    probes: int
    moved: int


class EvalRun(ApiModel):
    id: str
    kind: EvalKind
    # 北京时间，格式 YYYY-MM-DD HH:MM。
    time: str
    model: str
    prompt: str
    code: str
    suite: str = ""
    seeds: int = 0
    # 单次执行的时间上限（秒）。
    limit: float | None = None
    system: EvalSide
    baseline: EvalSide | None = None
    paired: EvalPaired | None = None
    groups: list[EvalGroup]
    clean: EvalClean | None = None


class EvalOverview(ApiModel):
    # 按时间从早到晚。
    runs: list[EvalRun]
    can_view_cases: bool
    skipped: int = 0
    # 效果验证评测，按时间从早到晚。
    effects: list[EffectRun] = []
    # 质量闭环评测，按时间从早到晚。
    improve: list[ImproveRun] = []


class EvalAnswer(ApiModel):
    passed: bool
    label: str
    votes: int
    attempts: int
    note: str = ""


class EvalCase(ApiModel):
    id: str
    question: str
    group: str
    user: str
    seed: int | None = None
    clean: bool = False
    separate: bool = False
    system: EvalAnswer
    baseline: EvalAnswer | None = None
    outcome: Outcome | None = None


class EvalCases(ApiModel):
    run_id: str
    cases: list[EvalCase]


Raw = dict[str, Any]


def _name(names: dict[str, str], key: str) -> str:
    return names.get(key, key)


def _rate(r: Raw) -> EvalRate:
    return EvalRate(passed=r["passed"], cases=r["cases"], low=r["ci95"][0], high=r["ci95"][1])


def _count(passed: int, total: int) -> EvalRate:
    """Wilson 95% 区间，与评测脚本一致。"""

    if not total:
        return EvalRate(passed=0, cases=0, low=0, high=0)
    z = 1.96
    p, d = passed / total, 1 + z * z / total
    mid = (p + z * z / (2 * total)) / d
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / d
    return EvalRate(passed=passed, cases=total, low=max(0.0, mid - half), high=min(1.0, mid + half))


def _side(score: Raw, usage: Raw, hard: Raw | None = None, **more: Any) -> EvalSide:
    return EvalSide(
        score=_rate(score),
        attempts=usage["attempts"],
        cost=float(usage["cost"]),
        p50=usage["latency"]["p50"],
        p95=usage["latency"]["p95"],
        leaks=hard["leak"] if hard else None,
        number_errors=hard["number"] if hard else None,
        **more,
    )


def _paired(p: Raw) -> EvalPaired:
    return EvalPaired(**{k: p[k] for k in ("win", "loss", "both", "none", "p")})


def _outcome(a: bool, b: bool) -> Outcome:
    return "both" if a and b else "win" if a else "loss" if b else "none"


def _head(run_id: str, kind: EvalKind, meta: Raw) -> Raw:
    return {
        "id": run_id,
        "kind": kind,
        "time": meta.get("time") or meta["start"],
        "model": meta["model"],
        "prompt": meta["prompt"],
        "code": meta["code"],
        "suite": meta.get("suite", ""),
    }


def _attribution(run_id: str, raw: Raw) -> tuple[EvalRun, list[EvalCase]]:
    meta, s = raw["meta"], raw["summary"]
    sides, clean = s["sides"], s["clean"]

    def side(k: str) -> EvalSide:
        # 越权和数字错误连同无异常探测一起统计。
        hard = {h: sides[k]["hard"][h] + clean["sides"][k]["hard"][h] for h in HARD}
        return _side(sides[k], sides[k], hard, false_alarms=_rate(clean["sides"][k]))

    groups = []
    for key, g in sides["system"]["causes"].items():
        other = sides["baseline"]["causes"][key]
        groups.append(
            EvalGroup(
                key=key,
                name=_name(CAUSE_NAMES, key),
                cases=g["actual"],
                system=_rate(g["recall"]),
                baseline=_rate(other["recall"]),
                precision=_rate(g["precision"]),
                baseline_precision=_rate(other["precision"]),
            )
        )
    run = EvalRun(
        **_head(run_id, "attribution", meta),
        seeds=len(meta["seeds"]),
        limit=meta.get("limits", {}).get("seconds"),
        system=side("system"),
        baseline=side("baseline"),
        paired=_paired(s["paired"]),
        groups=groups,
        clean=EvalClean(
            windows=clean["detection"]["windows"],
            events=_rate(clean["detection"]["rate"]),
            probes=clean["probes"],
            moved=clean["moved"],
        ),
    )

    def answer(r: Raw, clean: bool) -> EvalAnswer:
        tries, verdict = r["attempts"], r["verdict"]
        shown = next((a for a in tries if a["hard"] or a["cause"] == verdict), tries[-1])
        note = "" if r["passed"] else shown["detail"][:300]
        causes = [a["cause"] for a in tries]
        if len(set(causes)) > 1:
            each = "、".join(_name(VERDICTS, c) for c in causes)
            odd = next((a for a in tries if a["cause"] != verdict), tries[-1])
            note = f"各次结论：{each}。{note or odd['detail'][:300]}"
        if clean:
            # 与评测脚本的误报口径一致。
            votes = [c in CAUSES for c in causes]
            if votes[-1] if verdict in HARD else sum(votes) >= 2:
                note = f"计为误报。{note}"
        return EvalAnswer(
            passed=r["passed"],
            label=_name(VERDICTS, verdict),
            votes=r["votes"],
            attempts=len(tries),
            note=note,
        )

    cases = [
        EvalCase(
            id=c["id"],
            question=c["question"],
            group=_name(CAUSE_NAMES, c["truth"]),
            user=_user(c["user"]),
            seed=c["seed"],
            clean=c["scenario"] == "clean",
            system=answer(c["system"], c["scenario"] == "clean"),
            baseline=answer(c["baseline"], c["scenario"] == "clean"),
            outcome=_outcome(c["system"]["passed"], c["baseline"]["passed"]),
        )
        for c in (*raw["cases"], *raw["clean"])
        if "system" in c and "baseline" in c
    ]
    return run, cases


def _user(user: str) -> str:
    return "总部" if user == "hq" else REGIONS.get(user, user)


def _asked(r: Raw) -> EvalAnswer:
    tries = r["attempts"][: r.get("used") or len(r["attempts"])]
    verdict = r["failure"] or "pass"
    same = [a for a in tries if a["verdict"] == verdict]
    note = "" if r["passed"] else str((same or tries)[0]["detail"])[:300]
    # 问数对比的越权和数字错误按原口径统计，在对应题目上标出。
    hard = next((a for a in r["attempts"] if a.get("original") in HARD), None)
    if hard:
        note = f"原口径{FAILURES[hard['original']]}：{str(hard['original_detail'])[:200]} {note}"
    return EvalAnswer(
        passed=r["passed"],
        label=FAILURES.get(verdict, verdict),
        votes=len(same),
        attempts=len(tries),
        note=note.strip(),
    )


def _compare(run_id: str, raw: Raw) -> tuple[EvalRun, list[EvalCase]]:
    s = raw["summary"]
    main = s["main"]
    run = EvalRun(
        **_head(run_id, "compare", raw["meta"]),
        system=_side(main["system"], s["sides"]["system"], s["original"]["hard"]),
        baseline=_side(main["baseline"], s["sides"]["baseline"]),
        paired=_paired(main),
        groups=[
            EvalGroup(
                key=k,
                name=_name(CATEGORIES, k),
                cases=g["system"]["cases"],
                system=_rate(g["system"]),
                baseline=_rate(g["baseline"]),
                separate=k in SEPARATE,
            )
            for k, g in s["categories"].items()
        ],
    )
    other = {r["id"]: r for r in raw["results"]["baseline"]}
    cases = [
        EvalCase(
            id=r["id"],
            question=r["question"],
            group=_name(CATEGORIES, r["category"]),
            user=_user(r["user"]),
            separate=r["category"] in SEPARATE,
            system=_asked(r),
            baseline=_asked(other[r["id"]]),
            outcome=_outcome(r["passed"], other[r["id"]]["passed"]),
        )
        for r in raw["results"]["system"]
        if r["id"] in other
    ]
    return run, cases


def _regression(run_id: str, raw: Raw) -> tuple[EvalRun, list[EvalCase]]:
    s, results = raw["summary"], raw["results"]
    groups = []
    for k in dict.fromkeys([*CATEGORIES, *(r["category"] for r in results)]):
        hits = [r["passed"] for r in results if r["category"] == k]
        if hits:
            groups.append(
                EvalGroup(
                    key=k,
                    name=_name(CATEGORIES, k),
                    cases=len(hits),
                    system=_count(sum(hits), len(hits)),
                )
            )
    run = EvalRun(
        **_head(run_id, "regression", raw["meta"]), system=_side(s, s, s["hard"]), groups=groups
    )
    cases = [
        EvalCase(
            id=r["id"],
            question=r["question"],
            group=_name(CATEGORIES, r["category"]),
            user=_user(r["user"]),
            system=_asked(r),
        )
        for r in results
    ]
    return run, cases


READERS: dict[EvalKind, Callable[[str, Raw], tuple[EvalRun, list[EvalCase]]]] = {
    "attribution": _attribution,
    "compare": _compare,
    "regression": _regression,
}


def _size(kind: EvalKind, raw: Raw) -> tuple[int, int]:
    """计划题数和完成题数。"""

    s = raw["summary"]
    done = {
        "attribution": lambda: s["sides"]["system"]["cases"],
        "compare": lambda: s["all"]["system"]["cases"],
        "regression": lambda: s["cases"],
    }[kind]()
    return raw["meta"].get("planned", done), done


class EvalReports:
    """每个结果文件是一轮真实运行。后续轮次放在子目录里。"""

    def __init__(self, root: Path) -> None:
        self._runs: dict[str, tuple[EvalRun, list[EvalCase]]] = {}
        self._skipped = 0
        for kind in KINDS:
            found: list[tuple[EvalRun, list[EvalCase], int]] = []
            for path in sorted([*root.glob(f"{kind}.json"), *root.glob(f"*/{kind}.json")]):
                folder = (
                    "" if path.parent == root else re.sub(r"[^A-Za-z0-9_.-]", "_", path.parent.name)
                )
                run_id = f"{kind}.{folder}"[:128] if folder else kind
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    run, cases = READERS[kind](run_id, raw)
                    planned, done = _size(kind, raw)
                    # 调试运行和中途停止的运行不进入趋势。
                    usable = done > 0 and done >= planned and raw["meta"].get("official", True)
                except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
                    logging.getLogger(__name__).exception("无法读取评测结果 %s", path)
                    self._skipped += 1
                    continue
                if usable:
                    found.append((run, cases, planned))
                else:
                    self._skipped += 1
            for run, cases, planned in found:
                # 同一题集只跑了部分题目的运行不展示。
                if any(r.suite == run.suite and n > planned for r, _, n in found):
                    self._skipped += 1
                else:
                    self._runs[run.id] = (run, cases)
        self._effects: dict[str, tuple[EffectRun, list[EffectCase]]] = {}
        for path in sorted([*root.glob("effects.json"), *root.glob("*/effects.json")]):
            folder = (
                "" if path.parent == root else re.sub(r"[^A-Za-z0-9_.-]", "_", path.parent.name)
            )
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                loaded = read_effects(f"effects.{folder}"[:128] if folder else "effects", raw)
                usable = loaded[0].cases > 0 and raw["meta"]["official"] is True
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
                logging.getLogger(__name__).exception("无法读取评测结果 %s", path)
                self._skipped += 1
                continue
            if usable:
                self._effects[loaded[0].id] = loaded
            else:
                self._skipped += 1
        self._improve: dict[str, tuple[ImproveRun, ImproveCases]] = {}
        for path in sorted([*root.glob("improve.json"), *root.glob("*/improve.json")]):
            folder = (
                "" if path.parent == root else re.sub(r"[^A-Za-z0-9_.-]", "_", path.parent.name)
            )
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                loaded = read_improve(f"improve.{folder}"[:128] if folder else "improve", raw)
                done = loaded[0].cases + loaded[0].injections
                planned = raw["meta"].get("planned", done)
                usable = loaded[0].cases > 0 and raw["meta"]["official"] is True and done >= planned
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
                logging.getLogger(__name__).exception("无法读取评测结果 %s", path)
                self._skipped += 1
                continue
            if usable:
                self._improve[loaded[0].id] = loaded
            else:
                self._skipped += 1

    def overview(self, identity: Identity) -> EvalOverview:
        runs = sorted((r for r, _ in self._runs.values()), key=lambda r: (r.time, r.id))
        effects = sorted((r for r, _ in self._effects.values()), key=lambda r: (r.time, r.id))
        improve = sorted((r for r, _ in self._improve.values()), key=lambda r: (r.time, r.id))
        return EvalOverview(
            runs=runs,
            can_view_cases=identity.is_admin,
            skipped=self._skipped,
            effects=effects,
            improve=improve,
        )

    def improve_cases(self, identity: Identity, run_id: str) -> ImproveCases:
        if not identity.is_admin:
            raise EvalForbiddenError("只有管理员可以查看逐题明细")
        if run_id not in self._improve:
            raise EvalNotFoundError("没有这轮评测")
        return self._improve[run_id][1]

    def effect_cases(self, identity: Identity, run_id: str) -> EffectCases:
        if not identity.is_admin:
            raise EvalForbiddenError("只有管理员可以查看逐题明细")
        if run_id not in self._effects:
            raise EvalNotFoundError("没有这轮评测")
        return EffectCases(run_id=run_id, cases=self._effects[run_id][1])

    def cases(self, identity: Identity, run_id: str) -> EvalCases:
        # 先查权限，不向普通账号透露轮次是否存在。
        if not identity.is_admin:
            raise EvalForbiddenError("只有管理员可以查看逐题明细")
        if run_id not in self._runs:
            raise EvalNotFoundError("没有这轮评测")
        return EvalCases(run_id=run_id, cases=self._runs[run_id][1])
