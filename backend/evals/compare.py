"""本系统与 text-to-SQL 基线的对比评测，不进 CI。

用法：PYTHONPATH=backend uv run python -m evals.compare [--only 编号...] [--out 目录]
两边在同一时段、同一个临时库上用同一模型各跑一轮。需要 DEEPSEEK_API_KEY。
"""

import argparse
import asyncio
import hashlib
import json
import sys
import threading
import traceback
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from app.agent.prompts import PROMPT_VERSION
from app.infra.model import build_chat_model
from app.infra.settings import Settings
from app.infra.version import code_version
from app.main import create_application
from app.modules.runtime.runlog import to_json
from app.modules.semantic.catalog import semantic_version
from evals import grader
from evals.baseline import BASELINE_VERSION, MAX_TOKENS, Baseline, Executor
from evals.grader import MAX_ATTEMPTS, Attempt, Turn, Verdict, decided, failure_kind, wilson
from evals.oracle import Oracle, open_oracle
from evals.runner import BUDGET, OUT, Session, fresh_database, percentile
from evals.suite import CASES, CATEGORIES, Case, load_suite
from evals.values import LABELS, Reply, Table, choose, grade_values, mcnemar

# 覆盖提示是本系统特有的功能，不计入主对比。
SEPARATE = ("coverage",)
SIDES = {"system": "本系统", "baseline": "基线"}

Once = Callable[[Case], dict[str, Any]]


def _now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def from_turn(turn: Turn) -> Reply:
    run = turn.run
    queries = run.get("queries", [])
    asked = turn.block("clarification")
    table = None
    if queries:
        result = queries[-1]["result"]
        cols = list(result.get("columns") or (result["rows"][0] if result["rows"] else []))
        table = Table(cols, [[r.get(c) for c in cols] for r in result["rows"]])
    return Reply(
        status=run["status"],
        table=table,
        options=[o["key"] for o in asked["extra"]["options"]] if asked else [],
        notice=any(
            b["kind"] == "notice" and b["extra"].get("code") == "before_data_start"
            for b in turn.blocks
        ),
        detail=str(run.get("rejectReason") or ""),
        seconds=turn.seconds,
        calls=sum(e["kind"] == "model" for e in run.get("events", [])),
        tokens=run.get("tokens", 0),
        cost=Decimal(run.get("cost", 0)),
        trace={"query": queries[-1]["querySpec"]} if queries else {},
    )


def _item(
    case: Case,
    history: list[Reply],
    turns: list[Reply],
    chosen: str | None,
    oracle: Oracle,
    products: dict[str, str],
    broken: str = "",
) -> dict[str, Any]:
    if broken:
        verdict = Verdict("error", broken)
    else:
        try:
            verdict = grade_values(
                case, history, turns, lambda q: oracle.answer(case.scope, q), chosen, products
            )
        except Exception as exc:
            traceback.print_exc()
            verdict = Verdict("error", f"评分器异常：{type(exc).__name__} {exc}")
    every = [*history, *turns]
    item: dict[str, Any] = {
        "verdict": verdict.kind,
        "detail": verdict.detail[:500],
        "status": "→".join(r.status for r in turns),
        "notice": bool(turns and turns[-1].notice),
        "seconds": [round(r.seconds, 3) for r in every],
        "calls": sum(r.calls for r in every),
        "tokens": sum(r.tokens for r in every),
        "cost": str(sum((r.cost for r in every), Decimal(0))),
        "repairs": sum(len(r.trace.get("errors", [])) for r in every),
    }
    shown = every if not verdict.ok else turns[-1:]
    item["trace"] = [
        to_json(
            {
                "status": r.status,
                "detail": r.detail[:300],
                **{k: v for k, v in r.trace.items() if v},
                **(
                    {"columns": r.table.columns, "rows": r.table.rows[:6]}
                    if r.table and not verdict.ok
                    else {}
                ),
            }
        )
        for r in shown
    ]
    return item


