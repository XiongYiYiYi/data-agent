"""问答流程：召回 → 解析 → 查询（失败时修正）→ 结论与数字校验。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal, NotRequired, TypedDict

from ag_ui.core import (
    CustomEvent,
    RunAgentInput,
    RunFinishedEvent,
    RunStartedEvent,
    StepFinishedEvent,
    StepStartedEvent,
)
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import ValidationError

from app.agent.prompts import conclude_prompt, parse_prompt, repair_prompt
from app.agent.recorded_query import recorded_query
from app.agent.runner import CONTENT_BLOCK_EVENT
from app.core.content import ContentBlock, ContentKind
from app.core.model import ChatMessage, ChatModel, ModelError
from app.modules.analysis.intent import ParsedIntent, load_json, merge_query
from app.modules.identity.catalog import Identity
from app.modules.report.answer import (
    CheckError,
    basis,
    coverage_notices,
    render_conclusion,
    safe_text,
    table,
)
from app.modules.retrieval.recall import Recall, Retriever
from app.modules.runtime.runlog import RunLog, RunRecorder, clean_text, to_json
from app.modules.runtime.service import RuntimeService
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import REGION, TIME, load_catalog
from app.modules.semantic.guard import check_question_scope, check_raw_scope
from app.modules.semantic.query import QueryError, ScopeError
from app.modules.semantic.service import QueryResult
from app.modules.semantic.templates import render_template

logger = logging.getLogger(__name__)

MAX_REPAIRS = 2
UNSUPPORTED = "这个问题超出了当前支持的指标和维度范围，暂时无法回答。"
UNPARSED = "没能把这个问题转换成可执行的查询，请换个说法或调整条件后再试。"
CLARIFY = "还不能确定你想看哪个指标，请补充后重新提问。"


@dataclass(frozen=True)
class Limits:
    """单次执行的上限。"""

    max_steps: int = 12
    timeout: float = 45.0
    max_cost: Decimal = Decimal("0.1")


class LimitError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AskState(TypedDict):
    """图状态只放问题和路由，身份、日志句柄和中间结果都在运行上下文里。"""

    question: str
    next: NotRequired[str]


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

    def spend_step(self) -> None:
        self.steps += 1
        if self.steps > self.limits.max_steps:
            raise LimitError("max_steps", "本次分析的步骤过多，已停止。请简化问题后重试。")

    def block(self, kind: ContentKind, title: str, body: str, **extra: Any) -> dict[str, Any]:
        extra = {"runId": self.recorder.run_id, **extra}
        if self.query_id:
            extra["queryId"] = self.query_id
        block = ContentBlock(
            id=f"{self.turn_id}:{kind}", kind=kind, title=title, body=body, extra=to_json(extra)
        )
        return {"block": block.model_dump(by_alias=True)}


Node = Callable[[AskState, Runtime[AskContext]], Awaitable[str]]


class AskAgent:
    def __init__(
        self,
        model: ChatModel,
        queries: ScopedQueries,
        runtime: RuntimeService,
        run_log: RunLog,
        limits: Limits | None = None,
    ) -> None:
        self._model = model
        self._queries = queries
        self._runtime = runtime
        self.run_log = run_log
        self._limits = limits or Limits()
        self._catalog = load_catalog()
        self._retriever = Retriever(self._catalog)
        self._graph = self._build()

    def _build(self) -> Any:
        nodes: dict[str, Node] = {
            "recall": self._recall,
            "parse": self._parse,
            "execute": self._execute,
            "repair": self._repair,
            "conclude": self._conclude,
        }
        builder = StateGraph(AskState, context_schema=AskContext)
        for name, node in nodes.items():
            builder.add_node(name, self._wrap(name, node))
            builder.add_conditional_edges(name, lambda s: s["next"], [*nodes, END])
        builder.add_edge(START, "recall")
        return builder.compile()

    @staticmethod
    def _wrap(name: str, node: Node) -> Callable[..., Awaitable[dict[str, str]]]:
        async def run(state: AskState, runtime: Runtime[AskContext]) -> dict[str, str]:
            ctx = runtime.context
            ctx.spend_step()
            runtime.stream_writer({"start": name})
            async with ctx.recorder.step("step", name) as step:
                # 在节点内限时，不打断调用方落库。
                async with asyncio.timeout(ctx.deadline - time.monotonic()):
                    target = await node(state, runtime)
                step.detail["next"] = "end" if target == END else target
            runtime.stream_writer({"end": name})
            return {"next": target}

        return run

    async def stream(
        self, payload: RunAgentInput, identity: Identity, recorder: RunRecorder, question: str
    ) -> AsyncIterator[Any]:
        """产出 AG-UI 事件。内容块由调用方落库后再推送。"""

        ctx = AskContext(
            identity,
            recorder,
            payload.thread_id,
            str(payload.messages[-1].id),
            self._limits,
            deadline=time.monotonic() + self._limits.timeout,
        )
        yield RunStartedEvent(thread_id=payload.thread_id, run_id=payload.run_id)
        failure: tuple[str, str] | None = None
        try:
            events = self._graph.astream(
                {"question": question},
                {"recursion_limit": self._limits.max_steps + 5},
                context=ctx,
                stream_mode="custom",
            )
            async with aclosing(events):
                async for event in events:
                    if "start" in event:
                        yield StepStartedEvent(step_name=event["start"])
                    elif "end" in event:
                        yield StepFinishedEvent(step_name=event["end"])
                    else:
                        yield CustomEvent(name=CONTENT_BLOCK_EVENT, value=event["block"])
        except LimitError as exc:
            failure = (exc.code, exc.message)
        except TimeoutError:
            failure = ("timeout", "本次分析超时，已停止。请稍后重试。")
        except ModelError as exc:
            logger.warning("模型调用失败：%s", exc)
            failure = ("model_error", "模型服务暂时不可用，请稍后重试。")
        if failure:
            code, message = failure
            await recorder.event("step", "abort", "error", 0, {"code": code})
            recorder.set_outcome("failed", code)
            block = ctx.block("error", "执行出错", message, code=code)["block"]
            yield CustomEvent(name=CONTENT_BLOCK_EVENT, value=block)
        yield RunFinishedEvent(thread_id=payload.thread_id, run_id=payload.run_id)

    async def _chat(self, ctx: AskContext, name: str, messages: list[ChatMessage]) -> str:
        if ctx.cost >= ctx.limits.max_cost:
            raise LimitError("max_cost", "本次分析的费用已达上限，已停止。请简化问题后重试。")
        async with ctx.recorder.step("model", name, model=self._model.name) as step:
            reply = await self._model.chat(messages)
            ctx.cost += reply.cost
            ctx.recorder.add_usage(reply.tokens, reply.cost)
            step.detail |= {
                "input_tokens": reply.input_tokens,
                "cached_tokens": reply.cached_tokens,
                "output_tokens": reply.output_tokens,
                "cost": reply.cost,
                "attempts": reply.attempts,
            }
        return reply.text

    def _reject(
        self,
        runtime: Runtime[AskContext],
        status: Literal["rejected", "forbidden"],
        message: str,
        reason: str,
    ) -> str:
        ctx = runtime.context
        ctx.recorder.set_outcome(status, reason[:500])
        title = "无权查看" if status == "forbidden" else "暂时无法回答"
        runtime.stream_writer(ctx.block("rejection", title, message, status=status))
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
        hit = ctx.recall.direct
        if hit:
            ctx.recorder.set_intent("template")
            spec = render_template(self._catalog, hit.key, hit.args)
            ctx.query = spec.model_dump(mode="json", exclude_none=True)
            return "execute"

        ctx.previous = await self._runtime.last_query(ctx.thread_id, who.id, who.scope)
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
            ctx.previous,
        )
        ctx.messages = [ChatMessage("system", prompt), ChatMessage("user", question)]
        return "parse"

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
                options = [
                    {"key": k, "name": self._catalog.metrics[k].name}
                    for k in dict.fromkeys(parsed.options)
                    if k in self._catalog.metrics
                ]
                message = safe_text(parsed.message, CLARIFY)
                ctx.recorder.set_outcome("rejected", f"需要澄清：{message}")
                runtime.stream_writer(
                    ctx.block("clarification", "需要补充信息", message, options=options)
                )
                return END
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
            case "query":
                assert parsed.query is not None
                ctx.query = parsed.query
                if parsed.follow_up and ctx.previous:
                    ctx.query = merge_query(ctx.previous, parsed.query)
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
        await self._runtime.save_last_query(ctx.thread_id, saved)

        notices = coverage_notices(result, ctx.data_start)
        if notices:
            runtime.stream_writer(
                ctx.block(
                    "notice",
                    "数据覆盖提示",
                    "\n".join(notices),
                    code="before_data_start",
                    dataStart=ctx.data_start,
                )
            )
        summary = f"共 {len(result.rows)} 行" + ("，结果已截断" if result.truncated else "")
        runtime.stream_writer(
            ctx.block("table", "查询结果", summary, **table(self._catalog, result))
        )
        text, detail = basis(self._catalog, result)
        runtime.stream_writer(ctx.block("evidence", "口径说明", text, **detail))
        return "conclude"

    async def _conclude(self, state: AskState, runtime: Runtime[AskContext]) -> str:
        ctx, result = runtime.context, runtime.context.result
        assert result is not None
        if not result.rows:
            runtime.stream_writer(
                ctx.block("conclusion", "结论", "所选条件下没有数据。", verified=True)
            )
            return END
        system, user = conclude_prompt(
            self._catalog, result, state["question"], bool(coverage_notices(result, ctx.data_start))
        )
        text = await self._chat(
            ctx, "write_conclusion", [ChatMessage("system", system), ChatMessage("user", user)]
        )
        async with ctx.recorder.step("step", "check_numbers") as step:
            try:
                try:
                    draft = load_json(text)
                except (ValueError, RecursionError):
                    draft = None
                body = draft.get("text") if isinstance(draft, dict) else None
                if not isinstance(body, str):
                    raise CheckError("结论格式不正确")
                conclusion = render_conclusion(self._catalog, result, body)
            except CheckError as exc:
                step.status = "invalid"
                step.detail["message"] = str(exc)
                ctx.recorder.set_outcome("invalid", str(exc))
                runtime.stream_writer(
                    ctx.block(
                        "error",
                        "结论未通过校验",
                        f"{exc}，已隐藏结论。请直接查看查询结果。",
                        code="check_failed",
                    )
                )
                return END
        runtime.stream_writer(ctx.block("conclusion", "结论", conclusion, verified=True))
        return END
