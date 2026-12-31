"""用真实模型手动运行冒烟案例，不进 CI。

用法：PYTHONPATH=backend uv run python -m evals.smoke [--only 案例编号] [--save]
需要已迁移并灌入默认模拟数据的数据库，以及 DEEPSEEK_API_KEY。
"""

import argparse
import json
import sys
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml
from fastapi.testclient import TestClient

from app.agent.prompts import PROMPT_VERSION
from app.infra.settings import Settings
from app.main import create_application
from app.modules.semantic.query import CN_TZ

HERE = Path(__file__).parent
# 整轮冒烟的花费上限，超过后不再执行后续案例。
BUDGET = Decimal("0.5")


def load_cases() -> list[dict[str, Any]]:
    return yaml.safe_load((HERE / "cases.yaml").read_text(encoding="utf-8"))["cases"]


def _events(body: str) -> list[dict[str, Any]]:
    return [json.loads(line[5:]) for line in body.splitlines() if line.startswith("data:")]


def check(expect: dict[str, Any], run: dict[str, Any], blocks: list[dict[str, Any]]) -> list[str]:
    problems = []
    if run["status"] != expect["status"]:
        problems.append(f"状态为 {run['status']}，期望 {expect['status']}")
    if "intent" in expect and run["intent"] != expect["intent"]:
        problems.append(f"意图为 {run['intent']}，期望 {expect['intent']}")
    if expect.get("notice") and not any(b["kind"] == "notice" for b in blocks):
        problems.append("缺少数据覆盖提示")
    for e in run["events"]:
        if e["name"] == "check_numbers" and e["detail"].get("source") == "fallback":
            problems.append("模型挑选的要点无效")
    wanted = expect.get("query")
    if wanted:
        if not run["queries"]:
            return [*problems, "没有查询结果"]
        spec = dict(run["queries"][-1]["querySpec"])
        spec["filters"] = {f["dimension"]: f["value"] for f in spec["filters"]}
        for key, value in wanted.items():
            actual = spec.get(key)
            if key == "metrics" and actual:
                actual, value = sorted(actual), sorted(value)
            if actual != value:
                problems.append(f"{key} 为 {actual}，期望 {value}")
    return problems


def _turn(
    client: TestClient, thread: str, body: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    run_id = uuid4().hex
    response = client.post("/api/ask", json={"threadId": thread, "runId": run_id, **body})
    response.raise_for_status()
    blocks = [
        e["value"]
        for e in _events(response.text)
        if e["type"] == "CUSTOM" and e.get("name") == "content_block"
    ]
    items = client.get("/api/runs", params={"client_run_id": run_id}).json()["items"]
    return client.get(f"/api/runs/{items[0]['runId']}").json(), blocks


def run_case(client: TestClient, case: dict[str, Any], thread: str) -> dict[str, Any]:
    client.post("/api/auth/demo", json={"identity_id": case["user"]}).raise_for_status()
    start = time.monotonic()
    message = {"id": uuid4().hex, "role": "user", "content": case["question"]}
    run, blocks = _turn(client, thread, {"messages": [message]})
    runs, expect, problems, prefix = [run], case["expect"], [], ""
    if "choose" in case:
        asked = next((b for b in blocks if b["kind"] == "clarification"), None)
        if run["status"] != "interrupted" or asked is None:
            problems.append("没有进入澄清")
        else:
            options = [o["key"] for o in asked["extra"]["options"]]
            metric = case["choose"] if case["choose"] in options else options[0]
            prefix = f"澄清：{asked['body']}（候选 {','.join(options)}）→ 选 {metric}。"
            entry = {
                "interruptId": asked["extra"]["interruptId"],
                "status": "resolved",
                "payload": {"metric": metric},
            }
            run, blocks = _turn(client, thread, {"messages": [], "resume": [entry]})
            runs.append(run)
            expect = {**expect, "query": {**expect["query"], "metrics": [metric]}}
    seconds = time.monotonic() - start
    answer = prefix + " ".join(b["body"] for b in blocks if b["kind"] not in ("table", "evidence"))
    return {
        "id": case["id"],
        "problems": problems + check(expect, run, blocks),
        "status": "→".join(r["status"] for r in runs),
        "seconds": seconds,
        "tokens": sum(r["tokens"] for r in runs),
        "cost": sum((Decimal(r["cost"]) for r in runs), Decimal(0)),
        "calls": sum(e["kind"] == "model" for r in runs for e in r["events"]),
        "answer": answer.replace("\n", " "),
        "model": run["model"],
        "version": run["codeVersion"],
    }


def summarize(results: list[dict[str, Any]], total: int) -> str:
    passed = sum(not r["problems"] for r in results)
    cost = sum((r["cost"] for r in results), Decimal(0))
    tokens = sum(r["tokens"] for r in results)
    now = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M")
    lines = [
        "# 真实模型冒烟结果",
        "",
        f"- 时间：{now}（北京时间）",
        f"- 模型：`{results[0]['model']}`，提示词版本 `{PROMPT_VERSION}`，"
        f"代码版本 `{results[0]['version']}`",
        f"- 通过：{passed}/{total}（执行 {len(results)} 个，每个案例跑一次）",
        f"- 用量：{tokens} token，成本 {cost:.4f} 元（按配置单价估算）",
        "",
        "| 案例 | 结果 | 状态 | 模型调用 | 耗时(秒) | token | 成本(元) | 输出 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        verdict = "失败：" + "；".join(r["problems"]) if r["problems"] else "通过"
        lines.append(
            f"| {r['id']} | {verdict} | {r['status']} | {r['calls']} | {r['seconds']:.1f} "
            f"| {r['tokens']} | {r['cost']:.4f} | {r['answer'].replace('|', '/')} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="真实模型冒烟测试")
    parser.add_argument("--only", nargs="*", help="只运行指定案例")
    parser.add_argument("--save", action="store_true", help="把摘要写入 smoke-result.md")
    args = parser.parse_args()

    cases = [c for c in load_cases() if not args.only or c["id"] in args.only]
    if not cases:
        parser.error("没有匹配的案例")
    app = create_application(settings=Settings(model_provider="openai"))
    threads: dict[str, str] = {}
    results: list[dict[str, Any]] = []
    with TestClient(app) as client:
        for case in cases:
            if sum(r["cost"] for r in results) >= BUDGET:
                print("已达冒烟预算，停止。")
                break
            thread = threads.setdefault(case.get("thread", case["id"]), f"eval-{uuid4().hex}")
            result = run_case(client, case, thread)
            results.append(result)
            print(f"{result['id']}: {'失败' if result['problems'] else '通过'}", flush=True)

    report = summarize(results, len(cases))
    print(report)
    if args.save:
        (HERE / "smoke-result.md").write_text(report, encoding="utf-8")
    ok = len(results) == len(cases) and not any(r["problems"] for r in results)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
