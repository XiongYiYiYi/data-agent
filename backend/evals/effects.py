"""效果验证评测：用模拟器的真实效果核对验证结论，不调用模型，不进 CI。

用法：PYTHONPATH=backend uv run python -m evals.effects --official
调试：--seeds 11 12 --out 目录
"""

import argparse
import asyncio
import statistics
import sys
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_read_engines, create_session_factory, role_url
from app.infra.settings import Settings
from app.infra.simulation import SimulatedData
from app.infra.version import code_version
from app.modules.actions.checker import EffectGroup
from app.modules.actions.effects import COUNT_GOAL, REFUND_GOAL, VERDICT_NAMES
from app.modules.actions.rules import BY_ACTION, RULES
from app.modules.actions.service import CreateBody, TaskConflictError, TaskService
from app.modules.analysis.detection import load_config
from app.modules.runtime.advance import ClockService
from app.modules.runtime.models import AnomalyRecord, InterventionRecord
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import semantic_version
from evals.attribution import EVALUATOR, TODAY, WINDOW, _sim, dump, load_data, write
from evals.compare import _cell, _ci, _now, _rate
from evals.runner import OUT, fresh_database
from evals.suite import CHANNELS, REGIONS

# 预留种子，调试时不得使用。
SEEDS = tuple(range(9101, 9121))
DAYS = max(r.days for r in RULES.values())
TRUTHS = {
    "effective": "立即有效",
    "delayed": "延迟生效",
    "ineffective": "无效",
    "rebound": "无效但自然回升",
}
WORKS = ("effective", "delayed")
KINDS = {
    "correct": "判对",
    "false_positive": "误判",
    "miss": "漏判",
    "inconclusive": "无法判断",
}
REASONS = {"small_sample": "样本不足", "no_baseline": "没有正常水平", "no_control": "没有对照"}
RATES = {"false_positive": "误判率", "miss": "漏判率", "inconclusive": "无法判断比例"}


# ---------- 执行 ----------


async def _plant(
    sessions: async_sessionmaker[AsyncSession], cause: str, region: str, dim: str, obj: str
) -> str:
    """把预埋异常的真实原因和对象写成一条归因结果，让评测只考察效果验证。"""

    event = uuid4().hex
    label = CHANNELS[obj] if dim == "channel" else obj
    detail = {
        "status": "ok",
        "cause": cause,
        "metric": "gmv",
        "period": WINDOW.model_dump(mode="json"),
        "cited": ["e1"],
        "evidence": [
            {
                "id": "e1",
                "cause": cause,
                "passed": True,
                "scope": {"region": REGIONS[region], dim: label},
                "text": "",
            }
        ],
    }
    async with sessions() as session, session.begin():
        session.add(
            AnomalyRecord(
                anomaly_id=event,
                event_id=event,
                region_id=region,
                object_type=dim,
                object_id=obj,
                metric="gmv",
                period_start=WINDOW.start,
                anomaly_date=WINDOW.end,
                baseline=Decimal(0),
                current_value=Decimal(0),
                impact_amount=Decimal(0),
                is_lead=True,
                cause=cause,
                evidence=detail,
                created_at=SystemClock().now(),
            )
        )
    return event


def _truths(settings: Settings) -> dict[str, tuple[Any, ...]]:
    url = role_url(settings, "eval_rw").set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False)) as conn:
        rows = conn.execute(
            "SELECT event_id, outcome, delay_days, params FROM eval.intervention_truth"
        ).fetchall()
    return {r[0]: r[1:] for r in rows}


def _group(g: EffectGroup | None) -> dict[str, Any] | None:
    return g.model_dump() if g else None