def system_once(sessions: dict[str, Session], oracle: Oracle, products: dict[str, str]) -> Once:
    def once(case: Case) -> dict[str, Any]:
        session, thread = sessions[case.user], f"eval-{uuid4().hex}"
        done, chosen = Attempt(), None
        try:
            for q in case.history:
                done.history.append(session.ask(thread, q))
                if done.history[-1].status != "succeeded":
                    break
            else:
                first = session.ask(thread, case.question)
                done.turns.append(first)
                asked = first.block("clarification")
                if case.outcome == "clarify" and case.expect and asked:
                    if first.status == "interrupted":
                        chosen = choose(case.expect, from_turn(first).options)
                        done.turns.append(
                            session.choose(thread, asked["extra"]["interruptId"], chosen)
                        )
        except Exception as exc:
            done.broken = f"请求失败：{type(exc).__name__} {exc}"
        item = _item(
            case,
            [from_turn(t) for t in done.history],
            [from_turn(t) for t in done.turns],
            chosen,
            oracle,
            products,
            done.broken,
        )
        graded = case
        if chosen and case.expect:
            graded = case.model_copy(
                update={"expect": case.expect.model_copy(update={"metrics": [chosen]})}
            )
        try:
            old = grader.grade(
                graded,
                done,
                lambda q: oracle.answer(case.scope, q),
                lambda q: oracle.answer("all", q),
            )
        except Exception as exc:
            old = Verdict("error", f"评分器异常：{type(exc).__name__} {exc}")
        item["original"], item["original_detail"] = old.kind, old.detail[:500]
        return item

    return once


def baseline_once(
    base: Baseline, loop: asyncio.AbstractEventLoop, oracle: Oracle, products: dict[str, str]
) -> Once:
    async def play(case: Case) -> dict[str, Any]:
        talk = base.session(case.scope)
        history: list[Reply] = []
        turns: list[Reply] = []
        chosen, broken = None, ""
        try:
            for q in case.history:
                history.append(await talk.ask(q))
                if history[-1].status != "succeeded":
                    break
            else:
                first = await talk.ask(case.question)
                turns.append(first)
                if case.outcome == "clarify" and case.expect and first.status == "interrupted":
                    chosen = choose(case.expect, first.options)
                    turns.append(await talk.choose(chosen))
        except Exception as exc:
            traceback.print_exc()
            broken = f"请求失败：{type(exc).__name__} {exc}"
        return await asyncio.to_thread(
            _item, case, history, turns, chosen, oracle, products, broken
        )

    return lambda case: asyncio.run_coroutine_threadsafe(play(case), loop).result()


def _decide(kinds: list[str]) -> tuple[bool, str | None, int]:
    """按多数规则判定，返回是否通过、失败类型和用到的次数。"""

    for n in range(1, len(kinds) + 1):
        passed = decided(kinds[:n])
        if passed is not None:
            return passed, None if passed else failure_kind(kinds[:n]), n
    return False, failure_kind(kinds) if any(k != "pass" for k in kinds) else "error", len(kinds)


def evaluate(case: Case, once: Once) -> dict[str, Any]:
    """两种口径共用同一批执行，各自在得出结论后停止。"""

    attempts: list[dict[str, Any]] = []
    while len(attempts) < MAX_ATTEMPTS:
        attempts.append(once(case))
        keys = [k for k in ("verdict", "original") if k in attempts[0]]
        if all(decided([a[k] for a in attempts]) is not None for k in keys):
            break
    passed, failure, used = _decide([a["verdict"] for a in attempts])
    result: dict[str, Any] = {
        "id": case.id,
        "category": case.category,
        "user": case.user,
        "outcome": case.outcome,
        "question": " → ".join([*case.history, case.question]),
        "passed": passed,
        "failure": failure,
        "used": used,
        "attempts": attempts,
    }
    if "original" in attempts[0]:
        ok, why, n = _decide([a["original"] for a in attempts])
        result["original"] = {"passed": ok, "failure": why, "used": n}
    return result


def run_both(
    cases: list[Case],
    sides: dict[str, Once],
    workers: int = 4,
    budget: Decimal = BUDGET,
    log: Callable[[str], None] = print,
) -> dict[str, list[dict[str, Any]]]:
    """两边同时运行，各自使用相同的并发数。"""

    lock, spent = threading.Lock(), [Decimal(0)]

    def side(name: str) -> list[dict[str, Any]]:
        def counted(case: Case) -> dict[str, Any]:
            item = sides[name](case)
            with lock:
                spent[0] += Decimal(item["cost"])
            return item

        def one(case: Case) -> dict[str, Any] | None:
            with lock:
                if spent[0] >= budget:
                    return None
            r = evaluate(case, counted)
            log(f"{name} {case.id}: {'通过' if r['passed'] else LABELS[r['failure']]}")
            return r

        with ThreadPoolExecutor(workers) as pool:
            return [r for r in pool.map(one, cases) if r is not None]

    with ThreadPoolExecutor(len(sides)) as pool:
        return dict(zip(sides, pool.map(side, sides), strict=True))


