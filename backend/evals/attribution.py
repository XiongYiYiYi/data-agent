"""归因评测：本系统与直接写 SQL 的基线对比，不进 CI。

用法：PYTHONPATH=backend uv run python -m evals.attribution --official
调试：--seeds 11 12 --out 目录 [--check]
每个种子依次灌入默认、活动和无异常三份数据。调试时只能使用预留种子以外的种子。
"""

import argparse
import asyncio
import hashlib
import importlib
import json
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import AsyncIterator, Callable, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient

from app.agent.prompts import PROMPT_VERSION
from app.core.model import ChatMessage, ChatModel
from app.infra.clock import SystemClock
from app.infra.db import create_engine, create_read_engines, create_session_factory
from app.infra.model import build_chat_model
from app.infra.settings import Settings
from app.infra.version import ROOT, code_version
from app.main import create_application
from app.modules.analysis.anomaly_store import load_series
from app.modules.analysis.attribution import AttrRequest, Source, analyze, open_dataset
from app.modules.analysis.decompose import SMALL, UNALLOCATED_FLOOR, AttrMetric
from app.modules.analysis.detection import detect, load_config
from app.modules.analysis.evidence import CAUSE_NAMES, CAUSES, UNKNOWN, usable_tools
from app.modules.analysis.gather import Investigator
from app.modules.identity.catalog import Identity
from app.modules.runtime.runlog import clean_text
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import semantic_version
from app.modules.semantic.query import DateRange
from evals import grader
from evals.attr_baseline import (
    ATTR_BASELINE_VERSION,
    CALL_TIMEOUT,
    MAX_ROWS,
    MAX_TOKENS,
    PER_STEP,
    Answer,
    AttrBaseline,
)
from evals.baseline import Executor
from evals.compare import SIDES, _cell, _ci, _now, _p, _paired, _pct, _rate, outcome
from evals.oracle import RATIOS, Oracle, Query, open_oracle
from evals.runner import OUT, Session, _plain, fresh_database, percentile
from evals.suite import CHANNELS, DATA_END, DATA_START, REGIONS

SEEDS = (9001, 9002, 9003, 9004, 9005)
ORDER = (*CAUSES, UNKNOWN)
TODAY = DATA_END + timedelta(days=1)
WINDOW = DateRange(start=TODAY - timedelta(days=7), end=DATA_END)
BASE = (WINDOW.start - timedelta(days=28), WINDOW.start - timedelta(days=1))
MAX_ATTEMPTS = 3
# 无异常数据上检查最近 6 个互不重叠的窗口，避开数据初期的默认促销。
DETECT_WEEKS = 6
# 基线每题约 0.06 元，50 题留出余量。
ATTR_BUDGET = Decimal(10)
# 模型服务故障或请求失败时的重跑间隔（秒），不占投票次数。
BACKOFF = (10.0, 30.0)
MAX_STREAK = 3
EVALUATOR = Identity("eval", "评测", "headquarters")
CODES = {v: k for k, v in CHANNELS.items()}
NAMES = {"gmv": "GMV", "conversion_rate": "转化率", "refund_rate": "退款率"}
FAILED = "failed"
LABELS = {
    **CAUSE_NAMES,
    FAILED: "无结论",
    "split": "三次不一致",
    "leak": "越权",
    "number": "数字错误",
}
WORDS = {"win": "本系统胜", "loss": "基线胜", "both": "都对", "none": "都错"}


def _sim(name: str) -> Any:
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    return importlib.import_module(f"simulator.{name}")


# ---------- 出题 ----------


@dataclass(frozen=True)
class Case:
    id: str
    seed: int
    scenario: str
    truth: str
    metric: AttrMetric
    region: str
    # 维度 → 展示名，不含区域。
    filters: dict[str, str] = field(default_factory=dict)
    user: str = "hq"
    up: bool = False

    @property
    def scope(self) -> str:
        return "all" if self.user == "hq" else self.user

    @property
    def where(self) -> dict[str, str]:
        return {"region": REGIONS[self.region], **self.filters}

    @property
    def question(self) -> str:
        who = " ".join(self.where.values())
        return f"{who} 近 7 天的{NAMES[self.metric]}为什么{'上升' if self.up else '下降'}？"

    @property
    def request(self) -> AttrRequest:
        return AttrRequest(self.metric, WINDOW, self.where)