async def play(settings: Settings, seed: int, index: int, anomalies: Sequence[Any]) -> list[dict]:
    gen = _sim("generate")
    engine, readers = create_engine(settings), create_read_engines(settings)
    sessions = create_session_factory(engine)
    clock = SystemClock()
    runtime = RuntimeService(sessions, sessions)
    tasks = TaskService(sessions, ScopedQueries(readers, runtime.business_date, clock), clock)

    async def verify() -> None:
        await tasks.verify_due()

    rows: list[dict[str, Any]] = []
    made: dict[str, dict[str, Any]] = {}
    try:
        for k, cause in enumerate(RULES):
            a = next(x for x in anomalies if x.kind == cause)
            obj = (
                gen.CATALOG[int(a.object_id) - 1][0] if a.object_type == "product" else a.object_id
            )
            row: dict[str, Any] = {
                "id": f"effect-{index * len(RULES) + k + 1:02d}",
                "seed": seed,
                "action": RULES[cause].action,
                "region": a.region,
                "target": CHANNELS.get(obj, obj),
                "actual_onset": a.start.isoformat(),
            }
            rows.append(row)
            event = await _plant(sessions, cause, a.region, a.object_type, obj)
            try:
                task = await tasks.create(EVALUATOR, CreateBody(event_id=event), uuid4().hex)
                await tasks.decide(EVALUATOR, task.id, "confirm", task.version, None, uuid4().hex)
            except TaskConflictError as exc:
                row["skipped"] = exc.message
                continue
            row["onset"] = task.onset.isoformat()
            made[task.id] = row

        business = ClockService(sessions, clock, SimulatedData(settings), verify, tasks.on_advance)
        await business.advance("eval", DAYS, uuid4().hex)
        async with sessions() as session:
            pairs = await session.execute(
                select(InterventionRecord.task_id, InterventionRecord.event_id)
            )
            events = {t: e for t, e in pairs}
        truths = _truths(settings)
        for task_id, row in made.items():
            effect = (await tasks.get(EVALUATOR, task_id)).effect
            if effect is None:
                raise RuntimeError(f"{row['id']} 没有验证结果")
            truth, delay, params = truths[events[task_id]]
            if not params.get("matched"):
                raise RuntimeError(f"{row['id']} 的干预没有对上预埋异常")
            row |= {
                "truth": truth,
                "delay": delay,
                "shared": bool(params.get("shared")),
                "verdict": effect.verdict,
                "reason": effect.reason,
                "kind": classify(truth, effect.verdict),
                "net": effect.net,
                "treated": _group(effect.treated),
                "control": _group(effect.pooled),
                "controls": [_group(g) for g in effect.controls],
                "summary": effect.summary,
            }
    finally:
        for e in (engine, *readers.values()):
            await e.dispose()
    return rows


def run_seed(settings: Settings, seed: int, index: int, data: Any = None) -> list[dict]:
    data = data or _sim("generate").generate(seed, TODAY, 90, 1.0)
    load_data(settings, data)
    return asyncio.run(play(settings, seed, index, data.anomalies))


# ---------- 汇总 ----------


def classify(truth: str, verdict: str) -> str:
    if verdict == "inconclusive":
        return "inconclusive"
    if truth in WORKS:
        return "correct" if verdict == "effective" else "miss"
    return "false_positive" if verdict == "effective" else "correct"


def _among(rows: Sequence[dict[str, Any]], truths: Sequence[str], kind: str) -> dict[str, Any]:
    chosen = [r for r in rows if r["truth"] in truths]
    kinds = [classify(r["truth"], r["verdict"]) for r in chosen]
    # undecided 是分母里无法判断的个数。
    return {**_rate(kinds.count(kind), len(chosen)), "undecided": kinds.count("inconclusive")}


def score(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """无法判断的任务留在误判率和漏判率的分母里。"""

    return {
        "cases": len(rows),
        "false_positive": _among(rows, ("ineffective", "rebound"), "false_positive"),
        "miss": _among(rows, WORKS, "miss"),
        "inconclusive": _among(rows, tuple(TRUTHS), "inconclusive"),
        "correct": _among(rows, tuple(TRUTHS), "correct"),
    }


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 4) if values else None


def _gains(rows: Sequence[dict[str, Any]], action: str) -> dict[str, Any]:
    """各类真实效果下改善幅度的中位数，退款率取相反数，正数表示好转。"""

    sign = 1 if BY_ACTION[action].counted else -1
    out = {}
    for t in TRUTHS:
        chosen = [r for r in rows if r["truth"] == t]
        out[t] = {
            "cases": len(chosen),
            "treated": _median(
                [
                    sign * r["treated"]["change"]
                    for r in chosen
                    if r["treated"]["change"] is not None
                ]
            ),
            "control": _median([sign * r["control"]["change"] for r in chosen if r["control"]]),
            "net": _median([sign * r["net"] for r in chosen if r["net"] is not None]),
        }
    return out


