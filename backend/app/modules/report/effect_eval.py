"""效果验证评测结果的结构。"""

from typing import Any, Literal

from app.core.content import ApiModel
from app.modules.identity.catalog import REGIONS

Truth = Literal["effective", "delayed", "ineffective", "rebound"]
Judged = Literal["effective", "ineffective", "inconclusive"]
Kind = Literal["correct", "false_positive", "miss", "inconclusive"]

# 与评测脚本和动作规则一致，由测试核对。
TRUTHS: dict[str, str] = {
    "effective": "立即有效",
    "delayed": "延迟生效",
    "ineffective": "无效",
    "rebound": "无效但自然回升",
}
ACTIONS = {
    "restock": ("补货", "销量 · 7 天"),
    "adjust_budget": ("恢复预算", "访客数 · 7 天"),
    "investigate_quality": ("排查质量", "退款率 · 14 天"),
}
SPLITS = {
    "miss_immediate": "立即有效的漏判率",
    "miss_delayed": "延迟生效的漏判率",
    "false_positive_rebound": "自然回升的误判率",
    "false_positive_shared": "其中同类对象同步回升",
    "false_positive_alone": "其中仅该对象回升",
    "false_positive_plain": "无自然回升的误判率",
}


class EffectRate(ApiModel):
    hits: int
    cases: int
    low: float
    high: float
    # 分母中无法判断的个数。
    undecided: int


class EffectScore(ApiModel):
    cases: int
    false_positive: EffectRate
    miss: EffectRate
    inconclusive: EffectRate
    correct: EffectRate


class EffectSplit(ApiModel):
    key: str
    name: str
    rate: EffectRate


class EffectRow(ApiModel):
    truth: Truth
    name: str
    works: bool
    effective: int
    ineffective: int
    inconclusive: int


class EffectAction(EffectScore):
    key: str
    name: str
    note: str


class EffectRun(EffectScore):
    id: str
    time: str
    code: str
    seeds: int
    # 没能创建、不计入统计的任务数。
    skipped: int
    count_goal: float
    refund_goal: float
    splits: list[EffectSplit]
    matrix: list[EffectRow]
    actions: list[EffectAction]


class EffectCase(ApiModel):
    id: str
    seed: int
    action: str
    region: str
    target: str
    truth: str
    verdict: Judged
    kind: Kind
    treated: float | None
    control: float | None
    net: float | None
    summary: str


class EffectCases(ApiModel):
    run_id: str
    cases: list[EffectCase]


def _rate(r: dict[str, Any]) -> EffectRate:
    return EffectRate(
        hits=r["passed"],
        cases=r["cases"],
        low=r["ci95"][0],
        high=r["ci95"][1],
        undecided=r["undecided"],
    )


def _score(s: dict[str, Any]) -> dict[str, Any]:
    keys = ("false_positive", "miss", "inconclusive", "correct")
    return {"cases": s["cases"], **{k: _rate(s[k]) for k in keys}}


def _truth(c: dict[str, Any]) -> str:
    if c["truth"] == "delayed":
        return f"延迟 {c['delay']} 天"
    if c["truth"] == "rebound":
        return "同步自然回升" if c["shared"] else "单独自然回升"
    return TRUTHS[c["truth"]]


def read_effects(run_id: str, raw: dict[str, Any]) -> tuple[EffectRun, list[EffectCase]]:
    meta, s = raw["meta"], raw["summary"]
    run = EffectRun(
        id=run_id,
        time=meta["start"],
        code=meta["code"],
        seeds=len(meta["seeds"]),
        skipped=s["skipped"],
        count_goal=meta["thresholds"]["count"],
        refund_goal=meta["thresholds"]["refund"],
        **_score(s),
        splits=[EffectSplit(key=k, name=n, rate=_rate(s["split"][k])) for k, n in SPLITS.items()],
        matrix=[
            EffectRow.model_validate(
                {"truth": t, "name": n, "works": t in ("effective", "delayed"), **s["matrix"][t]}
            )
            for t, n in TRUTHS.items()
        ],
        actions=[
            EffectAction(key=k, name=n, note=note, **_score(s["actions"][k]))
            for k, (n, note) in ACTIONS.items()
            if k in s["actions"]
        ],
    )
    cases = [
        EffectCase(
            id=c["id"],
            seed=c["seed"],
            action=ACTIONS[c["action"]][0],
            region=REGIONS[c["region"]],
            target=c["target"],
            truth=_truth(c),
            verdict=c["verdict"],
            kind=c["kind"],
            treated=c["treated"]["change"],
            control=c["control"]["change"] if c["control"] else None,
            net=c["net"],
            summary=c["summary"],
        )
        for c in raw["cases"]
        if "skipped" not in c
    ]
    return run, cases