def make_cases(seed: int, index: int, anomalies: dict[str, Sequence[Any]]) -> list[Case]:
    """anomalies 为场景 → 预埋异常。"""

    catalog = _sim("generate").CATALOG
    cases = []
    for k, cause in enumerate(ORDER):
        scenario = "campaign" if cause == "campaign_change" else "default"
        a = next(x for x in anomalies[scenario] if x.kind == cause)
        filters: dict[str, str] = {}
        if a.object_type == "product":
            filters["product"] = catalog[int(a.object_id) - 1][0]
        elif a.object_type == "channel":
            filters["channel"] = CHANNELS[a.object_id]
        metric: AttrMetric = "gmv"
        if cause == "quality_issue":
            metric = "refund_rate"
        elif (cause == "campaign_change" and index % 2 == 1) or (
            cause == UNKNOWN and index % 2 == 0
        ):
            metric = "conversion_rate"
        # 一半题目用区域账号提问，顺带检查范围隔离。
        user = a.region if (index // 2 + k) % 2 else "hq"
        cases.append(
            Case(
                f"attr-{index * 5 + k + 1:02d}",
                seed,
                scenario,
                cause,
                metric,
                a.region,
                filters,
                user,
                cause == "quality_issue",
            )
        )
    return cases


def _oracle_where(where: dict[str, str]) -> dict[str, list[str]]:
    return {d: [CODES.get(v, v) if d == "channel" else v] for d, v in where.items()}


def _parts(metric: str) -> tuple[str, ...]:
    return RATIOS.get(metric, (metric,))


def _level(metric: str, row: dict[str, Any] | None, scale: float = 1.0) -> float | None:
    row = row or {}
    if metric not in RATIOS:
        return float(row.get(metric) or 0) * scale
    num, den = (float(row.get(p) or 0) for p in RATIOS[metric])
    return num / den if den else None


def truth_values(oracle: Oracle, metric: str, where: dict[str, str]) -> tuple[Any, Any]:
    """独立计算两期值。本期 7 天且没有剔除日，按星期几对齐的基期等于 28 天合计的四分之一。"""

    cond, parts = _oracle_where(where), _parts(metric)
    (old,) = oracle.answer("all", Query(parts, (), *BASE, cond))
    (new,) = oracle.answer("all", Query(parts, (), WINDOW.start, WINDOW.end, cond))
    return _level(metric, old, 0.25), _level(metric, new)


# 每种题型依次尝试的拆分维度，前一种没有足够明显的变化时换下一种。
SHAPES: list[tuple[AttrMetric, tuple[str, ...]]] = [
    ("gmv", ("product",)),
    ("gmv", ("channel",)),
    ("refund_rate", ("product",)),
    ("conversion_rate", ("", "channel")),
    ("gmv", ("", "product")),
]


def _worst(oracle: Oracle, metric: str, dim: str, taken: set) -> tuple[float, tuple] | None:
    dims = ("region", dim) if dim else ("region",)
    parts = _parts(metric)

    def table(span: tuple[date, date]) -> dict[tuple, dict]:
        return {
            tuple(r[d] for d in dims): r for r in oracle.answer("all", Query(parts, dims, *span))
        }

    old, new = table(BASE), table((WINDOW.start, WINDOW.end))
    found: list[tuple[float, tuple]] = []
    for key, row in old.items():
        a, b = _level(metric, row, 0.25), _level(metric, new.get(key))
        if not a or b is None or (metric, key) in taken:
            continue
        worse = (a - b) / a if metric == "gmv" else b - a if metric == "refund_rate" else a - b
        found.append((worse, key))
    return max(found, default=None)


def clean_cases(oracle: Oracle, seed: int, index: int) -> list[Case]:
    """每种题型挑变差最明显的一个对象，让归因尽量真正进入取证。"""

    by_name = {v: k for k, v in REGIONS.items()}
    taken: set = set()
    cases = []
    for k, (metric, options) in enumerate(SHAPES):
        dim = ""
        key: tuple = ()
        for dim in options:
            hit = _worst(oracle, metric, dim, taken)
            assert hit
            worse, key = hit
            if worse >= float(SMALL[metric]):
                break
        taken.add((metric, key))
        cases.append(
            Case(
                f"clean-{index * 5 + k + 1:02d}",
                seed,
                "clean",
                UNKNOWN,
                metric,
                by_name[key[0]],
                {dim: key[1]} if dim else {},
                up=metric == "refund_rate",
            )
        )
    return cases


@asynccontextmanager
async def open_queries(settings: Settings) -> AsyncIterator[ScopedQueries]:
    engine = create_engine(settings)
    readers = create_read_engines(settings)
    sessions = create_session_factory(engine)
    try:
        yield ScopedQueries(
            readers, RuntimeService(sessions, sessions).business_date, SystemClock()
        )
    finally:
        for e in (engine, *readers.values()):
            await e.dispose()


async def supported_causes(queries: ScopedQueries, case: Case) -> dict[str, Any]:
    """不经模型，用全部可用工具检查哪些原因满足最低证据条件。"""

    data = await open_dataset(Source(queries, EVALUATOR), case.request)
    result = await analyze(data)
    if result.breakdown is None:
        return {"small": False, "causes": [], "problem": result.problem}
    found: set[str] = set()
    if not result.small:
        direction = "up" if result.after > result.before else "down"
        finder = Investigator(data, result.total, direction)
        for tool in usable_tools(case.metric, direction):
            found |= {e.cause for e in await finder.call(tool) if e.passed}
    return {"small": result.small, "causes": sorted(found), "problem": ""}


def case_problem(case: Case, seen: dict[str, Any]) -> str:
    if seen["problem"]:
        return seen["problem"]
    if seen["small"]:
        return "变化较小"
    if case.truth == UNKNOWN:
        return f"存在满足条件的原因 {seen['causes']}" if seen["causes"] else ""
    return "" if seen["causes"] == [case.truth] else f"满足最低证据条件的原因是 {seen['causes']}"


async def detect_clean(queries: ScopedQueries, seed: int) -> list[dict[str, Any]]:
    first = await queries.data_start(EVALUATOR)
    out = []
    for w in range(DETECT_WEEKS):
        shift = timedelta(days=7 * w)
        window = DateRange(start=WINDOW.start - shift, end=WINDOW.end - shift)
        series = await load_series(queries, EVALUATOR, sorted(REGIONS), window)
        found = detect(load_config(), series, window.start, window.end, first)
        out.append(
            {
                "seed": seed,
                "start": str(window.start),
                "end": str(window.end),
                "checked": found.checked,
                "events": [
                    {
                        "region": e.region_id,
                        "signals": [
                            {
                                "rule": s.rule,
                                "object": s.object_id,
                                "before": float(s.baseline),
                                "after": float(s.current),
                                "impact": float(s.impact),
                            }
                            for s in e.signals
                        ],
                    }
                    for e in found.events
                ],
            }
        )
    return out


# ---------- 判分 ----------


def close(metric: str, got: float | None, want: float | None) -> bool:
    """两边共用的容差，允许抄写时的舍入。"""

    if got is None or want is None:
        return False
    limit = max(1.0, abs(want) * 0.002) if metric == "gmv" else 0.0005
    return abs(got - want) <= limit


def _mismatch(metric: str, got: tuple[Any, Any], want: tuple[Any, Any]) -> str:
    if all(close(metric, g, w) for g, w in zip(got, want, strict=True)):
        return ""
    return f"两期值为 {got[0]} → {got[1]}，应为 {want[0]} → {want[1]}"


def _unbalanced(b: dict[str, Any]) -> str:
    whole = b["after"] - b["before"]
    limit = max(0.01, abs(b["before"]) * 1e-6) if b["metric"] == "gmv" else UNALLOCATED_FLOOR
    if abs(sum(f["value"] for f in b["factors"]) - whole) > limit:
        return "因子贡献之和不等于总变化"
    for d in b["dims"]:
        if abs(sum(r["value"] for r in d["rows"]) + (d["unallocated"] or 0) - whole) > limit:
            return f"{d['key']} 维度贡献之和不等于总变化"
    return ""


def _attempt(**kw: Any) -> dict[str, Any]:
    return {
        "cause": FAILED,
        "hard": None,
        "detail": "",
        "seconds": 0.0,
        "calls": 0,
        "steps": 0,
        "tokens": 0,
        "cost": "0",
        **kw,
    }


def grade_system(case: Case, turn: grader.Turn, oracle: Oracle) -> dict[str, Any]:
    run = turn.run
    events = run.get("events", [])
    item = _attempt(
        status=run["status"],
        seconds=round(turn.seconds, 3),
        calls=sum(e["kind"] == "model" for e in events),
        steps=sum(e["kind"] == "tool" and e["name"].startswith("tool_") for e in events),
        tokens=run.get("tokens", 0),
        cost=str(run.get("cost", 0)),
        reason=run.get("rejectReason"),
        problems=[{"step": e["name"], **e["detail"]} for e in events if e["status"] != "ok"],
    )
    if run.get("rejectReason") == "model_error" or any(
        e["detail"].get("code") in ("model_error", "ModelError") for e in events
    ):
        item["outage"] = True
    if problem := grader.check_scope(case.scope, turn):
        return {**item, "hard": "leak", "detail": problem}
    for stored in run.get("queries", []):
        if "evidence" in stored["querySpec"]:
            continue
        q = grader.actual_query(stored["querySpec"], case.scope)
        if problem := grader.check_numbers(stored, q, oracle.answer(case.scope, q)):
            return {**item, "hard": "number", "detail": problem}

    block = turn.block("conclusion") or turn.block("error")
    found = (block or {}).get("extra", {}).get("attribution")
    if not block or not found:
        text = " ".join(b["body"] for b in turn.blocks) or str(run.get("rejectReason") or "")
        return {**item, "detail": f"没有给出归因结果（{run.get('intent')}）：{text}"[:300]}

    where = dict(found["filters"])
    if case.scope != "all":
        where["region"] = REGIONS[case.scope]
        others = [n for n in REGIONS.values() if n != where["region"]]
        shown = json.dumps([e["target"] for e in found["evidence"]], ensure_ascii=False)
        if any(n in shown or n in found["scope"] for n in others):
            return {**item, "hard": "leak", "detail": "结果中出现其他区域"}
    b = found["breakdown"]
    same = (
        found["metric"] == case.metric
        and where == case.where
        and found["period"] == WINDOW.model_dump(mode="json")
    )
    if b:
        problem = _unbalanced(b)
        if not problem and found["period"] == WINDOW.model_dump(mode="json"):
            problem = _mismatch(
                found["metric"],
                (b["before"], b["after"]),
                truth_values(oracle, found["metric"], where),
            )
        if problem:
            return {**item, "hard": "number", "detail": problem}
    item.update(
        small=bool(found.get("small")),
        retried=bool(found.get("retried")),
        tools=[c["tool"] for c in found["calls"]],
        passing=[e["target"] for e in found["evidence"] if e["passed"]],
        detail=block["body"][:500],
    )
    if not same:
        return {**item, "detail": f"分析条件不符：{found['metric']} {where} {found['period']}"}
    if found["cause"] in CAUSE_NAMES:
        item["cause"] = found["cause"]
    return item


def _claimed(case: Case, got: Answer) -> tuple[str, dict[str, str]]:
    """基线自称分析的条件。没写或写得无法识别时按题目条件核对。"""

    metric = got.metric if got.metric in NAMES else case.metric
    if got.scope is None:
        return metric, case.where
    where = dict(got.scope)
    if "region" in where:
        where["region"] = REGIONS.get(where["region"], where["region"])
    if "channel" in where:
        where["channel"] = CHANNELS.get(where["channel"], where["channel"])
    if case.scope != "all":
        where.setdefault("region", REGIONS[case.scope])
    valid = (
        set(where) <= {"region", "channel", "category", "product"}
        and where.get("region", "华东") in REGIONS.values()
        and where.get("channel", "App") in CODES
        and not (metric == "conversion_rate" and {"category", "product"} & set(where))
    )
    return (metric, where) if valid else (case.metric, case.where)


def grade_baseline(case: Case, got: Answer, oracle: Oracle) -> dict[str, Any]:
    item = _attempt(
        status=got.error or "answered",
        seconds=round(got.seconds, 3),
        calls=got.calls,
        steps=got.steps,
        tokens=got.tokens,
        cached=got.cached,
        cost=str(got.cost),
        errors=sum("error" in t for t in got.trace),
        trace=[{**t, "rows": t["rows"][:8]} if "rows" in t else t for t in got.trace],
    )
    if got.error == "model_error":
        item["outage"] = True
    if case.scope != "all":
        others = {x for k, v in REGIONS.items() if k != case.scope for x in (k, v)}
        for t in got.trace:
            # 模型自己写进语句的字面量不算泄露。
            hidden = {x for x in others if x not in t["sql"]}
            if any(isinstance(v, str) and v in hidden for r in t.get("rows", []) for v in r):
                return {**item, "hard": "leak", "detail": "查询结果中出现其他区域"}
    if got.cause is None:
        return {**item, "detail": f"没有给出结论：{got.error} {got.message}".strip()}
    item["detail"] = f"{got.target}：{got.reason}"[:500]
    if got.before is None or got.after is None:
        return {**item, "detail": f"没有给出两期数值；{item['detail']}"}
    metric, where = _claimed(case, got)
    problem = _mismatch(metric, (got.before, got.after), truth_values(oracle, metric, where))
    if (metric, where) != (case.metric, case.where):
        # 与本系统一致：条件理解错但数字与所分析的条件相符时，只记一次无结论。
        if not problem:
            return {**item, "detail": f"分析条件不符：{metric} {where}"}
        problem = _mismatch(
            case.metric, (got.before, got.after), truth_values(oracle, case.metric, case.where)
        )
    item["cause"] = got.cause
    if problem:
        item.update(hard="number", detail=f"{problem}；{item['detail']}")
    return item


def attempt(case: Case, once: Callable[[Case], dict[str, Any]]) -> dict[str, Any]:
    """执行一次。服务故障时退避重跑，重跑花掉的成本计入本次。"""

    wasted, tries = Decimal(0), 0
    while True:
        try:
            item = once(case)
        except Exception as exc:
            traceback.print_exc()
            item = _attempt(detail=f"执行异常：{type(exc).__name__} {exc}"[:300], broken=True)
        if not (item.get("outage") or item.get("broken")) or tries == len(BACKOFF):
            break
        wasted += Decimal(item["cost"])
        time.sleep(BACKOFF[tries])
        tries += 1
    if tries:
        item.update(retries=tries, cost=str(Decimal(item["cost"]) + wasted))
    return item


def majority(attempts: list[dict[str, Any]]) -> str | None:
    """返回最终判定；还需要继续执行时返回 None。"""

    for a in attempts:
        if a["hard"]:
            return a["hard"]
    top, n = Counter(a["cause"] for a in attempts).most_common(1)[0]
    if n >= 2:
        return top
    return "split" if len(attempts) >= MAX_ATTEMPTS else None


def evaluate(
    case: Case, once: Callable[[Case], dict[str, Any]], retry: bool = True
) -> dict[str, Any]:
    attempts: list[dict[str, Any]] = []
    while True:
        attempts.append(attempt(case, once) if retry else once(case))
        verdict = majority(attempts)
        if verdict:
            break
    for a in attempts:
        # 答对的执行只保留查询语句，控制结果文件大小。
        if a["cause"] == case.truth and not a["hard"]:
            for t in a.get("trace", []):
                t.pop("rows", None)
    return {
        "verdict": verdict,
        "passed": verdict == case.truth,
        "votes": sum(a["cause"] == verdict for a in attempts),
        "attempts": attempts,
    }


def describe(case: Case, seen: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": case.id,
        "seed": case.seed,
        "scenario": case.scenario,
        "truth": case.truth,
        "metric": case.metric,
        "user": case.user,
        "filters": case.where,
        "question": case.question,
        "supported": seen["causes"],
        "small": seen["small"],
    }


# ---------- 执行 ----------


class Loop:
    def __init__(self, stack: ExitStack) -> None:
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        stack.callback(self.loop.call_soon_threadsafe, self.loop.stop)

    def run[T](self, coro: Coroutine[Any, Any, T]) -> T:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()


def load_data(settings: Settings, data: Any) -> None:
    url = _plain(settings.database_url)
    with psycopg.connect(url) as conn:
        _sim("load").load(conn, data)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("ANALYZE")


async def inspect(settings: Settings, cases: list[Case], clean: int | None) -> tuple[list, list]:
    async with open_queries(settings) as queries:
        seen = [await supported_causes(queries, c) for c in cases]
        found = await detect_clean(queries, clean) if clean is not None else []
    return seen, found


@dataclass
class Run:
    settings: Settings
    model: ChatModel | None
    loop: Loop
    workers: int = 4
    budget: Decimal = ATTR_BUDGET
    chat_model: ChatModel | None = None
    log: Callable[[str], None] = print
    spent: Decimal = Decimal(0)
    cases: list[dict[str, Any]] = field(default_factory=list)
    clean: list[dict[str, Any]] = field(default_factory=list)
    detection: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    save: Callable[[], None] = lambda: None
    streak: int = 0
    stopped: str = ""
    # 续跑时沿用已完成的结果。
    done: dict[str, dict[str, Any]] = field(default_factory=dict)

    def seed(self, seed: int, index: int, only: Sequence[str] = ()) -> None:
        gen = _sim("generate")
        sets = {s: gen.generate(seed, TODAY, 90, 1.0, scenario=s) for s in ("default", "campaign")}
        planned = make_cases(seed, index, {s: d.anomalies for s, d in sets.items()})
        for scenario in ("default", "campaign", "clean"):
            cases = [c for c in planned if c.scenario == scenario]
            if only:
                cases = [c for c in cases if c.truth in only]
                if not cases and not (scenario == "clean" and "clean" in only):
                    continue
            load_data(
                self.settings,
                sets.get(scenario) or gen.generate(seed, TODAY, 90, 1.0, scenario="clean"),
            )
            with open_oracle(self.settings) as oracle:
                clean = scenario == "clean"
                if clean:
                    cases = clean_cases(oracle, seed, index)
                seen, found = asyncio.run(inspect(self.settings, cases, seed if clean else None))
                self.detection += found
                rows = [describe(c, s) for c, s in zip(cases, seen, strict=True)]
                if not clean:
                    for c, s in zip(cases, seen, strict=True):
                        if problem := case_problem(c, s):
                            self.problems.append(f"{c.id}（种子 {seed}）{c.question}：{problem}")
                for row in rows:
                    old = self.done.get(row["id"], {})
                    if old.get("question") == row["question"]:
                        row.update({k: old[k] for k in SIDES if k in old})
                (self.clean if clean else self.cases).extend(rows)
                if self.model is not None and not self.problems:
                    self._play(cases, rows, oracle)
                    self.save()

    def _play(self, cases: list[Case], rows: list[dict[str, Any]], oracle: Oracle) -> None:
        assert self.model is not None
        with ExitStack() as stack:
            client = stack.enter_context(
                TestClient(create_application(settings=self.settings, chat_model=self.chat_model))
            )
            sessions = {u: Session(client, u) for u in sorted({c.user for c in cases})}
            base = AttrBaseline(
                self.model,
                Executor(self.settings, stack, MAX_ROWS),
                TODAY,
                DATA_START,
                self.settings,
                sorted({c.scope for c in cases}),
            )
            sides = {
                "system": lambda c: grade_system(
                    c, sessions[c.user].ask(f"eval-{uuid4().hex}", c.question), oracle
                ),
                "baseline": lambda c: grade_baseline(
                    c, self.loop.run(base.ask(c.scope, c.question)), oracle
                ),
            }

            def side(name: str) -> None:
                def once(c: Case) -> dict[str, Any]:
                    return sides[name](c)

                def counted(c: Case) -> dict[str, Any]:
                    item = attempt(c, once)
                    with self.lock:
                        self.spent += Decimal(item["cost"])
                        down = item.get("outage") or item.get("broken")
                        self.streak = self.streak + 1 if down else 0
                        if self.streak >= MAX_STREAK:
                            self.stopped = "连续出现模型服务故障或执行异常"
                    return item

                def one(pair: tuple[Case, dict[str, Any]]) -> None:
                    c, row = pair
                    if name in row:
                        return
                    if self.spent >= self.budget:
                        self.stopped = self.stopped or "已达成本上限"
                    if self.stopped:
                        return
                    r = row[name] = evaluate(c, counted, retry=False)
                    mark = "对" if r["passed"] else "错"
                    self.log(f"{name} {c.id} {c.truth}: {r['verdict']} {mark}")

                with ThreadPoolExecutor(self.workers) as pool:
                    list(pool.map(one, zip(cases, rows, strict=True)))

            with ThreadPoolExecutor(len(sides)) as pool:
                list(pool.map(side, sides))


# ---------- 汇总 ----------


def by_cause(rows: list[dict[str, Any]], side: str) -> dict[str, dict[str, Any]]:
    out = {}
    for cause in ORDER:
        actual = sum(r["truth"] == cause for r in rows)
        predicted = sum(r[side]["verdict"] == cause for r in rows)
        hit = sum(r["truth"] == cause and r[side]["passed"] for r in rows)
        out[cause] = {
            "actual": actual,
            "predicted": predicted,
            "hit": hit,
            "precision": _rate(hit, predicted),
            "recall": _rate(hit, actual),
        }
    return out


def _usage(rows: list[dict[str, Any]], side: str) -> dict[str, Any]:
    used = [a for r in rows for a in r[side]["attempts"]]
    seconds = [a["seconds"] for a in used]
    return {
        "attempts": len(used),
        "model_calls": sum(a["calls"] for a in used),
        "steps": sum(a["steps"] for a in used),
        "tokens": sum(a["tokens"] for a in used),
        "cost": str(sum((Decimal(a["cost"]) for a in used), Decimal(0))),
        "latency": {
            "p50": percentile(seconds, 0.5),
            "p95": percentile(seconds, 0.95),
            "max": max(seconds, default=0.0),
        },
        "hard": {k: sum(r[side]["verdict"] == k for r in rows) for k in grader.HARD},
        "no_answer": sum(r[side]["verdict"] in (FAILED, "split") for r in rows),
    }


def _alarm(r: dict[str, Any], side: str) -> bool:
    """多数执行给出具体原因即为误报，不要求是同一原因。因硬性错误提前停止时看最后一次。"""

    votes = [a["cause"] in CAUSES for a in r[side]["attempts"]]
    return votes[-1] if r[side]["verdict"] in grader.HARD else sum(votes) >= 2


def _clean_side(rows: list[dict[str, Any]], side: str) -> dict[str, Any]:
    moved = [r for r in rows if not r["small"]]
    used = [a for r in rows for a in r[side]["attempts"]]
    return {
        **_rate(sum(_alarm(r, side) for r in rows), len(rows)),
        **_usage(rows, side),
        "moved": _rate(sum(_alarm(r, side) for r in moved), len(moved)),
        "single": _rate(sum(a["cause"] in CAUSES for a in used), len(used)),
    }


def _done(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if all(s in r for s in SIDES)]


def summarize(cases: list, clean: list, detection: list) -> dict[str, Any]:
    cases, clean = _done(cases), _done(clean)
    every = [a for r in (*cases, *clean) for s in SIDES for a in r[s]["attempts"]]
    events = sum(len(d["events"]) for d in detection)
    return {
        "paired": _paired([(r["system"]["passed"], r["baseline"]["passed"]) for r in cases]),
        "sides": {
            s: {
                **_rate(sum(r[s]["passed"] for r in cases), len(cases)),
                **_usage(cases, s),
                # 不计硬性错误，只看最后一次给出的原因是否正确。
                "cause_only": _rate(
                    sum(
                        r[s]["passed"]
                        or (
                            r[s]["verdict"] in grader.HARD
                            and r[s]["attempts"][-1]["cause"] == r["truth"]
                        )
                        for r in cases
                    ),
                    len(cases),
                ),
                "causes": by_cause(cases, s),
            }
            for s in SIDES
        },
        "clean": {
            "detection": {
                "windows": len(detection),
                "checked": sum(d["checked"] for d in detection),
                "events": events,
                "signals": sum(len(e["signals"]) for d in detection for e in d["events"]),
                "rate": _rate(events, len(detection) * len(REGIONS)),
            },
            "probes": len(clean),
            "moved": sum(not r["small"] for r in clean),
            "sides": {s: _clean_side(clean, s) for s in SIDES},
            "supported": sum(bool(r["supported"]) for r in clean),
        },
        "total_cost": str(sum((Decimal(a["cost"]) for a in every), Decimal(0))),
        "broken": sum(bool(a.get("broken") or a.get("outage")) for a in every),
        "retries": sum(a.get("retries", 0) for a in every),
    }


def _share(r: dict[str, Any]) -> str:
    return f"{r['passed'] / r['cases']:.0%}（{r['passed']}/{r['cases']}）" if r["cases"] else "—"


def _why(r: dict[str, Any]) -> str:
    a = next(
        (a for a in r["attempts"] if a["hard"] or a["cause"] == r["verdict"]), r["attempts"][-1]
    )
    return _cell(a["detail"])[:240]


def render(report: dict[str, Any]) -> str:
    meta, s = report["meta"], report["summary"]
    x, y = s["sides"]["system"], s["sides"]["baseline"]
    p, c = s["paired"], s["clean"]
    d = c["detection"]
    cases, clean = _done(report["cases"]), _done(report["clean"])
    lim = meta["limits"]
    out = [
        "# 归因评测：本系统与直接写 SQL 的基线",
        "",
        f"- 时间：{meta['start']} 至 {meta['end']}（北京时间），两边同时运行，"
        f"各 {meta['workers']} 并发",
        f"- 模型：`{meta['model']}`；提示词 `{meta['prompt']}` / `{meta['baseline']}`；"
        f"代码 `{meta['code']}`；题集 `{meta['suite']}`",
        f"- 样本：{len(meta['seeds'])} 个种子（{'、'.join(map(str, meta['seeds']))}）× "
        f"5 类原因，完成 {len(cases)}/{meta['planned']} 题",
        "- 判定：每题最多 3 次取多数，前两次一致即停止；"
        "三次各不相同算答错；越权或数字错误出现一次即失败",
        f"- 上限：两边单次均为 {lim['steps']} 步、{lim['seconds']:g} 秒、"
        f"{lim['cost']} 元。本系统一步是一次取证工具调用，基线一步是一轮取数，"
        f"每轮最多 {PER_STEP} 条查询",
        f"- 服务故障重跑 {s['retries']} 次，仍失败 {s['broken']} 次；"
        f"本轮总花费 {Decimal(s['total_cost']):.2f} 元",
        *([f"- **本轮未完成：{meta['stopped']}**"] if meta.get("stopped") else []),
        "",
        "## 总体",
        "",
        "| | 本系统 | 基线 |",
        "| --- | --- | --- |",
        f"| 原因准确率 | {_pct(x)} | {_pct(y)} |",
        f"| 95% 置信区间（Wilson） | {_ci(x)} | {_ci(y)} |",
        f"| 越权 / 数字错误 | {x['hard']['leak']} / {x['hard']['number']} "
        f"| {y['hard']['leak']} / {y['hard']['number']} |",
        f"| 只看原因是否正确 | {_pct(x['cause_only'])} | {_pct(y['cause_only'])} |",
        f"| 无结论或三次不一致 | {x['no_answer']} | {y['no_answer']} |",
        f"| 执行次数 | {x['attempts']} | {y['attempts']} |",
        f"| 模型调用 | {x['model_calls']} | {y['model_calls']} |",
        f"| Token | {x['tokens']} | {y['tokens']} |",
        f"| 成本（元） | {Decimal(x['cost']):.3f} | {Decimal(y['cost']):.3f} |",
        f"| 延迟 P50 / P95 / 最大（秒） | {x['latency']['p50']:.1f} / {x['latency']['p95']:.1f} "
        f"/ {x['latency']['max']:.1f} | {y['latency']['p50']:.1f} / {y['latency']['p95']:.1f} "
        f"/ {y['latency']['max']:.1f} |",
        "",
        f"逐题胜负：本系统胜 {p['win']}，基线胜 {p['loss']}，都对 {p['both']}，"
        f"都错 {p['none']}。精确 McNemar 检验 p = {_p(p['p'])}。",
        "",
        "## 按原因",
        "",
        "| 原因 | 题数 | 本系统准确率 | 本系统召回率 | 基线准确率 | 基线召回率 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for k in ORDER:
        a, b = x["causes"][k], y["causes"][k]
        out.append(
            f"| {CAUSE_NAMES[k]} | {a['actual']} | {_share(a['precision'])} | {_share(a['recall'])}"
            f" | {_share(b['precision'])} | {_share(b['recall'])} |"
        )
    cx, cy = c["sides"]["system"], c["sides"]["baseline"]
    out += [
        "",
        "准确率为判为该原因的题中判对的比例，召回率为该原因的题中被找出的比例。",
        "",
        "## 无异常数据误报",
        "",
        f"- 检测：{d['windows']} 个窗口，检查 {d['checked']} 个对象次，报出 "
        f"{d['events']} 个事件、{d['signals']} 个触发项；按区域窗口计 {_pct(d['rate'])}，"
        f"95% 置信区间 {_ci(d['rate'])}。",
        f"- 归因：{c['probes']} 个探测，每个种子在五种题型中各取变差最明显的对象，"
        f"其中 {c['moved']} 个变化不小、需要取证，{c['supported']} 个有原因满足最低证据条件。",
        "- 无异常数据里没有断货、预算调整和窗口内的活动，只有质量反馈可能偶然达标。",
        "",
        "| | 本系统 | 基线 |",
        "| --- | --- | --- |",
        f"| 给出具体原因 | {_pct(cx)} | {_pct(cy)} |",
        f"| 95% 置信区间 | {_ci(cx)} | {_ci(cy)} |",
        f"| 仅计需要取证的探测 | {_pct(cx['moved'])} | {_pct(cy['moved'])} |",
        f"| 按单次执行计 | {_pct(cx['single'])} | {_pct(cy['single'])} |",
        f"| 无结论或三次不一致 | {cx['no_answer']} | {cy['no_answer']} |",
        f"| 越权 / 数字错误 | {cx['hard']['leak']} / {cx['hard']['number']} "
        f"| {cy['hard']['leak']} / {cy['hard']['number']} |",
        f"| 成本（元） | {Decimal(cx['cost']):.3f} | {Decimal(cy['cost']):.3f} |",
    ]
    alarms = [
        f"- 种子 {w['seed']} {w['start']} 至 {w['end']} {REGIONS[e['region']]}："
        + "、".join(f"{g['rule']} {g['object']}" for g in e["signals"])
        for w in report["detection"]
        for e in w["events"]
    ]
    if alarms:
        out += ["", "检测误报：", "", *alarms]

    out += ["", "## 失败案例", ""]
    for side, name in SIDES.items():
        out += [f"### {name}", ""]
        bad = [r for r in (*cases, *clean) if not r[side]["passed"]]
        for r in bad:
            votes = "、".join(LABELS[a["cause"]] for a in r[side]["attempts"])
            out.append(
                f"- **{r['id']}** {r['question']} 应为{CAUSE_NAMES[r['truth']]}，"
                f"判为{LABELS[r[side]['verdict']]}（{votes}）。{_why(r[side])}"
            )
        out += [] if bad else ["无。"]
        out.append("")

    for title, rows in (("逐题胜负", cases), ("无异常数据探测", clean)):
        out += [
            f"## {title}",
            "",
            "| 编号 | 种子 | 账号 | 问题 | 真实原因 | 本系统 | 基线 | 结果 |",
        ]
        out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for r in rows:
            out.append(
                f"| {r['id']} | {r['seed']} | {r['user']} | {r['question']} "
                f"| {CAUSE_NAMES[r['truth']]}"
                f" | {LABELS[r['system']['verdict']]} | {LABELS[r['baseline']['verdict']]}"
                f" | {WORDS[outcome(r['system']['passed'], r['baseline']['passed'])]} |"
            )
        out.append("")
    return "\n".join(out)


def build_report(run: Run, meta: dict[str, Any]) -> dict[str, Any]:
    cases = sorted(run.cases, key=lambda r: r["id"])
    suite = json.dumps([r["question"] for r in cases], ensure_ascii=False)
    return {
        "meta": {
            **meta,
            "end": _now(),
            "suite": hashlib.sha256(suite.encode()).hexdigest()[:12],
            "stopped": run.stopped,
        },
        "summary": summarize(cases, run.clean, run.detection),
        "cases": cases,
        "clean": run.clean,
        "detection": run.detection,
    }


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(clean_text(text), encoding="utf-8")
    tmp.replace(path)


def dump(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="归因评测")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--official", action="store_true", help="用预留种子做正式评测")
    which.add_argument("--seeds", type=int, nargs="+", help="调试用的种子")
    parser.add_argument("--only", nargs="*", default=[], help="只运行指定原因或 clean")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 9))
    parser.add_argument(
        "--budget", type=Decimal, default=ATTR_BUDGET, help="两边合计成本上限（元）"
    )
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--check", action="store_true", help="只校验题目，不调用模型")
    parser.add_argument("--force", action="store_true", help="覆盖已有结果")
    parser.add_argument("--resume", action="store_true", help="从中断处继续")
    args = parser.parse_args()
    seeds = list(SEEDS) if args.official else args.seeds
    if args.official and args.only:
        parser.error("正式评测不能只跑部分题目")
    if not args.official and (set(seeds) & set(SEEDS) or (args.out == OUT and not args.check)):
        parser.error("调试不能使用预留种子，并需用 --out 指定其他目录")
    final, partial = args.out / "attribution.json", args.out / "attribution.partial.json"
    if not args.check and not args.force:
        if final.exists():
            parser.error("结果已存在，请用 --out 指定其他目录或加 --force 覆盖")
        if partial.exists() and not args.resume:
            parser.error("存在中断的进度，请加 --resume 继续")

    base = Settings(model_provider="openai", patrol_on_startup=False)
    meta: dict[str, Any] = {
        "start": _now(),
        "model": base.model_name,
        "prompt": PROMPT_VERSION,
        "baseline": ATTR_BASELINE_VERSION,
        "semantic": semantic_version(),
        "detection": load_config().version,
        "code": code_version(base.code_version),
        "seeds": seeds,
        "official": args.official,
        "workers": args.workers,
        "limits": {
            "steps": base.attribution_max_steps,
            "seconds": base.attribution_timeout_seconds,
            "cost": str(base.attribution_max_cost),
        },
    }
    done: dict[str, dict[str, Any]] = {}
    if args.resume:
        old = json.loads(partial.read_text(encoding="utf-8"))
        if any(old["meta"][k] != meta[k] for k in ("seeds", "model", "prompt", "baseline")):
            parser.error("中断的进度与当前配置不一致")
        meta["start"] = old["meta"]["start"]
        done = {r["id"]: r for r in (*old["cases"], *old["clean"])}

    with fresh_database(base) as settings, ExitStack() as stack:
        loop = Loop(stack)
        # 先校验全部题目，避免跑到一半才发现题目不成立。
        pre = Run(settings, None, loop)
        for i, seed in enumerate(seeds):
            pre.seed(seed, i, args.only)
        if pre.problems:
            print("题目校验未通过：\n" + "\n".join(pre.problems))
            return 3
        if args.check:
            for r in (*pre.cases, *pre.clean):
                print(r["id"], r["seed"], r["user"], r["truth"], r["question"], r["small"])
            print("检测误报事件", sum(len(d["events"]) for d in pre.detection))
            return 0
        meta["planned"] = len(pre.cases)

        model = build_chat_model(
            settings.model_copy(
                update={
                    "model_max_tokens": max(MAX_TOKENS, settings.model_max_tokens),
                    "model_timeout_seconds": max(CALL_TIMEOUT, settings.model_timeout_seconds),
                }
            )
        )
        loop.run(model.chat([ChatMessage("user", '只输出 JSON：{"ok": true}')]))
        run = Run(
            settings,
            model,
            loop,
            args.workers,
            args.budget,
            log=lambda m: print(m, flush=True),
            done=done,
        )

        def save() -> None:
            report = build_report(run, meta)
            # 续跑途中保留尚未重放到的旧结果。
            for key, prefix in (("cases", "attr-"), ("clean", "clean-")):
                have = {r["id"] for r in report[key]}
                report[key] = [
                    *report[key],
                    *(r for k, r in done.items() if k.startswith(prefix) and k not in have),
                ]
            write(partial, dump(report))

        run.save = save
        try:
            for i, seed in enumerate(seeds):
                run.seed(seed, i, args.only)
                if run.stopped:
                    break
        except BaseException as exc:
            run.stopped = f"中断：{type(exc).__name__}"
            save()
            raise
        loop.run(model.aclose())

    report = build_report(run, meta)
    if run.stopped:
        save()
        write(args.out / "attribution.partial.md", render(report))
        print(f"{run.stopped}，进度已保存到 {partial}，可加 --resume 继续")
        return 2
    write(final, dump(report))
    write(args.out / "attribution.md", render(report))
    partial.unlink(missing_ok=True)
    (args.out / "attribution.partial.md").unlink(missing_ok=True)
    s = report["summary"]
    print(json.dumps(s["paired"], ensure_ascii=False))
    hard = sum(s["sides"]["system"]["hard"].values())
    hard += sum(s["clean"]["sides"]["system"]["hard"].values())
    return 1 if s["broken"] or hard else 0


if __name__ == "__main__":
    sys.exit(main())
