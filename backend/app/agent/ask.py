"""问答流程：召回 → 解析 →（澄清）→ 查询（失败时修正）→ 结论与校验。
归因问题走 解析 → 拆解 → 取证推断。

待恢复的中断以业务库为准。图跑完后先把待交付内容写进检查点，再在一个事务里落库。
落库失败时，下次运行前对账补写。
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal, NotRequired, TypedDict
from uuid import uuid4

from ag_ui.core import (
    CustomEvent,
    Interrupt,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedCancelledOutcome,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    RunStartedEvent,
    StepFinishedEvent,
    StepStartedEvent,
)
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import ValidationError

from app.agent.attribution import Attributor
from app.agent.limits import LimitError, Limits, recorded_chat
from app.agent.prompts import chosen_prompt, conclude_prompt, parse_prompt, repair_prompt
from app.agent.recorded_query import recorded_query
from app.agent.runner import CONTENT_BLOCK_EVENT
from app.core.clock import Clock
from app.core.content import ContentBlock, ContentKind
from app.core.model import ChatMessage, ChatModel, ModelError
from app.modules.analysis.attribution import (
    Analysis,
    Dataset,
    UnsupportedError,
    parse_launch,
    parse_request,
)
from app.modules.analysis.clarify import candidates, compatible, executable, fill, pin_time
from app.modules.analysis.intent import ParsedIntent, load_json, merge_query
from app.modules.feedback.trial import TrialResult
from app.modules.identity.catalog import Identity
from app.modules.report.answer import (
    CheckError,
    basis,
    coverage_notices,
    safe_text,
    table,
)
from app.modules.report.attribution import breakdown_table
from app.modules.report.facts import build_facts, compose, default_picks, needs_choice, pick
from app.modules.report.present import chart, suggestions
from app.modules.retrieval.recall import Recall, Retriever
from app.modules.runtime.runlog import (
    FinalStatus,
    RunLog,
    RunRecorder,
    TrialRecorder,
    clean_text,
    to_json,
)
from app.modules.runtime.service import (
    PendingInterrupt,
    RuntimeService,
    StoredInterrupt,
    ThreadInterrupt,
)
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.additions import Config, LiveConfig
from app.modules.semantic.catalog import REGION, TIME, Catalog
from app.modules.semantic.compiler import Scope
from app.modules.semantic.guard import check_question_scope, check_raw_scope
from app.modules.semantic.query import QueryError, ScopeError
from app.modules.semantic.service import QueryResult
from app.modules.semantic.templates import render_template

logger = logging.getLogger(__name__)

MAX_REPAIRS = 2
STEP_NAMES = (
    "recall",
    "parse",
    "apply",
    "execute",
    "repair",
    "conclude",
    "attribute",
    "investigate",
)
# 归因开始计算前推送的口径和基期，不落库。
BASIS_EVENT = "attribution_basis"
UNSUPPORTED = "这个问题超出了当前支持的指标和维度范围，暂时无法回答。"
UNPARSED = "没能把这个问题转换成可执行的查询，请换个说法或调整条件后再试。"
CLARIFY = "你想查看哪个指标？"
EXPIRED = "这次澄清已失效，请重新提问。"


class TurnError(Exception):
    """请求在开始执行前被拒绝。"""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class AskState(TypedDict):
    """写入检查点的图状态。身份和日志句柄不在这里。"""

    question: str
    turn: str
    next: NotRequired[str]
    # 澄清所需的候选指标和已确定的查询条件。
    pending: NotRequired[dict[str, Any]]
    # 待交付到业务库的结果，落库失败后据此补写。
    delivery: NotRequired[dict[str, Any]]


@dataclass(frozen=True)
class Resume:
    """校验过的恢复请求。metric 为空表示取消。"""

    stored: StoredInterrupt
    internal: dict[str, Any]
    metric: str | None


class StopSignal:
    """用户要求停止一次执行。只在图运行期间生效。"""

    def __init__(self) -> None:
        self.requested = False
        self._task: asyncio.Task[None] | None = None

    def request(self) -> None:
        if not self.requested:
            self.requested = True
            if self._task is not None:
                self._task.cancel()

    def watch(self, task: asyncio.Task[None]) -> None:
        self._task = task
        if self.requested:
            task.cancel()

    def release(self) -> None:
        self._task = None


def _config(thread_id: str, checkpoint_id: str | None = None) -> dict[str, Any]:
    # 会话号不含斜杠，加前缀后不会和验证流程的检查点冲突。
    conf = {"thread_id": f"ask/{thread_id}"}
    if checkpoint_id:
        conf["checkpoint_id"] = checkpoint_id
    return {"configurable": conf}


@dataclass
class AskContext:
    identity: Identity
    recorder: RunRecorder
    thread_id: str
    turn_id: str
    limits: Limits
    deadline: float = field(default_factory=time.monotonic)
    steps: int = 0
    cost: Decimal = Decimal(0)
    repairs: int = 0
    today: date = date.min
    data_start: date | None = None
    previous: dict[str, Any] | None = None
    recall: Recall = field(default_factory=lambda: Recall([], []))
    messages: list[ChatMessage] = field(default_factory=list)
    query: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    result: QueryResult | None = None
    query_id: str = ""
    blocks: list[dict[str, Any]] = field(default_factory=list)
    outcome: tuple[FinalStatus, str | None] = ("succeeded", None)
    last_query: dict[str, Any] | None = None
    pending: dict[str, Any] | None = None
    resumed: str | None = None
    chosen: str | None = None
    draft: dict[str, Any] = field(default_factory=dict)
    launched: bool = False
    dataset: Dataset | None = None
    analysis: Analysis | None = None
    timer: asyncio.Timeout | None = None
    trial: bool = False

    def extend(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds
        if self.timer is not None:
            self.timer.reschedule(asyncio.get_running_loop().time() + seconds)

    def spend_step(self) -> None:
        self.steps += 1
        if self.steps > self.limits.max_steps:
            raise LimitError("max_steps", "本次分析的步骤过多，已停止。请简化问题后重试。")

    def settle(self, status: FinalStatus, reason: str | None = None) -> None:
        self.outcome = (status, reason)
        self.recorder.set_outcome(status, reason)

    def block(self, kind: ContentKind, title: str, body: str, **extra: Any) -> None:
        extra = {"runId": self.recorder.run_id, **extra}
        if self.query_id:
            extra["queryId"] = self.query_id
        block = ContentBlock(
            id=f"{self.turn_id}:{kind}", kind=kind, title=title, body=body, extra=to_json(extra)
        )
        self.blocks.append(block.model_dump(by_alias=True))


Node = Callable[[AskState, Runtime[AskContext]], Awaitable[str]]


def _delivery(ctx: AskContext) -> dict[str, Any]:
    return to_json(
        {
            "turn": ctx.turn_id,
            "scope": ctx.identity.scope,
            "resumed": ctx.resumed,
            "chosen": ctx.chosen,
            "blocks": ctx.blocks,
            "query": ctx.last_query,
            "outcome": list(ctx.outcome),
        }
    )


def _clarify(state: AskState) -> dict[str, str]:
    # 只做中断。选择由服务端校验后放进运行上下文，重试时不会沿用上次的值。
    interrupt({"turn": state["turn"]})
    return {"next": "apply"}


def _deliver(state: AskState, runtime: Runtime[AskContext]) -> dict[str, Any]:
    return {"delivery": _delivery(runtime.context)}


class AskAgent:
    def __init__(
        self,
        model: ChatModel,
        queries: ScopedQueries,
        runtime: RuntimeService,
        run_log: RunLog,
        clock: Clock,
        limits: Limits | None = None,
        attributor: Attributor | None = None,
    ) -> None:
        self._attributor = attributor
        self._model = model
        self._queries = queries
        self._runtime = runtime
        self.run_log = run_log
        self._clock = clock
        self._limits = limits or Limits()
        self.live = LiveConfig(Config())
        self._config = self.live.current
        self._catalog = self._config.catalog
        self._retriever = Retriever(self._catalog)
        self._saver: BaseCheckpointSaver | None = None
        self._graph: Any = None
        self._bound: AskAgent | None = None

    def _copy(self, config: Config, attributor: Attributor | None) -> "AskAgent":
        other = AskAgent(
            self._model,
            self._queries,
            self._runtime,
            self.run_log,
            self._clock,
            self._limits,
            attributor,
        )
        other._config = config
        other._catalog = config.catalog
        other._retriever = Retriever(config.catalog)
        return other

    def current(self) -> "AskAgent":
        """绑定当前生效配置的实例。进行中的执行继续用开始时的那一份。"""

        config = self.live.current
        if config is self._config:
            return self
        if self._bound is None or self._bound._config is not config:
            self._bound = self._copy(config, self._attributor)
            if self._saver is not None:
                self._bound.attach(self._saver)
        return self._bound

    async def trial(self, catalog: Catalog, identity: Identity, question: str) -> TrialResult:
        """用指定配置在内存里跑一遍问数，不写执行记录和会话。"""

        agent = self._copy(Config(catalog), None)
        agent.attach(InMemorySaver())
        recorder = TrialRecorder(self.run_log, identity.id, identity.scope)
        ctx = AskContext(
            identity,
            recorder,
            "trial",
            "trial",
            self._limits,
            deadline=time.monotonic() + self._limits.timeout,
            trial=True,
        )
        config = {**_config("trial"), "recursion_limit": self._limits.max_steps + 5}
        try:
            await agent._graph.ainvoke({"question": question, "turn": "trial"}, config, context=ctx)
        except LimitError as exc:
            return TrialResult(status="failed", text=exc.message)
        except TimeoutError:
            return TrialResult(status="failed", text="试跑超时")
        except ModelError:
            return TrialResult(status="failed", text="模型服务暂时不可用")
        except Exception:
            logger.exception("试跑失败")
            return TrialResult(status="failed", text="试跑出错")
        if ctx.pending:
            return TrialResult(status="interrupted", intent="clarify", text=ctx.pending["message"])
        blocks = {b["kind"]: b for b in ctx.blocks}
        shown = next((blocks[k] for k in ("conclusion", "rejection", "error") if k in blocks), None)
        status, reason = ctx.outcome
        grid = blocks.get("table", {}).get("extra", {})
        return TrialResult(
            status=status,
            intent=recorder.intent,
            text=shown["body"] if shown else (reason or ""),
            query=recorder.queries[-1] if recorder.queries else None,
            preset=(ctx.query.get("time_range") or {}).get("preset") if ctx.result else None,
            today=ctx.today,
            columns=[{"key": c["key"], "label": c["label"]} for c in grid.get("columns", [])],
            rows=grid.get("display", [])[:10],
        )

    def attach(self, checkpointer: BaseCheckpointSaver) -> None:
        """检查点连接在应用启动后才可用。"""

        self._saver = checkpointer
        self._graph = self._build(checkpointer)

    def _build(self, checkpointer: BaseCheckpointSaver) -> Any:
        nodes: dict[str, Node] = {
            "recall": self._recall,
            "parse": self._parse,
            "apply": self._apply,
            "execute": self._execute,
            "repair": self._repair,
            "conclude": self._conclude,
            "attribute": self._attribute,
            "investigate": self._investigate,
        }
        builder = StateGraph(AskState, context_schema=AskContext)
        targets = [*nodes, "clarify", "deliver"]
        for name, node in nodes.items():
            builder.add_node(name, self._wrap(name, node))
            builder.add_conditional_edges(name, lambda s: s["next"], targets)
        builder.add_node("clarify", _clarify)
        builder.add_edge("clarify", "apply")
        builder.add_node("deliver", _deliver)
        builder.add_edge("deliver", END)
        builder.add_edge(START, "recall")
        return builder.compile(checkpointer=checkpointer)

    @staticmethod
    def _wrap(name: str, node: Node) -> Callable[..., Awaitable[dict[str, Any]]]:
        async def run(state: AskState, runtime: Runtime[AskContext]) -> dict[str, Any]:
            ctx = runtime.context
            ctx.spend_step()
            runtime.stream_writer({"start": name})
            async with ctx.recorder.step("step", name) as step:
                async with asyncio.timeout(ctx.deadline - time.monotonic()) as timer:
                    ctx.timer = timer
                    target = await node(state, runtime)
                step.detail["next"] = "end" if target == END else target
            runtime.stream_writer({"end": name})
            update: dict[str, Any] = {"next": "deliver" if target == END else target}
            if target == "clarify":
                update["pending"] = ctx.pending
            return update

        return run

    async def _forget(self, thread_id: str) -> None:
        assert self._saver is not None
        await self._saver.adelete_thread(_config(thread_id)["configurable"]["thread_id"])

    async def _forget_quietly(self, thread_id: str) -> None:
        # 结果已经落库，残留的检查点留到下次对账时清理。
        try:
            await self._forget(thread_id)
        except Exception:
            logger.exception("清理检查点失败")

    async def _commit(self, thread_id: str, delivery: dict[str, Any]) -> list[Any]:
        blocks = [ContentBlock.model_validate(b) for b in delivery["blocks"]]
        stored = await self._runtime.commit_turn(
            thread_id, delivery["turn"], blocks, self._clock.now(), last_query=delivery["query"]
        )
        await self._forget_quietly(thread_id)
        return [
            CustomEvent(name=CONTENT_BLOCK_EVENT, value=b.model_dump(by_alias=True)) for b in stored
        ]

    async def reconcile(self, thread_id: str, identity: Identity) -> StoredInterrupt | None:
        """持锁后、运行前对账，返回仍然有效的中断。"""

        stored = await self._runtime.stored_interrupt(thread_id)
        if stored is not None:
            return stored
        snapshot = await self._graph.aget_state(_config(thread_id))
        if snapshot.created_at is None:
            return None
        delivery = snapshot.values.get("delivery")
        if (
            delivery
            and delivery["resumed"] is None
            and identity.scope in ("all", delivery["scope"])
            and not await self._runtime.has_blocks(thread_id, [b["id"] for b in delivery["blocks"]])
        ):
            await self._commit(thread_id, delivery)
        else:
            # 中断没能写进业务库，或结果早已交付，这份检查点作废。
            await self._forget(thread_id)
        return None

    async def _expire(self, thread_id: str, turn_id: str) -> None:
        block = ContentBlock(
            id=f"{turn_id}:error",
            kind="error",
            title="澄清已失效",
            body=EXPIRED,
            extra={"code": "expired"},
        )
        await self._runtime.commit_turn(thread_id, turn_id, [block], self._clock.now())
        await self._forget_quietly(thread_id)

    async def prepare_resume(
        self, payload: RunAgentInput, identity: Identity, stored: StoredInterrupt | None
    ) -> Resume:
        """重新校验权限和候选值。不通过时中断保持不变。"""

        if stored is None:
            raise TurnError(409, "当前没有待恢复的中断")
        entries = payload.resume or []
        expected = [item.id for item in stored.interrupt.interrupts]
        if stored.internal is None or [e.interrupt_id for e in entries] != expected:
            raise TurnError(409, "恢复内容与待处理中断不匹配")
        internal, entry = stored.internal, entries[0]
        if entry.status == "cancelled":
            return Resume(stored, internal, None)
        if internal["scope"] != identity.scope:
            raise TurnError(403, "数据权限已变化，请取消后重新提问")
        metric = (entry.payload or {}).get("metric")
        if not metric or metric not in internal["options"]:
            raise TurnError(422, "请从候选项中选择一个指标")
        if not compatible(self._catalog, internal["draft"], metric):
            raise TurnError(422, "该指标已不可用，请选择其他指标或取消")
        paused = await self._graph.aget_state(_config(payload.thread_id, internal["checkpoint"]))
        if paused.created_at is None or "clarify" not in paused.next:
            await self._expire(payload.thread_id, stored.interrupt.turn_id)
            raise TurnError(409, EXPIRED)
        return Resume(stored, internal, metric)

    async def stream(
        self,
        payload: RunAgentInput,
        identity: Identity,
        recorder: RunRecorder,
        turn_id: str,
        question: str,
        resume: Resume | None = None,
        stop: StopSignal | None = None,
    ) -> AsyncIterator[Any]:
        """产出 AG-UI 事件。内容块整轮落库后才推送。"""

        thread = payload.thread_id
        if self._config.released:
            recorder.config_version = self._config.version
        ctx = AskContext(
            identity,
            recorder,
            thread,
            turn_id,
            self._limits,
            deadline=time.monotonic() + self._limits.timeout,
        )
        yield RunStartedEvent(thread_id=thread, run_id=payload.run_id)
        done = RunFinishedEvent(thread_id=thread, run_id=payload.run_id)

        graph_input: Any = {"question": question, "turn": turn_id}
        config = _config(thread)
        if resume is not None:
            recorder.set_intent("clarify")
            ctx.resumed = resume.stored.interrupt.interrupts[0].id
            if resume.metric is None:
                ctx.block("notice", "已取消", "已取消这次提问。", code="cancelled")
                await recorder.event("step", "cancel", "ok", 0)
                recorder.set_outcome("cancelled")
                for event in await self._commit(thread, _delivery(ctx)):
                    yield event
                yield RunFinishedEvent(
                    thread_id=thread, run_id=payload.run_id, outcome=RunFinishedCancelledOutcome()
                )
                return
            ctx.chosen = resume.metric
            latest = (await self._graph.aget_state(config)).values.get("delivery")
            if latest and (latest["resumed"], latest["chosen"]) == (ctx.resumed, ctx.chosen):
                # 上次用同样的选择已经跑完，只是没落库，直接补写。
                await recorder.event("step", "backfill", "ok", 0)
                status, reason = latest["outcome"]
                recorder.set_outcome(status, reason)
                for event in await self._commit(thread, latest):
                    yield event
                yield done
                return
            # 每次都从暂停时的检查点开始，失败重试时采用新的选择。
            config = _config(thread, resume.internal["checkpoint"])
            graph_input = Command(resume=True)

        config["recursion_limit"] = self._limits.max_steps + 5
        failure: tuple[str, str] | None = None
        stop = stop or StopSignal()
        progress: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def drive() -> None:
            events = self._graph.astream(
                graph_input, config, context=ctx, stream_mode="custom", durability="exit"
            )
            async with aclosing(events):
                async for event in events:
                    progress.put_nowait(event)

        # 图在单独的任务里运行，停止时只取消它，收尾和落库不受影响。
        task = asyncio.create_task(drive())
        # 任务还没开始就被取消时，也要让读取方结束等待。
        task.add_done_callback(lambda _: progress.put_nowait(None))
        stop.watch(task)
        stopped = False
        try:
            while (event := await progress.get()) is not None:
                if "start" in event:
                    yield StepStartedEvent(step_name=event["start"])
                elif "end" in event:
                    yield StepFinishedEvent(step_name=event["end"])
                elif "basis" in event:
                    yield CustomEvent(name=BASIS_EVENT, value=event["basis"])
            await task
            # 图在停止请求到达的同时跑完，结果尚未交付，仍按停止处理。
            stopped = stop.requested
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if not stop.requested or (current is not None and current.cancelling()):
                raise
            stopped = True
        except LimitError as exc:
            failure = (exc.code, exc.message)
        except TimeoutError:
            failure = ("timeout", "本次分析超时，已停止。请稍后重试。")
        except ModelError as exc:
            logger.warning("模型调用失败：%s", exc)
            failure = ("model_error", "模型服务暂时不可用，请稍后重试。")
        finally:
            stop.release()
            if not task.done():
                task.cancel()
                await asyncio.wait({task})

        if stopped:
            ctx.blocks, ctx.last_query, ctx.query_id = [], None, ""
            ctx.block("notice", "已停止", "已停止这次分析，没有生成结果。", code="stopped")
            await recorder.event("step", "stop", "ok", 0)
            ctx.settle("cancelled", "stopped")
            for item in await self._commit(thread, _delivery(ctx)):
                yield item
            yield RunFinishedEvent(
                thread_id=thread, run_id=payload.run_id, outcome=RunFinishedCancelledOutcome()
            )
            return

        if failure:
            code, message = failure
            await recorder.event("step", "abort", "error", 0, {"code": code})
            ctx.settle("failed", code)
            if resume is not None:
                # 保留中断，用户可以重试或取消。
                yield RunErrorEvent(message=message, code=code)
                return
            ctx.block("error", "执行出错", message, code=code)
            delivery = _delivery(ctx)
        else:
            snapshot = await self._graph.aget_state(_config(thread))
            if snapshot.interrupts and ctx.pending and resume is None:
                for event in await self._pause(
                    ctx, payload, snapshot.config["configurable"]["checkpoint_id"]
                ):
                    yield event
                return
            delivery = snapshot.values.get("delivery")
            if not delivery or (delivery["turn"], delivery["chosen"]) != (turn_id, ctx.chosen):
                raise RuntimeError("问答图没有产出本轮结果")
            if resume is not None and ctx.result is None and ctx.outcome[0] == "rejected":
                # 没有查出结果，保留中断，让用户改选或取消。
                ctx.settle("failed", "no_result")
                yield RunErrorEvent(
                    message="没能按所选指标完成查询，请重试、改选其他指标或取消。",
                    code="no_result",
                )
                return
        for event in await self._commit(thread, delivery):
            yield event
        yield done

    async def _pause(
        self, ctx: AskContext, payload: RunAgentInput, checkpoint_id: str
    ) -> list[Any]:
        assert ctx.pending is not None
        options, message = ctx.pending["options"], ctx.pending["message"]
        choices = [{"key": k, "name": self._catalog.metrics[k].name} for k in options]
        interrupt_id = uuid4().hex
        schema = {
            "type": "object",
            "properties": {
                "metric": {
                    "type": "string",
                    "title": "指标",
                    "oneOf": [{"const": c["key"], "title": c["name"]} for c in choices],
                }
            },
            "required": ["metric"],
        }
        item = PendingInterrupt(
            id=interrupt_id, reason="clarification", message=message, response_schema=schema
        )
        internal = {
            "checkpoint": checkpoint_id,
            "scope": ctx.identity.scope,
            "options": options,
            "draft": ctx.pending["draft"],
        }
        ctx.block(
            "clarification", "需要补充信息", message, options=choices, interruptId=interrupt_id
        )
        stored = await self._runtime.commit_turn(
            ctx.thread_id,
            ctx.turn_id,
            [ContentBlock.model_validate(b) for b in ctx.blocks],
            self._clock.now(),
            pause=StoredInterrupt(
                ThreadInterrupt(turn_id=ctx.turn_id, interrupts=[item]), internal
            ),
        )
        outcome = RunFinishedInterruptOutcome(
            interrupts=[
                Interrupt(
                    id=interrupt_id,
                    reason="clarification",
                    message=message,
                    response_schema=schema,
                )
            ]
        )
        return [
            *(
                CustomEvent(name=CONTENT_BLOCK_EVENT, value=b.model_dump(by_alias=True))
                for b in stored
            ),
            RunFinishedEvent(thread_id=payload.thread_id, run_id=payload.run_id, outcome=outcome),
        ]

    async def _chat(self, ctx: AskContext, name: str, messages: list[ChatMessage]) -> str:
        reply = await recorded_chat(
            self._model, ctx.recorder, name, messages, ctx.cost, ctx.limits.max_cost
        )
        ctx.cost += reply.cost
        return reply.text

    def _reject(
        self,
        runtime: Runtime[AskContext],
        status: Literal["rejected", "forbidden"],
        message: str,
        reason: str,
    ) -> str:
        ctx = runtime.context
        ctx.settle(status, reason[:500])
        title = "无权查看" if status == "forbidden" else "暂时无法回答"
        ctx.block("rejection", title, message, status=status)
        return END

    def _forbid(self, runtime: Runtime[AskContext], message: str) -> str:
        return self._reject(runtime, "forbidden", message, message)

    async def _recall(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        ctx, question = runtime.context, state["question"]
        who = ctx.identity
        try:
            check_question_scope(who, question)
        except ScopeError as exc:
            ctx.recorder.set_intent("forbidden")
            await ctx.recorder.event("step", "scope_check", "forbidden", 0, {"code": exc.code})
            return self._forbid(runtime, exc.message)

        ctx.recall = self._retriever.recall(question)
        ctx.today = await self._queries.today(who)
        ctx.data_start = await self._queries.data_start(who)
        await ctx.recorder.event(
            "tool",
            "retrieve",
            "ok",
            0,
            {"metrics": ctx.recall.metrics, "templates": ctx.recall.templates},
        )
        launch = parse_launch(self._catalog, question) if self._attributor else None
        if launch is not None:
            # 页面按条件发起的归因，条件已经明确，不再交给模型解析。
            ctx.recorder.set_intent("attribution")
            ctx.query, ctx.launched = launch, True
            return "attribute"
        hit = ctx.recall.direct
        if hit:
            ctx.recorder.set_intent("template")
            spec = render_template(self._catalog, hit.key, hit.args)
            ctx.query = spec.model_dump(mode="json", exclude_none=True)
            return "execute"

        await self._open_dialog(ctx, question)
        return "parse"

    async def _open_dialog(self, ctx: AskContext, question: str) -> None:
        who = ctx.identity
        if not ctx.trial:
            ctx.previous = await self._runtime.last_query(ctx.thread_id, who.id, who.scope)
        previous = ctx.previous
        if previous and previous.get("attribution"):
            ctx.previous = {k: v for k, v in previous.items() if k != "attribution"}
        values = {
            d: await self._queries.dimension_values(who, d)
            for d in self._catalog.dimensions
            if d != TIME
        }
        prompt = parse_prompt(
            self._catalog,
            self._retriever,
            ctx.recall,
            ctx.today,
            who.region_name,
            values,
            previous,
        )
        ctx.messages = [ChatMessage("system", prompt), ChatMessage("user", question)]
        if ctx.chosen:
            ctx.messages.append(
                ChatMessage("system", chosen_prompt(self._catalog, ctx.chosen, ctx.draft))
            )

    async def _ask_back(self, runtime: Runtime[AskContext], parsed: ParsedIntent) -> str:
        ctx = runtime.context
        # 空值表示没有这项条件。
        draft = {k: v for k, v in (parsed.query or {}).items() if v is not None}
        if parsed.follow_up and ctx.previous:
            draft = merge_query(ctx.previous, parsed.query or {})
        draft.pop("metrics", None)
        draft = pin_time(draft, ctx.today)
        try:
            check_raw_scope(ctx.identity, draft)
        except ScopeError as exc:
            ctx.recorder.set_intent("forbidden")
            await ctx.recorder.event("step", "scope_check", "forbidden", 0, {"code": exc.code})
            return self._forbid(runtime, exc.message)
        options = candidates(self._catalog, draft, parsed.options, ctx.recall.metrics)
        if not options:
            return self._reject(runtime, "rejected", UNPARSED, "没有可用的候选指标")
        ctx.pending = to_json(
            {"options": options, "draft": draft, "message": safe_text(parsed.message, CLARIFY)}
        )
        return "clarify"

    async def _apply(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        """用当前身份重新检查后，按用户的选择继续。"""

        ctx, question = runtime.context, state["question"]
        pending = state.get("pending")
        if not pending or ctx.chosen not in pending["options"]:
            raise RuntimeError("缺少已校验的澄清选择")
        assert ctx.chosen is not None
        who = ctx.identity
        ctx.draft = pending["draft"]
        query = fill(self._catalog, ctx.draft, ctx.chosen)
        try:
            check_question_scope(who, question)
            check_raw_scope(who, query)
            ctx.today = await self._queries.today(who)
            ready = executable(self._catalog, query, Scope(who.region_name), ctx.today)
        except ScopeError as exc:
            ctx.recorder.set_intent("forbidden")
            await ctx.recorder.event("step", "scope_check", "forbidden", 0, {"code": exc.code})
            return self._forbid(runtime, exc.message)
        await ctx.recorder.event("step", "clarified", "ok", 0, {"metric": ctx.chosen})
        ctx.recorder.set_intent("query")
        ctx.data_start = await self._queries.data_start(who)
        ctx.recall = self._retriever.recall(question)
        await self._open_dialog(ctx, question)
        if not ready or not pending["draft"]:
            # 条件不全或有误时，带着选定的指标重新解析。
            return "parse"
        ctx.query = query
        ctx.messages.append(
            ChatMessage("assistant", json.dumps({"intent": "query", "query": query}))
        )
        return "execute"

    async def _parse(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        return await self._understand(runtime, "parse_intent")

    async def _repair(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        ctx = runtime.context
        ctx.repairs += 1
        ctx.messages.append(ChatMessage("user", repair_prompt(ctx.error)))
        return await self._understand(runtime, "repair_query")

    def _retry(self, runtime: Runtime[AskContext], error: str) -> str:
        ctx = runtime.context
        if ctx.repairs >= MAX_REPAIRS or not ctx.messages:
            return self._reject(runtime, "rejected", UNPARSED, f"查询无法执行：{error}")
        ctx.error = clean_text(error)
        return "repair"

    async def _retry_checked(self, runtime: Runtime[AskContext], raw: Any, error: str) -> str:
        """进入修正前再查一次范围，越权请求不交给模型改写。"""

        ctx = runtime.context
        if isinstance(raw, dict):
            try:
                check_raw_scope(ctx.identity, raw)
            except ScopeError as exc:
                await ctx.recorder.event("step", "scope_check", "forbidden", 0, {"code": exc.code})
                return self._forbid(runtime, exc.message)
        return self._retry(runtime, error)

    async def _understand(self, runtime: Runtime[AskContext], name: str) -> str:
        ctx = runtime.context
        text = await self._chat(ctx, name, ctx.messages)
        ctx.messages.append(ChatMessage("assistant", clean_text(text.strip()) or "{}"))
        region = ctx.identity.region_name
        raw: Any = None
        try:
            raw = load_json(text)
            # 权限判断先于结构校验，格式有误的越权声明也不进入修正。
            if (
                region
                and isinstance(raw, dict)
                and (raw.get("intent") == "forbidden" or raw.get("coverage") == "headquarters")
            ):
                ctx.recorder.set_intent("forbidden")
                await ctx.recorder.event(
                    "step", "scope_check", "forbidden", 0, {"code": "coverage"}
                )
                return self._forbid(
                    runtime, f"当前账号只能查看{region}的数据，不能查看总部汇总数据"
                )
            parsed = ParsedIntent.model_validate(raw)
        except (ValueError, RecursionError) as exc:
            detail = "输出不是合法 JSON"
            if isinstance(exc, ValidationError):
                detail = "；".join(
                    f"{'.'.join(map(str, e['loc']))}：{e['msg']}" for e in exc.errors()[:5]
                )
            await ctx.recorder.event("step", "validate_intent", "invalid", 0, {"message": detail})
            return await self._retry_checked(
                runtime, raw.get("query") if isinstance(raw, dict) else None, detail
            )

        ctx.recorder.set_intent(parsed.intent)
        match parsed.intent:
            case "unsupported" | "forbidden":
                ctx.recorder.set_intent("unsupported")
                message = safe_text(parsed.message, UNSUPPORTED)
                return self._reject(runtime, "rejected", message, message)
            case "clarify":
                if ctx.chosen:
                    return self._retry(runtime, "用户已选定指标，不能再次澄清")
                return await self._ask_back(runtime, parsed)
            case "template":
                assert parsed.template is not None
                try:
                    spec = render_template(self._catalog, parsed.template.key, parsed.template.args)
                except QueryError as exc:
                    await ctx.recorder.event(
                        "step", "render_template", "invalid", 0, {"code": exc.code}
                    )
                    known = self._catalog.templates.get(parsed.template.key)
                    shape = {**known.query, **parsed.template.args} if known else None
                    if shape and "dimension" in parsed.template.args:
                        shape["dimensions"] = [parsed.template.args["dimension"]]
                    return await self._retry_checked(runtime, shape, exc.message)
                ctx.query = spec.model_dump(mode="json", exclude_none=True)
            case "attribution":
                assert parsed.query is not None
                if self._attributor is None:
                    return self._reject(runtime, "rejected", UNSUPPORTED, "归因未启用")
                if ctx.chosen:
                    return self._retry(runtime, "用户已选定指标，请输出 intent 为 query 的结果")
                ctx.query = parsed.query
                if parsed.follow_up and ctx.previous:
                    ctx.query = merge_query(ctx.previous, parsed.query)
                return "attribute"
            case "query":
                assert parsed.query is not None
                ctx.query = parsed.query
                if parsed.follow_up and ctx.previous:
                    ctx.query = merge_query(ctx.previous, parsed.query)
        if ctx.chosen:
            # 恢复后只能查询用户选定的指标。
            ctx.query = fill(self._catalog, ctx.query, ctx.chosen)
        return "execute"

    async def _execute(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        ctx = runtime.context
        try:
            ctx.query_id, ctx.result = await recorded_query(
                self._queries, ctx.recorder, ctx.identity, ctx.query
            )
        except ScopeError as exc:
            return self._forbid(runtime, exc.message)
        except QueryError as exc:
            return await self._retry_checked(runtime, ctx.query, exc.message)

        result = ctx.result
        saved = result.plan.spec.model_dump(mode="json", exclude_none=True)
        if ctx.identity.region_name:
            # 本区域由权限自动限定，追问时不必带着。
            saved["filters"] = [f for f in saved["filters"] if f["dimension"] != REGION]
        ctx.last_query = saved

        notices = coverage_notices(result, ctx.data_start)
        if notices:
            ctx.block(
                "notice",
                "数据覆盖提示",
                "\n".join(notices),
                code="before_data_start",
                dataStart=ctx.data_start,
            )
        summary = f"共 {len(result.rows)} 行" + ("，结果已截断" if result.truncated else "")
        ctx.block(
            "table",
            "查询结果",
            summary,
            **table(self._catalog, result),
            chart=chart(self._catalog, result),
        )
        text, detail = basis(self._catalog, result)
        ctx.block("evidence", "口径说明", text, **detail)
        return "conclude"

    async def _conclude(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        ctx, result = runtime.context, runtime.context.result
        assert result is not None
        if not result.rows:
            ctx.block("conclusion", "结论", "所选条件下没有数据。", verified=True)
            return END
        facts = build_facts(self._catalog, result, ctx.data_start)
        chosen = default_picks(facts, result)
        source = "default"
        if needs_choice(facts, result):
            system, user = conclude_prompt(facts, state["question"])
            text = await self._chat(
                ctx, "pick_facts", [ChatMessage("system", system), ChatMessage("user", user)]
            )
            try:
                reply = load_json(text)
            except (ValueError, RecursionError):
                reply = None
            picked = pick(facts, reply.get("facts") if isinstance(reply, dict) else None)
            if picked:
                chosen, source = picked, "model"
            else:
                source = "fallback"
        async with ctx.recorder.step(
            "step", "check_numbers", source=source, facts=[f.id for f in chosen]
        ) as step:
            try:
                caution = bool(coverage_notices(result, ctx.data_start))
                conclusion = compose(self._catalog, result, chosen, caution, ctx.data_start)
            except CheckError as exc:
                step.status = "invalid"
                step.detail["message"] = str(exc)
                ctx.settle("invalid", str(exc))
                ctx.block(
                    "error",
                    "结论未通过校验",
                    f"{exc}，已隐藏结论。请直接查看查询结果。",
                    code="check_failed",
                )
                return END
        ctx.block(
            "conclusion",
            "结论",
            conclusion,
            verified=True,
            suggestions=suggestions(self._catalog, result),
        )
        return END

    async def _attribute(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        """校验归因条件，先推送口径和基期，再拆解。"""

        ctx, attributor = runtime.context, self._attributor
        assert attributor is not None
        try:
            request = parse_request(self._catalog, ctx.query, ctx.identity, ctx.today)
            data = await attributor.open(ctx.identity, ctx.recorder, request)
        except ScopeError as exc:
            await ctx.recorder.event("step", "scope_check", "forbidden", 0, {"code": exc.code})
            return self._forbid(runtime, exc.message)
        except UnsupportedError as exc:
            return self._reject(runtime, "rejected", str(exc), str(exc))
        except QueryError as exc:
            await ctx.recorder.event(
                "step", "validate_intent", "invalid", 0, {"code": exc.code, "message": exc.message}
            )
            if ctx.launched:
                return self._reject(runtime, "rejected", exc.message, exc.message)
            return await self._retry_checked(runtime, ctx.query, exc.message)

        # 归因使用自己的时间和成本上限。
        ctx.extend(attributor.limits.timeout)
        text, detail = attributor.basis(data, ctx.today)
        ctx.block("evidence", "口径与基期", text, **detail)
        runtime.stream_writer({"basis": {**ctx.blocks[-1], "turnId": ctx.turn_id}})
        ctx.dataset = data
        ctx.last_query = {**request.as_query(), "attribution": True}
        result = ctx.analysis = await attributor.decompose(data, ctx.recorder)
        ctx.query_id = data.source.used[0] if data.source.used else ""
        if result.breakdown is None:
            ctx.block(
                "table",
                "拆解结果",
                "数据不足",
                columns=[],
                rows=[],
                display=[],
                truncated=False,
                chart=None,
            )
        else:
            ctx.block(
                "table",
                "拆解结果",
                result.breakdown.method,
                **breakdown_table(self._catalog, result.breakdown),
            )
        return "investigate"

    async def _investigate(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        ctx, attributor = runtime.context, self._attributor
        assert attributor is not None and ctx.dataset is not None and ctx.analysis is not None
        budget = attributor.budget(ctx.cost, ctx.deadline)
        finding = await attributor.explain(
            ctx.dataset, ctx.analysis, ctx.recorder, budget, state["question"]
        )
        ctx.cost = budget.cost
        await ctx.recorder.event(
            "step",
            "attribution_result",
            "ok",
            0,
            {"status": finding.status, "cause": finding.cause},
        )
        if finding.status == "invalid":
            ctx.settle("invalid", finding.detail.get("failure"))
            ctx.block(
                "error",
                "复核未通过",
                finding.text,
                code="check_failed",
                attribution=finding.detail,
            )
            return END
        title = {"ok": "归因结论", "unknown": "原因未确认", "insufficient": "数据不足"}[
            finding.status
        ]
        ctx.block(
            "conclusion",
            title,
            finding.text,
            verified=True,
            suggestions=[],
            attribution=finding.detail,
        )
        return END