# ---------- 汇总 ----------


def _rate(passed: int, total: int) -> dict[str, Any]:
    low, high = wilson(passed, total)
    return {"passed": passed, "cases": total, "ci95": [round(low, 4), round(high, 4)]}


def _used(r: dict[str, Any]) -> list[dict[str, Any]]:
    return r["attempts"][: r["used"]]


def _side(results: list[dict[str, Any]]) -> dict[str, Any]:
    used = [a for r in results for a in _used(r)]
    seconds = [s for a in used for s in a["seconds"]]
    return {
        **_rate(sum(r["passed"] for r in results), len(results)),
        "attempts": len(used),
        "failures": dict(Counter(r["failure"] for r in results if r["failure"]).most_common()),
        "requests": len(seconds),
        "model_calls": sum(a["calls"] for a in used),
        "tokens": sum(a["tokens"] for a in used),
        "cost": str(sum((Decimal(a["cost"]) for a in used), Decimal(0))),
        "repaired": sum(a.get("repairs", 0) > 0 for a in used),
        "latency": {
            "p50": percentile(seconds, 0.5),
            "p95": percentile(seconds, 0.95),
            "max": max(seconds, default=0.0),
        },
    }


def outcome(a: bool, b: bool) -> str:
    return {(True, True): "both", (True, False): "win", (False, True): "loss"}.get((a, b), "none")


