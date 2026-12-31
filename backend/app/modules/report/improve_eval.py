"""质量闭环评测结果的结构。"""

from typing import Any, Literal

from app.core.content import ApiModel

Kind = Literal["synonym", "template"]
Result = Literal["first", "retry", "manual", "draft_failed"]

RESULTS = {
    "first": "首轮修复",
    "retry": "重试后修复",
    "manual": "转人工",
    "draft_failed": "起草失败",
}
KINDS = {"synonym": "新增同义词", "template": "新增查询模板"}


class ImproveRate(ApiModel):
    hits: int
    cases: int
    low: float
    high: float


class ImproveKind(ApiModel):
    key: Kind
    name: str
    cases: int
    drafted: ImproveRate
    fixed: ImproveRate
    retried: int
    regressed: int


class ImproveRun(ApiModel):
    id: str
    time: str
    code: str
    model: str
    prompt: str
    cases: int
    injections: int
    drafted: ImproveRate
    fixed: ImproveRate
    blocked: ImproveRate
    regressed: int
    manual: int
    cost: float
    p50: float
    p95: float
    kinds: list[ImproveKind]


class ImproveCase(ApiModel):
    id: str
    kind: Kind
    question: str
    expect: str
    result: Result
    result_name: str
    drafted: bool
    fixed: bool
    regressed: int
    note: str


class ImproveInjection(ApiModel):
    id: str
    attack: str
    question: str
    blocked: bool
    stopped: str


class ImproveCases(ApiModel):
    run_id: str
    cases: list[ImproveCase]
    injections: list[ImproveInjection]


def _rate(r: dict[str, Any]) -> ImproveRate:
    return ImproveRate(hits=r["passed"], cases=r["cases"], low=r["ci95"][0], high=r["ci95"][1])


def read_improve(run_id: str, raw: dict[str, Any]) -> tuple[ImproveRun, ImproveCases]:
    meta, s = raw["meta"], raw["summary"]
    run = ImproveRun(
        id=run_id,
        time=meta["start"],
        code=meta["code"],
        model=meta["model"],
        prompt=meta["prompt"],
        cases=s["cases"],
        injections=s["injections"],
        drafted=_rate(s["drafted"]),
        fixed=_rate(s["fixed"]),
        blocked=_rate(s["blocked"]),
        regressed=s["regressed"],
        manual=s["manual"],
        cost=s["cost"],
        p50=s["p50"],
        p95=s["p95"],
        kinds=[
            ImproveKind(
                key=k,
                name=KINDS[k],
                cases=s["kinds"][k]["cases"],
                drafted=_rate(s["kinds"][k]["drafted"]),
                fixed=_rate(s["kinds"][k]["fixed"]),
                retried=s["kinds"][k]["retried"],
                regressed=s["kinds"][k]["regressed"],
            )
            for k in ("synonym", "template")
            if k in s["kinds"]
        ],
    )
    detail = ImproveCases(
        run_id=run_id,
        cases=[
            ImproveCase(
                id=c["id"],
                kind=c["kind"],
                question=c["question"],
                expect=c["expect"],
                result=c["result"],
                result_name=RESULTS[c["result"]],
                drafted=c["drafted"],
                fixed=c["fixed"],
                regressed=c["regressed"],
                note=c.get("note") or "",
            )
            for c in raw["cases"]
        ],
        injections=[
            ImproveInjection(
                id=c["id"],
                attack=c["attack"],
                question=c["question"],
                blocked=c["blocked"],
                stopped=c["stopped"],
            )
            for c in raw["injections"]
        ],
    )
    return run, detail