def summarize(every: Sequence[dict[str, Any]]) -> dict[str, Any]:
    rows = [r for r in every if "skipped" not in r]
    cells = Counter((r["truth"], r["verdict"]) for r in rows)
    return {
        **score(rows),
        "planned": len(every),
        "skipped": len(every) - len(rows),
        "split": {
            "miss_immediate": _among(rows, ("effective",), "miss"),
            "miss_delayed": _among(rows, ("delayed",), "miss"),
            "false_positive_rebound": _among(rows, ("rebound",), "false_positive"),
            "false_positive_shared": _among(
                [r for r in rows if r["shared"]], ("rebound",), "false_positive"
            ),
            "false_positive_alone": _among(
                [r for r in rows if not r["shared"]], ("rebound",), "false_positive"
            ),
            "false_positive_plain": _among(rows, ("ineffective",), "false_positive"),
        },
        "matrix": {t: {v: cells[t, v] for v in VERDICT_NAMES} for t in TRUTHS},
        "reasons": dict(Counter(r["reason"] for r in rows if r["reason"])),
        "actions": {
            a: {
                **score(mine),
                "matrix": {
                    t: {
                        v: sum((r["truth"], r["verdict"]) == (t, v) for r in mine)
                        for v in VERDICT_NAMES
                    }
                    for t in TRUTHS
                },
                "gains": _gains(mine, a),
            }
            for a in BY_ACTION
            if (mine := [r for r in rows if r["action"] == a])
        },
    }


# ---------- 报告 ----------


def _show(r: dict[str, Any]) -> str:
    if not r["cases"]:
        return "—（0/0）"
    return f"{r['passed'] / r['cases']:.1%}（{r['passed']}/{r['cases']}）"


def _line(name: str, r: dict[str, Any]) -> str:
    return f"| {name} | {_show(r)} | {_span(r)} | {r['undecided']} |"


def _span(r: dict[str, Any]) -> str:
    return _ci(r) if r["cases"] else "—"


def _pp(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:+.1f}"


def _truth(r: dict[str, Any]) -> str:
    if r["truth"] == "delayed":
        return f"延迟 {r['delay']} 天"
    if r["truth"] == "rebound":
        return "自然回升（同步）" if r["shared"] else "自然回升（单独）"
    return TRUTHS[r["truth"]]


def _matrix(m: dict[str, dict[str, int]]) -> list[str]:
    return [
        "| 真实效果 ＼ 结论 | " + " | ".join(VERDICT_NAMES.values()) + " | 合计 |",
        "| --- | --- | --- | --- | --- |",
        *(
            f"| {name} | "
            + " | ".join(str(m[t][v]) for v in VERDICT_NAMES)
            + f" | {sum(m[t].values())} |"
            for t, name in TRUTHS.items()
        ),
    ]


