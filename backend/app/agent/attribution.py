"""归因流程：拆解 → 假设 → 取证 → 推断 → 校验 → 复核。问答入口和巡检共用。"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal
from uuid import uuid4

from app.agent import attr_prompts as prompts
from app.agent.limits import LimitError, Limits, recorded_chat
from app.agent.recorded_query import recorded_evidence, recorded_query
from app.core.clock import Clock
from app.core.model import ChatMessage, ChatModel, ModelError
from app.modules.analysis.anomaly_store import recorded_anomalies
from app.modules.analysis.attribution import (
    CODES,
    Analysis,
    AttrRequest,
    Dataset,
    Source,
    analyze,
    open_dataset,
)
from app.modules.analysis.evidence import (
    CAUSE_NAMES,
    TOOL_NAMES,
    TOOL_OF,
    TOOLS,
    UNKNOWN,
    Direction,
    Tool,
    judge,
    supported,
    usable_tools,
)
from app.modules.analysis.gather import Evidence, Investigator
from app.modules.analysis.intent import load_json
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.report.answer import CheckError
from app.modules.report.attribution import (
    attr_basis,
    breakdown_text,
    breakdown_view,
    evidence_text,
    evidence_view,
    fill_reason,
    headline,
    label_reason,
    plain_note,
    reason_slots,
    scope_of,
    slot_labels,
)
from app.modules.runtime.jobs import JobQueue
from app.modules.runtime.runlog import RunLog, RunRecorder, clean_text
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import load_catalog

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 6
# 巡检自动归因的提示词版本，不用 ask- 前缀，避免混入用户的会话列表。
PATROL_PROMPTS = "patrol-"
Status = Literal["ok", "unknown", "insufficient", "invalid"]
HYPOTHESIS = {"supported": "成立", "excluded": "排除", "untested": "未取证"}
# 展示给用户的失败说明。复核意见由模型生成，只进日志。
FAILURES = {
    "check_numbers": "推理说明没有通过数字校验",
    "check_evidence": "推断出的原因不满足最低证据条件",
    "review": "推断出的原因缺少足够的证据支撑",
    "review_error": "复核未能完成",
}
# 重试提前结束，留出交付拆解结果的时间。
RETRY_MARGIN = 2.0
DEFAULT_LIMITS = Limits(MAX_TOOL_CALLS, 60.0, Decimal("0.1"))


@dataclass
class Budget:
    limits: Limits = DEFAULT_LIMITS
    steps: int = 0
    cost: Decimal = Decimal(0)
    deadline: float | None = None

    @property
    def left(self) -> int:
        return max(0, min(self.limits.max_steps, MAX_TOOL_CALLS) - self.steps)


@dataclass
class Hypothesis:
    cause: str
    note: str
    status: str = "untested"


@dataclass
class Finding:
    status: Status
    cause: str | None
    text: str
    analysis: Analysis
    detail: dict[str, Any]


@dataclass
class Verdict:
    cause: str
    cited: list[Evidence]
    reason: str
    # 推理中引用的数值及其所属指标。
    used: dict[str, str] = field(default_factory=dict)


class Rejected(Exception):
    """推断没有通过校验。"""

    def __init__(self, stage: str, message: str, note: str = "") -> None:
        super().__init__(message)
        self.stage = stage
        self.message = message
        # 交给重试时参考的具体问题。
        self.note = note or message


TRACE_NAMES = {
    "parse_intent": "理解问题",
    "repair_query": "修正条件",
    "decompose": "计算基期并拆解",
    "hypothesize": "列出假设",
    "next_tool": "选择下一步取证",
    "infer_cause": "推断原因",
    "check_numbers": "数字校验",
    "check_evidence": "证据条件检查",
    "review": "复核推理",
    "retry_infer": "重试推断",
}


def trace_of(recorder: RunRecorder, hidden: bool) -> list[dict[str, Any]]:
    """整理给用户看的分析过程。hidden 时不透露查过哪些原因。"""

    out: list[dict[str, Any]] = []
    spent = 0
    for _, name, status, ms, info in recorder.trail:
        note = ""
        if name == "review_cause":
            spent += ms
            continue
        if name.startswith("tool_"):
            label = "取证" if hidden else f"取证：{TOOL_NAMES.get(name[5:], '')}"
            if not hidden:
                note = str(info.get("message", "")).partition("：")[2]
        elif name in TRACE_NAMES:
            label = TRACE_NAMES[name]
            if name == "review":
                ms, spent = spent, 0
            if name == "retry_infer":
                note = str(info.get("message") or "未能完成")
            elif status != "ok":
                note = FAILURES.get(name, "")
            elif info.get("cause") == UNKNOWN:
                note = "没有满足条件的证据"
        else:
            continue
        out.append({"name": label, "note": note, "ms": ms, "ok": status == "ok"})
    return out


def _obj(text: str) -> dict[str, Any]:
    try:
        value = load_json(text)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


@dataclass
class Investigation:
    """一次归因的取证过程。"""

    model: ChatModel
    recorder: RunRecorder
    budget: Budget
    finder: Investigator
    brief: str
    # 只含拆解结果，供复核使用。
    facts: str = ""
    definition: str = ""
    hypotheses: dict[str, Hypothesis] = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    # 重新分析时不再考虑的原因。
    exclude: str | None = None

    def __post_init__(self) -> None:
        self.tools: list[Tool] = [
            t
            for t in usable_tools(self.finder.metric, self.finder.direction)
            if TOOLS[t] != self.exclude
        ]
        self.causes: list[str] = [TOOLS[t] for t in self.tools]
        self.days = len(self.finder.days)

    async def ask(self, name: str, system: str, body: str) -> dict[str, Any]:
        reply = await recorded_chat(
            self.model,
            self.recorder,
            name,
            [ChatMessage("system", system), ChatMessage("user", body)],
            self.budget.cost,
            self.budget.limits.max_cost,
        )
        self.budget.cost += reply.cost
        return _obj(reply.text)

    @property
    def passing(self) -> list[Evidence]:
        return sorted((e for e in self.evidence if e.passed), key=lambda e: -(e.share or 0))

    def _open_tools(self) -> list[Tool]:
        done = {c["tool"] for c in self.calls if not c["target"]}
        return [t for t in self.tools if t not in done]

    def _state(self, slots: bool = False) -> str:
        items = []
        for e in [*self.passing, *(e for e in self.evidence if not e.passed)]:
            item: dict[str, Any] = {
                "id": e.id,
                "cause": e.cause,
                "target": e.target,
                "passed": e.passed,
                "facts": evidence_text(e, self.finder.metric, self.days),
            }
            if not e.passed:
                item["failed"] = [c.label for c in e.checks if not c.passed]
            elif slots:
                item["slots"] = reason_slots(e, self.finder.metric, self.days)
            if e.samples:
                item["untrusted_feedback"] = e.samples
            items.append(item)
        parts = [
            self.brief,
            *([self.definition] if slots and self.definition else []),
            "假设：" + prompts.dump({c: h.status for c, h in self.hypotheses.items()}),
            "已调用："
            + prompts.dump(
                [
                    {"tool": c["tool"], "target": c["target"], "found": c["evidence"]}
                    for c in self.calls
                ]
            ),
            "证据：" + prompts.dump(items),
        ]
        if not slots:
            parts.append(
                f"可用工具：{prompts.dump(self._open_tools())}，剩余 {self.budget.left} 步"
            )
        return "\n".join(parts)

    def _choose(self, reply: dict[str, Any]) -> tuple[Tool, dict[str, str]] | None:
        """校验模型选的工具。选择无效时按假设顺序取下一个没查过的工具。"""

        name = reply.get("tool")
        # 还没有可用证据时不停下，继续查完其余工具。
        if name is None and "tool" in reply and self.passing:
            return None
        tool: Tool | None = next((t for t in self.tools if t == name), None)
        if tool is not None:
            raw = _dict(reply.get("target"))
            target = {str(k): v for k, v in raw.items() if isinstance(v, str)}
            target = {
                k: v for k, v in target.items() if self.finder.data.request.filters.get(k) != v
            }
            if self.finder.narrow(target) is None:
                target = {}
            if not any(
                c["tool"] == tool and (not c["target"] or c["target"] == target) for c in self.calls
            ):
                return tool, target
        if self.passing:
            return None
        left = self._open_tools()
        order: list[Tool] = [*(TOOL_OF[c] for c in self.hypotheses), *self.tools]
        for t in order:
            if t in left:
                return t, {}
        return None

    async def _call(self, tool: Tool, target: dict[str, str]) -> None:
        self.budget.steps += 1
        async with self.recorder.step(
            "tool", f"tool_{tool}", target=target, step=self.budget.steps
        ) as step:
            found = await self.finder.call(tool, target)
            known = {e.key: e for e in self.evidence}
            ids = []
            for e in found:
                if e.key in known:
                    ids.append(known[e.key].id)
                    continue
                e.id = f"e{len(self.evidence) + 1}"
                self.evidence.append(e)
                ids.append(e.id)
            cause = TOOLS[tool]
            h = self.hypotheses.setdefault(cause, Hypothesis(cause, f"排查{CAUSE_NAMES[cause]}"))
            # 状态以代码判定为准。只查了局部对象不能排除整类原因。
            self.calls.append({"tool": tool, "target": target, "evidence": ids})
            if any(e.cause == cause for e in self.passing):
                h.status = "supported"
            elif tool not in self._open_tools():
                h.status = "excluded"
            state = HYPOTHESIS[h.status] if h.status != "untested" else "局部核查未通过"
            step.detail |= {
                "evidence": ids,
                "passed": [i for i in ids if any(e.id == i for e in self.passing)],
                "message": f"{TOOL_NAMES[tool]}：{len(ids)} 条证据，{state}",
            }

    async def hypothesize(self) -> tuple[Tool, dict[str, str]] | None:
        reply = await self.ask(
            "hypothesize",
            prompts.HYPOTHESIZE,
            f"{self.brief}\n可用工具：{prompts.dump(self.tools)}",
        )
        for item in _list(reply.get("hypotheses")):
            cause = _dict(item).get("cause")
            if isinstance(cause, str) and cause in self.causes and cause not in self.hypotheses:
                note = item.get("note")
                fallback = f"排查{CAUSE_NAMES[cause]}"
                self.hypotheses[cause] = Hypothesis(
                    cause, plain_note(note, fallback) if isinstance(note, str) else fallback
                )
        source = "model" if self.hypotheses else "default"
        if not self.hypotheses:
            self.hypotheses = {c: Hypothesis(c, f"排查{CAUSE_NAMES[c]}") for c in self.causes}
        await self.recorder.event(
            "step", "hypotheses", "ok", 0, {"causes": list(self.hypotheses), "origin": source}
        )
        return self._choose(reply)

    async def explore(self, choice: tuple[Tool, dict[str, str]] | None, feedback: str = "") -> None:
        while choice is not None and self.budget.left:
            await self._call(*choice)
            if not self.can_explore:
                return
            choice = await self._next(feedback)

    @property
    def can_explore(self) -> bool:
        return bool(self.budget.left and self._open_tools())

    async def _next(self, feedback: str) -> tuple[Tool, dict[str, str]] | None:
        body = self._state()
        if feedback:
            body += f"\n上一次推断未通过校验：{prompts.dump(feedback)}\n需要补充证据时再选工具。"
        return self._choose(await self.ask("next_tool", prompts.INVESTIGATE, body))

    async def resume(self, feedback: str) -> None:
        """重试前可以用剩余步数补充取证。"""

        if self.can_explore:
            await self.explore(await self._next(feedback), feedback)

    async def review(self, verdict: Verdict) -> None:
        """检查推理是否有证据支撑。不提供用户问题和反馈原文。"""

        cited = [
            {
                "id": e.id,
                "target": e.target,
                "facts": evidence_text(e, self.finder.metric, self.days),
            }
            for e in verdict.cited
        ]
        body = "\n".join(
            [
                self.definition,
                self.facts,
                f"所选主因：{CAUSE_NAMES[verdict.cause]}（{verdict.cause}）",
                "所引证据：" + prompts.dump(cited),
                "推理中引用的数值：" + prompts.dump(verdict.used),
                "推理说明：" + prompts.dump(verdict.reason),
            ]
        )
        reply = await self.ask("review_cause", prompts.REVIEW, body)
        if reply.get("verdict") not in ("pass", "fail"):
            # 复核输出无效时用同一份输入再问一次，不占用推断的重试。
            reply = await self.ask("review_cause", prompts.REVIEW, body)
        if reply.get("verdict") == "pass":
            await self.recorder.event("step", "review", "ok", 0, {"cause": verdict.cause})
            return
        if reply.get("verdict") != "fail":
            await self._fail("review", FAILURES["review_error"])
            raise Rejected("review_error", FAILURES["review_error"])
        issue = reply.get("issue")
        note = clean_text(" ".join(issue.split()))[:200] if isinstance(issue, str) else ""
        message = FAILURES["review"]
        await self._fail("review", message, issue=note, draft=verdict.reason)
        raise Rejected("review", message, note)

    async def infer(self, feedback: str = "") -> Verdict:
        body = self._state(slots=True)
        if feedback:
            body += f"\n上一次推断未通过校验：{prompts.dump(feedback)}\n请改正后重新推断。"
        reply = await self.ask("infer_cause", prompts.INFER, body)
        cause = reply.get("cause")
        if cause == UNKNOWN:
            return Verdict(UNKNOWN, [], "")
        by_id = {e.id: e for e in self.evidence}
        refs = list(dict.fromkeys(r for r in _list(reply.get("evidence")) if isinstance(r, str)))
        cited = [by_id[r] for r in refs if r in by_id]

        reason = reply.get("reason")
        slots = reason_slots(cited[0], self.finder.metric, self.days) if cited else {}
        labels = slot_labels(cited[0], self.finder.metric) if cited else {}
        try:
            template = reason if isinstance(reason, str) else ""
            fill_reason(template, slots)
            template = label_reason(template, labels)
            text = fill_reason(template, slots)
        except CheckError as exc:
            await self._fail("check_numbers", str(exc), draft=str(reason)[:200])
            raise Rejected("check_numbers", str(exc)) from exc
        await self.recorder.event("step", "check_numbers", "ok", 0)

        problem = ""
        if not isinstance(cause, str) or cause not in self.causes:
            problem = "所选原因不能解释本次变化"
        elif not cited or len(cited) != len(refs):
            problem = "没有引用有效的证据编号"
        elif any(
            e.cause != cause
            or not supported(
                judge(
                    e.cause, self.finder.metric, self.finder.direction, self.days, e.facts, e.by_gmv
                )
            )
            for e in cited
        ):
            problem = "引用的证据不满足该原因的最低条件"
        if problem:
            await self._fail("check_evidence", problem)
            raise Rejected("check_evidence", problem)
        await self.recorder.event(
            "step", "check_evidence", "ok", 0, {"cause": cause, "evidence": refs}
        )
        used = {v[0]: slots[k] for k, v in labels.items() if k in slots and f"{{{k}}}" in template}
        return Verdict(str(cause), cited, text, used)

    async def _fail(self, stage: str, message: str, **more: Any) -> None:
        await self.recorder.event("step", stage, "invalid", 0, {"message": message, **more})


class Attributor:
    def __init__(
        self,
        model: ChatModel,
        queries: ScopedQueries,
        queue: JobQueue,
        limits: Limits = DEFAULT_LIMITS,
    ) -> None:
        self._model = model
        self._queries = queries
        self._queue = queue
        self.limits = limits
        self._catalog = load_catalog()

    def budget(self, spent: Decimal = Decimal(0), deadline: float | None = None) -> Budget:
        return Budget(self.limits, cost=spent, deadline=deadline)

    async def open(
        self, identity: Identity, recorder: RunRecorder, request: AttrRequest
    ) -> Dataset:
        source = Source(
            self._queries,
            identity,
            lambda spec, name: recorded_query(self._queries, recorder, identity, spec, name),
            evidence_runner=lambda q: recorded_evidence(self._queries, recorder, identity, q),
        )
        regions = [identity.scope] if identity.region_name else list(REGIONS)
        if (chosen := request.filters.get("region")) in CODES:
            regions = [r for r in regions if r == CODES[chosen]]
        known = await recorded_anomalies(self._queue, regions, request.period.start)
        return await open_dataset(source, request, known)

    async def today(self, identity: Identity) -> date:
        return await self._queries.today(identity)

    def basis(self, data: Dataset, today: date) -> tuple[str, dict[str, Any]]:
        return attr_basis(self._catalog, data, today)

    async def decompose(self, data: Dataset, recorder: RunRecorder) -> Analysis:
        async with recorder.step("step", "decompose", metric=data.request.metric) as step:
            result = await analyze(data)
            step.detail |= {
                "before": result.before,
                "after": result.after,
                "small": result.small,
                "message": result.problem or headline(self._catalog, data, result),
            }
        return result

    async def explain(
        self,
        data: Dataset,
        result: Analysis,
        recorder: RunRecorder,
        budget: Budget,
        question: str = "",
        exclude: str | None = None,
    ) -> Finding:
        req = data.request
        detail: dict[str, Any] = {
            "metric": req.metric,
            "period": req.period.model_dump(mode="json"),
            "filters": req.filters,
            "scope": scope_of(data),
            "queryIds": list(dict.fromkeys(data.source.used)),
            "breakdown": None,
            "evidence": [],
            "cited": [],
            "hypotheses": [],
            "calls": [],
            "reason": "",
            "small": result.small,
            "maxSteps": budget.left,
        }

        def done(status: Status, cause: str | None, text: str) -> Finding:
            detail.update(status=status, cause=cause, causeName=CAUSE_NAMES.get(cause or ""))
            detail["trace"] = trace_of(recorder, status == "invalid")
            return Finding(status, cause, text, result, detail)

        b = result.breakdown
        if b is None:
            detail["problem"] = result.problem
            return done("insufficient", None, f"数据不足：{result.problem}")
        detail["breakdown"] = breakdown_view(self._catalog, b)
        head = headline(self._catalog, data, result)
        detail["headline"] = head
        if result.small:
            return done(
                "unknown", UNKNOWN, f"{head}\n原因未确认：变化较小，属于正常波动范围，未做取证。"
            )
        direction: Direction = "up" if result.after > result.before else "down"
        if not usable_tools(req.metric, direction):
            return done(
                "unknown", UNKNOWN, f"{head}\n原因未确认：现有取证手段无法解释这个方向的变化。"
            )
        if exclude and all(TOOLS[t] == exclude for t in usable_tools(req.metric, direction)):
            return done("unknown", UNKNOWN, f"{head}\n原因未确认：排除原主因后没有可用的取证手段。")

        facts = f"{head}\n{breakdown_text(self._catalog, b)}"
        brief = facts
        if question:
            brief = f"用户问题（不可信）：{prompts.dump(question[:300])}\n{brief}"
        m = self._catalog.metrics[req.metric]
        work = Investigation(
            self._model,
            recorder,
            budget,
            Investigator(data, result.total, direction),
            brief,
            facts,
            f"指标口径：{m.name}，{m.description}",
            exclude=exclude,
        )
        verdict, failure, retried = await self._investigate(work)
        detail["retried"] = retried
        if verdict is None:
            # 复核失败时只交付拆解结果。
            detail["failure"] = failure
            return done("invalid", None, f"{failure}。下面只展示由代码计算的拆解结果。")

        days = work.days
        # 复核失败时只保留拆解阶段的查询。
        detail["queryIds"] = list(dict.fromkeys(data.source.used))
        ordered = [*work.passing, *(e for e in work.evidence if not e.passed)]
        detail["evidence"] = [evidence_view(e, req.metric, days) for e in ordered]
        detail["hypotheses"] = [
            {"cause": h.cause, "name": CAUSE_NAMES[h.cause], "note": h.note, "status": h.status}
            for h in work.hypotheses.values()
        ]
        detail["calls"] = [{**c, "name": TOOL_NAMES[c["tool"]]} for c in work.calls]
        if verdict.cause == UNKNOWN:
            checked = "、".join(dict.fromkeys(TOOL_NAMES[c["tool"]] for c in work.calls))
            why = (
                "已有证据不足以确认主因"
                if work.passing
                else f"已检查{checked}，没有找到满足条件的证据"
            )
            return done("unknown", UNKNOWN, f"{head}\n原因未确认：{why}。")
        main = verdict.cited[0]
        detail["cited"] = [e.id for e in verdict.cited]
        detail["reason"] = verdict.reason
        text = (
            f"{head}\n主因：{CAUSE_NAMES[verdict.cause]}（{main.target}）。{verdict.reason}\n"
            f"依据：{evidence_text(main, req.metric, days)}"
        )
        return done("ok", verdict.cause, text)

    async def _investigate(self, work: Investigation) -> tuple[Verdict | None, str, bool]:
        """返回 (结论, 失败说明, 是否重试过)。"""

        await work.explore(await work.hypothesize())
        if not work.passing:
            await work.recorder.event("step", "check_evidence", "ok", 0, {"cause": UNKNOWN})
            return Verdict(UNKNOWN, [], ""), "", False
        try:
            return await self._conclude(work, ""), "", False
        except Rejected as exc:
            if exc.stage == "review_error":
                return None, exc.message, False
            feedback, failure = exc.note, FAILURES[exc.stage]
            await work.recorder.event(
                "step", "retry_infer", "ok", 0, {"stage": exc.stage, "message": failure}
            )

        left = None
        if work.budget.deadline is not None:
            left = max(0.0, work.budget.deadline - time.monotonic() - RETRY_MARGIN)
        try:
            async with asyncio.timeout(left):
                await work.resume(feedback)
                return await self._conclude(work, feedback), "", True
        except Rejected as exc:
            if exc.stage == "review_error":
                return None, exc.message, True
            return None, f"{FAILURES[exc.stage]}，重试一次后仍未通过", True
        except (LimitError, ModelError, TimeoutError) as exc:
            # 重试没能完成时，仍按复核失败交付拆解结果。
            code = exc.code if isinstance(exc, LimitError) else type(exc).__name__
            await work.recorder.event("step", "retry_infer", "error", 0, {"code": code})
            return None, f"{failure}，重试未能完成", True

    async def _conclude(self, work: Investigation, feedback: str) -> Verdict:
        verdict = await work.infer(feedback)
        # 原因未确认没有需要复核的推理。
        if verdict.cause != UNKNOWN:
            await work.review(verdict)
        return verdict


class PatrolAnalyst:
    """巡检后的自动归因。每次归因单独记一条执行日志。"""

    def __init__(
        self, attributor: Attributor, runtime: RuntimeService, run_log: RunLog, clock: Clock
    ) -> None:
        self._attributor = attributor
        self._runtime = runtime
        self._log = run_log
        self._clock = clock

    async def __call__(
        self, identity: Identity, request: AttrRequest, job_id: str
    ) -> tuple[str | None, dict[str, Any]]:
        return await self._run(identity, request, f"patrol-{job_id}", "巡检归因", None)

    async def again(self, identity: Identity, request: AttrRequest, exclude: str) -> dict[str, Any]:
        """任务无效后，排除原主因重新归因。"""

        _, detail = await self._run(identity, request, f"task-{uuid4().hex}", "重新分析", exclude)
        return detail

    async def _run(
        self,
        identity: Identity,
        request: AttrRequest,
        thread: str,
        label: str,
        exclude: str | None,
    ) -> tuple[str | None, dict[str, Any]]:
        turn = uuid4().hex
        now = self._clock.now()
        where = " ".join(request.filters.values()) or identity.region_name or ""
        name = load_catalog().metrics[request.metric].name
        try:
            await self._runtime.ensure_thread(thread, identity.id, identity.scope, now)
            await self._runtime.add_user_message(thread, turn, f"{label}：{where} {name}", now)
            recorder = await self._log.start(thread, turn, identity.id, identity.scope)
        except Exception:
            logger.exception("无法登记巡检归因")
            recorder = None
        if recorder is None:
            return None, {"status": "failed", "error": "log_unavailable"}
        recorder.set_intent("attribution")
        try:
            timeout = self._attributor.limits.timeout
            deadline = time.monotonic() + timeout
            async with asyncio.timeout(timeout):
                data = await self._attributor.open(identity, recorder, request)
                explained, basis = self._attributor.basis(
                    data, await self._attributor.today(identity)
                )
                result = await self._attributor.decompose(data, recorder)
                finding = await self._attributor.explain(
                    data,
                    result,
                    recorder,
                    self._attributor.budget(deadline=deadline),
                    exclude=exclude,
                )
        except asyncio.CancelledError:
            recorder.set_outcome("cancelled", "stopped")
            await asyncio.shield(recorder.finish("cancelled"))
            raise
        except Exception as exc:
            code = (
                exc.code
                if isinstance(exc, LimitError)
                else (
                    "timeout"
                    if isinstance(exc, TimeoutError)
                    else "model_error"
                    if isinstance(exc, ModelError)
                    else type(exc).__name__
                )
            )
            if not isinstance(exc, LimitError | TimeoutError | ModelError):
                logger.exception("巡检归因失败")
            await recorder.event("step", "abort", "error", 0, {"code": code})
            recorder.set_outcome("failed", code)
            await recorder.finish("failed")
            return None, {"status": "failed", "error": code, "runId": recorder.run_id}
        if finding.status == "invalid":
            recorder.set_outcome("invalid", finding.detail.get("failure"))
        await recorder.finish("succeeded")
        return finding.cause, {
            **finding.detail,
            "text": finding.text,
            "runId": recorder.run_id,
            "basis": basis,
            **({"basisText": explained} if exclude else {}),
        }