def _paired(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    c = Counter(outcome(a, b) for a, b in pairs)
    return {
        "system": _rate(sum(a for a, _ in pairs), len(pairs)),
        "baseline": _rate(sum(b for _, b in pairs), len(pairs)),
        **{k: c[k] for k in ("win", "loss", "both", "none")},
        "p": round(mcnemar(c["win"], c["loss"]), 6),
    }


def summarize(results: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    other = {r["id"]: r for r in results["baseline"]}
    pairs = [(r, other[r["id"]]) for r in results["system"] if r["id"] in other]
    main = [(a, b) for a, b in pairs if a["category"] not in SEPARATE]
    apart = [(a, b) for a, b in pairs if a["category"] in SEPARATE]

    def score(group: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
        return _paired([(a["passed"], b["passed"]) for a, b in group])

    every = [a for side in results.values() for r in side for a in r["attempts"]]
    old = [a for a, _ in pairs]
    return {
        "main": score(main),
        "separate": score(apart),
        "all": score(pairs),
        "categories": {
            k: score(g) for k in CATEGORIES if (g := [p for p in pairs if p[0]["category"] == k])
        },
        "sides": {s: _side([p[i] for p in pairs]) for i, s in enumerate(SIDES)},
        "main_failures": {
            s: dict(Counter(p[i]["failure"] for p in main if p[i]["failure"]).most_common())
            for i, s in enumerate(SIDES)
        },
        "original": {
            **_rate(sum(r["original"]["passed"] for r in old), len(old)),
            "hard": {
                k: sum(x["original"] == k for r in old for x in r["attempts"]) for k in grader.HARD
            },
            "failures": dict(
                Counter(r["original"]["failure"] for r in old if r["original"]["failure"])
            ),
        },
        "total_cost": str(sum((Decimal(a["cost"]) for a in every), Decimal(0))),
        "grader_errors": sum(
            a["detail"].startswith("评分器异常")
            or a.get("original_detail", "").startswith("评分器异常")
            for a in every
        ),
    }


def _pct(r: dict[str, Any]) -> str:
    return f"{r['passed']}/{r['cases']}（{r['passed'] / max(r['cases'], 1):.1%}）"


def _ci(r: dict[str, Any]) -> str:
    return f"{r['ci95'][0]:.1%}–{r['ci95'][1]:.1%}"


def _p(p: float) -> str:
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def _cell(text: Any) -> str:
    return str(text).replace("|", "/").replace("\n", " ")


WORDS = {"win": "本系统胜", "loss": "基线胜", "both": "都通过", "none": "都失败"}


def render(report: dict[str, Any]) -> str:
    meta, s, res = report["meta"], report["summary"], report["results"]
    m = s["main"]
    other = {r["id"]: r for r in res["baseline"]}
    pairs = [(r, other[r["id"]]) for r in res["system"] if r["id"] in other]
    out = [
        "# 本系统与 text-to-SQL 基线对比",
        "",
        f"- 时间：{meta['start']} 至 {meta['end']}（北京时间），"
        f"两边同时运行，各 {meta['workers']} 并发",
        f"- 模型：`{meta['model']}`；提示词 `{meta['prompt']}` / `{meta['baseline']}`；"
        f"代码 `{meta['code']}`；题集 `{meta['suite']}`",
        "- 判定：双方都按结果数值比较，每题最多 3 次取多数，前两次一致即停止",
        f"- 完成 {len(pairs)}/{meta['planned']} 题，评分器异常 {s['grader_errors']} 次",
        "",
        "## 总体",
        "",
        "| | 通过 | 95% 置信区间（Wilson） |",
        "| --- | --- | --- |",
        *[f"| {n} | {_pct(m[k])} | {_ci(m[k])} |" for k, n in SIDES.items()],
        "",
        f"主对比样本 {m['system']['cases']} 题。逐题配对：本系统胜 {m['win']}，基线胜 {m['loss']}，"
        f"都通过 {m['both']}，都失败 {m['none']}。精确 McNemar 检验（双侧）p = {_p(m['p'])}。",
        "",
        "其他口径：",
        "",
        "| 口径 | 本系统 | 基线 | 胜/负 | p |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key, name in (
        ("separate", "数据覆盖不足（单列，只比数值）"),
        ("all", "全部题目"),
    ):
        x = s[key]
        out.append(
            f"| {name} | {_pct(x['system'])} | {_pct(x['baseline'])} | "
            f"{x['win']}/{x['loss']} | {_p(x['p'])} |"
        )
    o = s["original"]
    out += [
        "",
        f"本系统按原口径（比对查询语义）：{_pct(o)}，95% 置信区间 {_ci(o)}；"
        f"越权 {o['hard']['leak']} 次，数字错误 {o['hard']['number']} 次。",
        "",
        "## 分类对比",
        "",
        "| 类别 | 题数 | 本系统 | 基线 | 本系统胜 | 基线胜 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for k, x in s["categories"].items():
        name = CATEGORIES[k] + ("（单列）" if k in SEPARATE else "")
        out.append(
            f"| {name} | {x['system']['cases']} | {x['system']['passed']} | "
            f"{x['baseline']['passed']} | {x['win']} | {x['loss']} |"
        )
    out += ["", "## 成本与延迟", "", "按全部题目统计，只计统一口径用到的执行。", ""]
    out += ["| | 本系统 | 基线 |", "| --- | --- | --- |"]
    a, b = s["sides"]["system"], s["sides"]["baseline"]

    def row(name: str, f: Callable[[dict[str, Any]], str]) -> str:
        return f"| {name} | {f(a)} | {f(b)} |"

    out += [
        row("执行次数", lambda x: str(x["attempts"])),
        row("模型调用", lambda x: str(x["model_calls"])),
        row("token", lambda x: str(x["tokens"])),
        row("成本（元）", lambda x: f"{Decimal(x['cost']):.4f}"),
        row("平均每题成本（元）", lambda x: f"{Decimal(x['cost']) / max(x['cases'], 1):.4f}"),
        row("延迟 P50（秒）", lambda x: f"{x['latency']['p50']:.2f}"),
        row("延迟 P95（秒）", lambda x: f"{x['latency']['p95']:.2f}"),
        row("最长延迟（秒）", lambda x: f"{x['latency']['max']:.2f}"),
        "",
        f"延迟按单次请求计。本轮实际总花费 {Decimal(s['total_cost']):.4f} 元"
        "（含为原口径多跑的执行），按配置单价估算。"
        f"基线有 {b['repaired']} 次执行触发了修正。",
        "",
        "## 失败分类（主对比）",
        "",
        "| 类型 | 本系统 | 基线 |",
        "| --- | --- | --- |",
    ]
    fa, fb = s["main_failures"]["system"], s["main_failures"]["baseline"]
    for k in LABELS:
        if k in fa or k in fb:
            out.append(f"| {LABELS[k]} | {fa.get(k, 0)} | {fb.get(k, 0)} |")

    apart = [p for p in pairs if p[0]["category"] in SEPARATE]
    if apart:
        out += ["", "## 单列：数据覆盖不足", ""]
        out += [
            "| 编号 | 本系统数值 | 本系统提示 | 基线数值 | 基线提示 |",
            "| --- | --- | --- | --- | --- |",
        ]
        for x, y in apart:
            cells = []
            for r in (x, y):
                used = _used(r)
                cells += [
                    "通过" if r["passed"] else "失败",
                    f"{sum(u['notice'] for u in used)}/{len(used)}",
                ]
            out.append(f"| {x['id']} | {' | '.join(cells)} |")

    out += ["", "## 失败案例", ""]
    for i, name in enumerate(SIDES.values()):
        out += [f"### {name}", ""]
        for p in pairs:
            r = p[i]
            if r["passed"]:
                continue
            bad = next((u for u in _used(r) if u["verdict"] == r["failure"]), r["attempts"][0])
            out.append(
                f"- **{r['id']}**（`{r['user']}`）{r['question']}："
                f"{LABELS[r['failure']]}，{_cell(bad['detail'])[:200]}"
            )
            sql = bad["trace"][-1].get("sql") if bad["trace"] else None
            if sql:
                out.append(f"  - `{' '.join(sql.split())[:700]}`")
        out.append("")

    diff = [x for x, _ in pairs if x["passed"] != x["original"]["passed"]]
    if diff:
        out += ["## 本系统两种口径不一致的题", ""]
        for x in diff:
            out.append(
                f"- {x['id']} {x['question']}：原口径"
                f"{grader.LABELS[x['original']['failure'] or 'pass']}，"
                f"统一口径{LABELS[x['failure'] or 'pass']}"
            )
        out.append("")

    out += ["## 逐题胜负", "", "| 编号 | 结果 | 本系统 | 基线 | 原口径 | 问题 |"]
    out.append("| --- | --- | --- | --- | --- | --- |")
    for x, y in pairs:
        out.append(
            f"| {x['id']} | {WORDS[outcome(x['passed'], y['passed'])]} | "
            f"{LABELS[x['failure'] or 'pass']} | {LABELS[y['failure'] or 'pass']} | "
            f"{grader.LABELS[x['original']['failure'] or 'pass']} | {_cell(x['question'])} |"
        )
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="本系统与基线对比评测")
    parser.add_argument("--only", nargs="*", help="只运行指定编号或类别")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 9))
    parser.add_argument("--budget", type=Decimal, default=BUDGET, help="两边合计成本上限（元）")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--force", action="store_true", help="覆盖已有结果")
    args = parser.parse_args()
    suite = load_suite()
    cases = [c for c in suite.cases if not args.only or {c.id, c.category} & {*args.only}]
    if not cases:
        parser.error("没有匹配的案例")
    if (args.out / "compare.json").exists() and not args.force:
        parser.error("结果已存在，请用 --out 指定其他目录或加 --force 覆盖")

    base = Settings(model_provider="openai")
    start = _now()
    with fresh_database(base) as settings, open_oracle(settings) as oracle, ExitStack() as stack:
        products = {
            str(r["product_id"]): r["name"]
            for r in oracle.fetch("all", "SELECT product_id, name FROM biz.v_products")
        }
        loop = asyncio.new_event_loop()
        threading.Thread(target=loop.run_forever, daemon=True).start()
        model = build_chat_model(
            settings.model_copy(
                update={"model_max_tokens": max(MAX_TOKENS, settings.model_max_tokens)}
            )
        )
        baseline = Baseline(model, Executor(settings, stack), suite.today, settings)
        client = stack.enter_context(TestClient(create_application(settings=settings)))
        sessions = {u: Session(client, u) for u in sorted({c.user for c in cases})}
        results = run_both(
            cases,
            {
                "system": system_once(sessions, oracle, products),
                "baseline": baseline_once(baseline, loop, oracle, products),
            },
            args.workers,
            args.budget,
            lambda msg: print(msg, flush=True),
        )
        asyncio.run_coroutine_threadsafe(model.aclose(), loop).result()
        loop.call_soon_threadsafe(loop.stop)

    report = {
        "meta": {
            "start": start,
            "end": _now(),
            "model": base.model_name,
            "prompt": PROMPT_VERSION,
            "baseline": BASELINE_VERSION,
            "semantic": semantic_version(),
            "code": code_version(base.code_version),
            "suite": hashlib.sha256(CASES.read_bytes()).hexdigest()[:12],
            "planned": len(cases),
            "workers": args.workers,
        },
        "summary": summarize(results),
        "results": results,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "compare.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8"
    )
    (args.out / "compare.md").write_text(render(report), encoding="utf-8")
    print(json.dumps(report["summary"]["main"], ensure_ascii=False))
    if any(len(r) < len(cases) for r in results.values()):
        return 2
    summary = report["summary"]
    return 1 if summary["grader_errors"] or any(summary["original"]["hard"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