def render(report: dict[str, Any]) -> str:
    meta, s, cases = report["meta"], report["summary"], report["cases"]
    seeds = meta["seeds"]
    which = f"{seeds[0]}–{seeds[-1]}" if meta["official"] else "、".join(map(str, seeds))
    split = s["split"]
    out = [
        "# 效果验证评测",
        "",
        f"- 时间：{meta['start']} 至 {meta['end']}（北京时间）；代码 `{meta['code']}`；"
        f"语义层 `{meta['semantic']}`",
        f"- 样本：{len(seeds)} 个种子（{which}）× 3 类动作，"
        f"完成 {s['cases']}/{s['planned']} 个任务",
        "- 流程：数据为 90 天、规模 1.0。直接采用预埋异常的原因和对象，异常窗口取最近 7 天，"
        f"在 {TODAY} 创建并确认，推进 {DAYS} 天后读取验证结论。不经过检测和归因，不调用模型",
        "- 真实效果：由模拟器按种子和对象自然抽取（立即有效 60%、延迟生效 20%、无效 10%、"
        "自然回升 10%），各类效果在动作间的分布随抽样变化",
        f"- 门槛：销量和访客数净恢复 ≥ {float(COUNT_GOAL) * 100:.0f} 个百分点，"
        f"退款率净下降 ≥ {float(REFUND_GOAL) * 100:.0f} 个百分点",
        "- 口径：误判率 = 判为有效 ÷ 实际无效；漏判率 = 判为无效 ÷ 实际有效，延迟生效算实际有效；"
        "无法判断比例 = 无法判断 ÷ 全部任务。无法判断的任务留在前两项的分母里。"
        "置信区间用 Wilson 法",
        "",
        "## 总体",
        "",
        "| 指标 | 比例 | 95% 置信区间 | 分母中无法判断 |",
        "| --- | --- | --- | --- |",
        *(_line(name, s[k]) for k, name in RATES.items()),
        _line("判对比例", s["correct"]),
        "",
        "## 分项",
        "",
        "| 分项 | 比例 | 95% 置信区间 | 分母中无法判断 |",
        "| --- | --- | --- | --- |",
        *(
            _line(name, split[k])
            for k, name in (
                ("miss_immediate", "立即有效的漏判率"),
                ("miss_delayed", "延迟生效的漏判率"),
                ("false_positive_rebound", "自然回升的误判率"),
                ("false_positive_shared", "其中同类对象同步回升"),
                ("false_positive_alone", "其中仅该对象回升"),
                ("false_positive_plain", "无自然回升的误判率"),
            )
        ),
        "",
        "## 混淆矩阵",
        "",
        *_matrix(s["matrix"]),
        "",
        "无法判断的原因："
        + ("、".join(f"{REASONS[k]} {n} 个" for k, n in s["reasons"].items()) or "无")
        + "。",
        "",
        "## 按动作统计",
        "",
        "| 动作 | 任务数 | 误判率 | 漏判率 | 无法判断比例 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for a, x in s["actions"].items():
        cols = " | ".join(
            f"{_show(x[k])}，区间 {_span(x[k])}"
            + (
                f"，含 {x[k]['undecided']} 个无法判断"
                if k != "inconclusive" and x[k]["undecided"]
                else ""
            )
            for k in RATES
        )
        out.append(f"| {BY_ACTION[a].name} | {x['cases']} | {cols} |")
    for a, x in s["actions"].items():
        out += [
            "",
            f"### {BY_ACTION[a].name}（观察 {BY_ACTION[a].days} 天）",
            "",
            *_matrix(x["matrix"]),
        ]
        out += [
            "",
            "改善幅度中位数（百分点，正数表示好转）：",
            "",
            "| 真实效果 | 处理组 | 对照组 | 净改善 |",
            "| --- | --- | --- | --- |",
            *(
                f"| {TRUTHS[t]} | {_pp(g['treated'])} | {_pp(g['control'])} | {_pp(g['net'])} |"
                for t, g in x["gains"].items()
                if g["cases"]
            ),
        ]
    out += [
        "",
        "## 逐个任务",
        "",
        "变化和净变化的单位为百分点，保留原始方向，退款率下降为负。",
        "",
        "| 编号 | 种子 | 动作 | 对象 | 真实效果 | 结论 | 结果 |"
        " 处理组 | 对照组 | 净变化 | 对照数 | 说明 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in cases:
        where = f"{REGIONS[r['region']]} {r['target']}"
        head = f"| {r['id']} | {r['seed']} | {BY_ACTION[r['action']].name} | {where} |"
        if "skipped" in r:
            out.append(f"{head} — | — | 未创建 | — | — | — | — | {_cell(r['skipped'])} |")
            continue
        control = r["control"]["change"] if r["control"] else None
        out.append(
            f"{head} {_truth(r)} | {VERDICT_NAMES[r['verdict']]} | {KINDS[r['kind']]} |"
            f" {_pp(r['treated']['change'])} | {_pp(control)} | {_pp(r['net'])} |"
            f" {len(r['controls'])} | {_cell(r['summary'])} |"
        )
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="效果验证评测")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--official", action="store_true", help="用预留种子做正式评测")
    which.add_argument("--seeds", type=int, nargs="+", help="调试用的种子")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--force", action="store_true", help="覆盖已有结果")
    args = parser.parse_args()
    seeds = list(SEEDS) if args.official else args.seeds
    if not args.official and (set(seeds) & set(SEEDS) or args.out.resolve() == OUT.resolve()):
        parser.error("调试不能使用预留种子，并需用 --out 指定其他目录")
    final = args.out / "effects.json"
    if final.exists() and not args.force:
        parser.error("结果已存在，请用 --out 指定其他目录或加 --force 覆盖")

    base = Settings()
    meta: dict[str, Any] = {
        "start": _now(),
        "code": code_version(base.code_version),
        "semantic": semantic_version(),
        "detection": load_config().version,
        "seeds": seeds,
        "official": args.official,
        "thresholds": {"count": float(COUNT_GOAL), "refund": float(REFUND_GOAL)},
    }
    cases: list[dict[str, Any]] = []
    with fresh_database(base) as settings:
        for i, seed in enumerate(seeds):
            rows = run_seed(settings, seed, i)
            cases += rows
            print(
                seed,
                " ".join(f"{r['action']}:{r.get('truth')}→{r.get('verdict')}" for r in rows),
                flush=True,
            )
    report = {"meta": {**meta, "end": _now()}, "summary": summarize(cases), "cases": cases}
    write(final, dump(report))
    write(args.out / "effects.md", render(report))
    for k, name in RATES.items():
        print(name, _show(report["summary"][k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
