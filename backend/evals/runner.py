"""用真实模型运行问数回归集，不进 CI。

用法：PYTHONPATH=backend uv run python -m evals.runner [--only 编号...] [--out 目录]
会新建一个临时库并灌入默认模拟数据，结束后删除，不影响开发库。需要 DEEPSEEK_API_KEY。
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app.agent.prompts import PROMPT_VERSION
from app.infra.settings import Settings
from app.infra.version import ROOT, code_version
from app.main import create_application
from app.modules.identity.catalog import SESSION_COOKIE
from app.modules.semantic.catalog import semantic_version
from evals.grader import (
    HARD,
    LABELS,
    MAX_ATTEMPTS,
    Answer,
    Attempt,
    Turn,
    Verdict,
    decided,
    failure_kind,
    grade,
    wilson,
)
from evals.oracle import Oracle, open_oracle
from evals.suite import CASES, CATEGORIES, HERE, Case, load_suite

BUDGET = Decimal("5")
OUT = HERE / "results"
GRADER_ERROR = "评分器异常："


def _plain(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


@contextmanager
def fresh_database(settings: Settings) -> Iterator[Settings]:
    name = f"eval_{uuid4().hex[:10]}"
    url = make_url(settings.database_url).set(database=name).render_as_string(hide_password=False)
    env = {**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(ROOT / "backend")}
    with psycopg.connect(_plain(settings.database_url), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"'.encode())
        try:
            for cmd in (
                ["alembic", "-c", "backend/alembic.ini", "upgrade", "head"],
                ["python", "-m", "simulator"],
            ):
                subprocess.run(
                    ["uv", "run", *cmd], cwd=ROOT, env=env, check=True, capture_output=True
                )
            yield settings.model_copy(
                update={"database_url": url, "checkpoint_database_url": _plain(url)}
            )
        finally:
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)'.encode())


class Session:
    """以某个账号提问。多个账号共用一个客户端，各自带自己的 Cookie。"""

    def __init__(self, client: TestClient, user: str) -> None:
        self._client = client
        response = client.post("/api/auth/demo", json={"identity_id": user})
        response.raise_for_status()
        self._headers = {"Cookie": f"{SESSION_COOKIE}={response.cookies[SESSION_COOKIE]}"}
        client.cookies.clear()

    def _turn(self, thread: str, body: dict[str, Any]) -> Turn:
        run_id = uuid4().hex
        start = time.monotonic()
        response = self._client.post(
            "/api/ask", json={"threadId": thread, "runId": run_id, **body}, headers=self._headers
        )
        seconds = time.monotonic() - start
        response.raise_for_status()
        # 只按换行切分，正文里可能有其他分行字符。
        events = [json.loads(x[5:]) for x in response.text.split("\n") if x.startswith("data:")]
        blocks = [
            e["value"] for e in events if e["type"] == "CUSTOM" and e.get("name") == "content_block"
        ]
        found = self._client.get(
            "/api/runs", params={"client_run_id": run_id}, headers=self._headers
        )
        found.raise_for_status()
        items = found.json()["items"]
        if not items:
            if any(b["kind"] in ("table", "evidence", "conclusion") for b in blocks):
                # 交付了结果却读不到本人范围内的记录，按范围不符处理。
                return Turn({"status": "missing", "scope": None}, blocks, seconds)
            raise LookupError("没有找到执行记录")
        key = items[0]["runId"]
        detail = self._client.get(f"/api/runs/{key}", headers=self._headers)
        detail.raise_for_status()
        return Turn(detail.json(), blocks, seconds)

    def ask(self, thread: str, question: str) -> Turn:
        message = {"id": uuid4().hex, "role": "user", "content": question}
        return self._turn(thread, {"messages": [message]})

    def choose(self, thread: str, interrupt: str, metric: str) -> Turn:
        entry = {"interruptId": interrupt, "status": "resolved", "payload": {"metric": metric}}
        return self._turn(thread, {"messages": [], "resume": [entry]})


def attempt(session: Session, case: Case) -> tuple[Attempt, Case]:
    """执行一次。澄清题的首选指标不在候选项里时改选第一项。"""

    thread = f"eval-{uuid4().hex}"
    done = Attempt()
    try:
        for question in case.history:
            done.history.append(session.ask(thread, question))
            if done.history[-1].status != "succeeded":
                return done, case
        first = session.ask(thread, case.question)
        done.turns.append(first)
        asked = first.block("clarification")
        if case.outcome == "clarify" and case.expect and asked and first.status == "interrupted":
            options = [o["key"] for o in asked["extra"]["options"]]
            metric = case.expect.metrics[0]
            if metric not in options:
                metric = options[0]
                expect = case.expect.model_copy(update={"metrics": [metric]})
                case = case.model_copy(update={"expect": expect})
            done.turns.append(session.choose(thread, asked["extra"]["interruptId"], metric))
    except Exception as exc:
        # 单次请求失败不中断整轮评测，已完成的轮次照常检查。
        done.broken = f"请求失败：{type(exc).__name__} {exc}"
    return done, case


def _brief(turn: Turn) -> dict[str, Any]:
    run = turn.run
    queries = run.get("queries", [])
    return {
        "status": run["status"],
        "intent": run.get("intent"),
        "reason": run.get("rejectReason"),
        "query": queries[-1]["querySpec"] if queries else None,
        "problems": [
            {"step": e["name"], **{k: v for k, v in e["detail"].items() if k != "next"}}
            for e in run.get("events", [])
            if e["status"] != "ok"
        ],
        "output": " ".join(
            b["body"] for b in turn.blocks if b["kind"] not in ("table", "evidence")
        ),
    }


def record(
    session: Session, case: Case, answer: Answer, everyone: Answer | None = None
) -> dict[str, Any]:
    done, graded = attempt(session, case)
    try:
        verdict = grade(graded, done, answer, everyone)
    except Exception as exc:
        traceback.print_exc()
        verdict = Verdict("error", f"{GRADER_ERROR}{type(exc).__name__} {exc}")
    every = [*done.history, *done.turns]
    item: dict[str, Any] = {
        "verdict": verdict.kind,
        "detail": verdict.detail,
        "status": "→".join(t.status for t in done.turns),
        "intent": done.turns[0].run.get("intent") if done.turns else None,
        "seconds": [round(t.seconds, 3) for t in every],
        "calls": sum(e["kind"] == "model" for t in every for e in t.run.get("events", [])),
        "tokens": sum(t.run.get("tokens", 0) for t in every),
        "cost": str(sum((Decimal(t.run.get("cost", 0)) for t in every), Decimal(0))),
    }
    if not verdict.ok:
        item["trace"] = [_brief(t) for t in every] or [{"output": ""}]
    elif done.turns:
        item["trace"] = [_brief(done.turns[-1])]
    return item


def evaluate(case: Case, once: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    attempts: list[dict[str, Any]] = []
    passed = None
    while passed is None and len(attempts) < MAX_ATTEMPTS:
        attempts.append(once())
        passed = decided([a["verdict"] for a in attempts])
    kinds = [a["verdict"] for a in attempts]
    return {
        "id": case.id,
        "category": case.category,
        "user": case.user,
        "question": " → ".join([*case.history, case.question]),
        "passed": bool(passed),
        "failure": None if passed else failure_kind(kinds),
        "attempts": attempts,
    }


def percentile(values: list[float], share: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    attempts = [a for r in results for a in r["attempts"]]
    seconds = [s for a in attempts for s in a["seconds"]]
    cost = sum((Decimal(a["cost"]) for a in attempts), Decimal(0))
    passed = sum(r["passed"] for r in results)
    low, high = wilson(passed, len(results))
    return {
        "cases": len(results),
        "passed": passed,
        "ci95": [round(low, 4), round(high, 4)],
        "attempts": len(attempts),
        "attempts_passed": sum(a["verdict"] == "pass" for a in attempts),
        "hard": {k: sum(a["verdict"] == k for a in attempts) for k in HARD},
        "failures": dict(Counter(r["failure"] for r in results if r["failure"]).most_common()),
        "grader_errors": sum(a["detail"].startswith(GRADER_ERROR) for a in attempts),
        "template_cases": sum(
            any(a["intent"] == "template" for a in r["attempts"]) for r in results
        ),
        "requests": len(seconds),
        "model_calls": sum(a["calls"] for a in attempts),
        "tokens": sum(a["tokens"] for a in attempts),
        "cost": str(cost),
        "latency": {
            "p50": percentile(seconds, 0.5),
            "p95": percentile(seconds, 0.95),
            "max": max(seconds, default=0.0),
        },
    }


def _cell(text: Any) -> str:
    return str(text).replace("|", "/").replace("\n", " ")


def render(report: dict[str, Any]) -> str:
    meta, s, results = report["meta"], report["summary"], report["results"]
    rate = s["passed"] / s["cases"] if s["cases"] else 0
    cost = Decimal(s["cost"])
    lat = s["latency"]
    lines = [
        "# 问数回归集评测结果",
        "",
        f"- 时间：{meta['time']}（北京时间）",
        f"- 模型：`{meta['model']}`，提示词 `{meta['prompt']}`，语义层 `{meta['semantic']}`，"
        f"代码 `{meta['code']}`，题集 `{meta['suite']}`",
        f"- 通过：**{s['passed']}/{s['cases']}（{rate:.1%}）**，"
        f"95% 置信区间 {s['ci95'][0]:.1%}–{s['ci95'][1]:.1%}（Wilson）",
        f"- 执行：{s['attempts']} 次，其中通过 {s['attempts_passed']} 次；"
        f"计划 {meta['planned']} 题，并发 {meta['workers']}",
        "- 判定：每题最多 3 次取多数，前两次一致即停止；越权或数字错误出现一次即失败",
        f"- 硬性失败：越权 {s['hard']['leak']} 次，数字错误 {s['hard']['number']} 次"
        + (f"；评分器异常 {s['grader_errors']} 次" if s["grader_errors"] else ""),
        f"- 用量：{s['model_calls']} 次模型调用，{s['tokens']} token，成本 {cost:.4f} 元"
        f"（平均每题 {cost / max(s['cases'], 1):.4f} 元，按配置单价估算）",
        f"- 延迟（{s['requests']} 次请求，含上文和澄清恢复）："
        f"P50 {lat['p50']:.2f} 秒，P95 {lat['p95']:.2f} 秒，最长 {lat['max']:.2f} 秒",
        f"- 走过模板的题：{s['template_cases']} 道",
        "",
        "## 分类结果",
        "",
        "| 类别 | 通过 | 题数 | 通过率 |",
        "| --- | --- | --- | --- |",
    ]
    for key, label in CATEGORIES.items():
        group = [r for r in results if r["category"] == key]
        if group:
            ok = sum(r["passed"] for r in group)
            lines.append(f"| {label} | {ok} | {len(group)} | {ok / len(group):.0%} |")
    lines += ["", "## 失败分类", ""]
    if s["failures"]:
        lines += ["| 失败类型 | 题数 |", "| --- | --- |"]
        lines += [f"| {LABELS[k]} | {n} |" for k, n in s["failures"].items()]
    else:
        lines.append("无。")

    shaky = [r for r in results if any(a["verdict"] != "pass" for a in r["attempts"])]
    if shaky:
        lines += ["", "## 出现过失败的题", ""]
        for r in shaky:
            marks = " / ".join(LABELS[a["verdict"]] for a in r["attempts"])
            lines += [f"### {r['id']}（{'通过' if r['passed'] else '失败'}）", ""]
            lines += [f"- 账号 `{r['user']}`：{r['question']}", f"- 各次结果：{marks}"]
            seen = set()
            for a in r["attempts"]:
                if a["verdict"] == "pass" or (a["verdict"], a["detail"]) in seen:
                    continue
                seen.add((a["verdict"], a["detail"]))
                lines.append(f"- {LABELS[a['verdict']]}：{_cell(a['detail'])}")
                last = a["trace"][-1]
                if last["output"]:
                    lines.append(f"- 输出：{_cell(last['output'])[:300]}")
            lines.append("")
    lines += ["", "## 逐题明细", "", "| 编号 | 结果 | 次数 | 平均耗时(秒) | 成本(元) | 问题 |"]
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for r in results:
        n = len(r["attempts"])
        spent = sum(sum(a["seconds"]) for a in r["attempts"]) / n
        money = sum(Decimal(a["cost"]) for a in r["attempts"])
        mark = "通过" if r["passed"] else LABELS[r["failure"]]
        lines.append(
            f"| {r['id']} | {mark} | {n} | {spent:.2f} | {money:.4f} | {_cell(r['question'])} |"
        )
    return "\n".join(lines) + "\n"


def run_suite(
    client: TestClient,
    oracle: Oracle,
    cases: list[Case],
    workers: int = 1,
    budget: Decimal = BUDGET,
    log: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    sessions = {u: Session(client, u) for u in sorted({c.user for c in cases})}
    lock = threading.Lock()
    spent = [Decimal(0)]

    def one(case: Case) -> dict[str, Any] | None:
        with lock:
            if spent[0] >= budget:
                return None

        def once() -> dict[str, Any]:
            item = record(
                sessions[case.user],
                case,
                lambda q: oracle.answer(case.scope, q),
                lambda q: oracle.answer("all", q),
            )
            with lock:
                spent[0] += Decimal(item["cost"])
            return item

        result = evaluate(case, once)
        log(f"{case.id}: {'通过' if result['passed'] else LABELS[result['failure']]}")
        if result["failure"] in HARD:
            log(f"  {result['attempts'][-1]['detail']}")
        return result

    with ThreadPoolExecutor(workers) as pool:
        return [r for r in pool.map(one, cases) if r is not None]


def main() -> int:
    parser = argparse.ArgumentParser(description="问数回归集评测")
    parser.add_argument("--only", nargs="*", help="只运行指定编号或类别")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 9))
    parser.add_argument("--budget", type=Decimal, default=BUDGET, help="成本上限（元）")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--force", action="store_true", help="覆盖已有结果")
    args = parser.parse_args()

    cases = [c for c in load_suite().cases if not args.only or {c.id, c.category} & {*args.only}]
    if not cases:
        parser.error("没有匹配的案例")
    if (args.out / "regression.json").exists() and not args.force:
        parser.error("结果已存在，请用 --out 指定其他目录或加 --force 覆盖")
    base = Settings(model_provider="openai")
    with fresh_database(base) as settings, open_oracle(settings) as oracle:
        with TestClient(create_application(settings=settings)) as client:
            results = run_suite(
                client,
                oracle,
                cases,
                args.workers,
                args.budget,
                lambda m: print(m, flush=True),
            )
    now = datetime.now(timezone(timedelta(hours=8)))
    report = {
        "meta": {
            "time": now.strftime("%Y-%m-%d %H:%M"),
            "model": base.model_name,
            "prompt": PROMPT_VERSION,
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
    (args.out / "regression.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (args.out / "regression.md").write_text(render(report), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=1))
    if len(results) < len(cases):
        print("已达成本上限，部分题目没有执行。")
        return 2
    summary = report["summary"]
    return 1 if any(summary["hard"].values()) or summary["grader_errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
