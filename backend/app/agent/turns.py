"""一轮运行的编排：归属校验、会话锁、执行日志、后台执行和停机等待。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from ag_ui.core import (
    CustomEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    StepFinishedEvent,
    StepStartedEvent,
    UserMessage,
)

from app.agent.ask import STEP_NAMES, AskAgent, Resume, StopSignal, TurnError
from app.agent.runner import RUN_ERROR_MESSAGE, stream_events
from app.core.clock import Clock
from app.core.content import ContentBlock
from app.modules.feedback.cases import AUTO_SOURCES
from app.modules.feedback.service import FeedbackService
from app.modules.identity.catalog import Identity
from app.modules.runtime.activity import ThreadActivity, ThreadPage, list_threads, thread_runs
from app.modules.runtime.runlog import EndStatus, Reader, RunLog, RunRecorder, elapsed_ms
from app.modules.runtime.service import (
    DuplicateMessageError,
    PendingInterrupt,
    RuntimeService,
    ThreadAccessError,
    ThreadBusyError,
    ThreadInterrupt,
    ThreadSnapshot,
    TooManyRunsError,
)

logger = logging.getLogger(__name__)

# 停机时等待进行中运行的秒数，超时后取消。
SHUTDOWN_GRACE = 50.0
# 停止请求最多等待收尾的秒数。
STOP_WAIT = 10.0
# 问答流程的提示词版本前缀，用来和验证流程的会话区分。
ASK_PROMPTS = "ask-"


def _final_status(terminal: Any, payload: RunAgentInput) -> EndStatus:
    if not isinstance(terminal, RunFinishedEvent):
        return "failed"
    if isinstance(terminal.outcome, RunFinishedInterruptOutcome):
        return "interrupted"
    if any(entry.status == "cancelled" for entry in payload.resume or []):
        return "cancelled"
    return "succeeded"


def _question(payload: RunAgentInput) -> tuple[str, str]:
    message = payload.messages[-1] if payload.messages else None
    if not isinstance(message, UserMessage) or not isinstance(message.content, str):
        raise TurnError(422, "缺少用户消息")
    return message.id, message.content


@dataclass
class _Active:
    """本进程里正在进行的一次问答。"""

    scope: str
    stop: StopSignal = field(default_factory=StopSignal)
    task: asyncio.Task[None] | None = None


class TurnRunner:
    """持有后台运行任务，客户端断开后运行仍会完成并落库。"""

    def __init__(
        self,
        runtime: RuntimeService,
        run_log: RunLog,
        clock: Clock,
        get_graph: Callable[[], Any],
        ask_agent: AskAgent | None = None,
        grace: float = SHUTDOWN_GRACE,
    ) -> None:
        self._runtime = runtime
        self._run_log = run_log
        self._clock = clock
        self._get_graph = get_graph
        self._ask = ask_agent
        self.grace = grace
        self._tasks: set[asyncio.Task[None]] = set()
        self._closing = False
        self._active: dict[str, _Active] = {}
        self.feedback = FeedbackService(run_log)

    @property
    def ask_enabled(self) -> bool:
        return self._ask is not None

    async def start_verify(self, payload: RunAgentInput, identity: Identity) -> AsyncIterator[Any]:
        graph = self._get_graph()
        return await self._launch(payload, identity, graph=graph)

    async def start_ask(self, payload: RunAgentInput, identity: Identity) -> AsyncIterator[Any]:
        if self._ask is None:
            raise TurnError(503, "问答服务未启用")
        if not payload.resume:
            _question(payload)
        return await self._launch(payload, identity, agent=self._ask.current())

    async def load_thread(self, thread_id: str, identity: Identity) -> ThreadSnapshot:
        """读取会话。上次执行失败且会话空闲时先对账，补写没落库的结果。"""

        async def read() -> ThreadSnapshot:
            return await self._runtime.load_thread(
                thread_id, identity.id, identity.scope, any_owner=identity.is_admin
            )

        snapshot = await read()
        last = snapshot.last_run
        if self._ask is None or snapshot.running or last is None or last.status != "failed":
            return snapshot
        try:
            await self._runtime.require_owner(thread_id, identity.id, identity.scope)
            async with self._runtime.run_lock(thread_id):
                await self._ask.reconcile(thread_id, identity)
        except (ThreadAccessError, ThreadBusyError, TooManyRunsError):
            return snapshot
        except Exception:
            logger.exception("读取会话时对账失败")
            return snapshot
        return await read()

    async def list_threads(self, identity: Identity, page: int, page_size: int) -> ThreadPage:
        reader = Reader(identity.id, identity.scope)
        return await list_threads(self._run_log, reader, ASK_PROMPTS, page, page_size)

    async def activity(self, identity: Identity, thread_id: str) -> ThreadActivity:
        """会话里每次执行的状态、步骤和评价。"""

        reader = Reader(identity.id, identity.scope, all_users=identity.is_admin)

        async def read() -> ThreadSnapshot:
            return await self._runtime.load_thread(
                thread_id, identity.id, identity.scope, any_owner=identity.is_admin
            )

        await read()
        runs = await thread_runs(self._run_log, reader, thread_id, STEP_NAMES)
        ratings = await self.feedback.for_thread(reader, thread_id)
        if any(run.status == "running" for run in runs):
            # 与会话接口保持一致：进程中途退出留下的记录视为失败。
            snapshot = await read()
            if not snapshot.running:
                runs = await thread_runs(self._run_log, reader, thread_id, STEP_NAMES)
                for run in runs:
                    if run.status == "running":
                        run.status = "failed"
        for run in runs:
            run.rating = ratings.get(run.run_id)
        return ThreadActivity(items=runs)

    async def stop(self, thread_id: str, identity: Identity) -> bool:
        """终止该会话正在进行的问答，并等它收尾。返回是否发出了停止请求。"""

        try:
            await self._runtime.require_owner(thread_id, identity.id, identity.scope)
        except ThreadAccessError as exc:
            raise TurnError(403, str(exc)) from exc
        active = self._active.get(thread_id)
        if active is None:
            return False
        if identity.scope not in ("all", active.scope):
            raise TurnError(403, "无权停止该执行")
        active.stop.request()
        # 还在准备阶段时只记下请求，图一开始运行就停止。
        if active.task is not None:
            await asyncio.wait({active.task}, timeout=STOP_WAIT)
        return True

    async def drain(self) -> None:
        """停止接收新运行，等待进行中的运行结束，超时的取消并等它收尾。"""

        self._closing = True
        if not self._tasks:
            return
        _, late = await asyncio.wait(set(self._tasks), timeout=self.grace)
        for task in late:
            task.cancel()
        if late:
            await asyncio.gather(*late, return_exceptions=True)

    async def _add_message(self, payload: RunAgentInput) -> tuple[str, str]:
        turn_id, text = _question(payload)
        await self._runtime.add_user_message(payload.thread_id, turn_id, text, self._clock.now())
        return turn_id, text

    async def _prepare_verify(self, payload: RunAgentInput) -> str:
        stored = await self._runtime.stored_interrupt(payload.thread_id)
        if payload.resume:
            if stored is None:
                raise TurnError(409, "当前没有待恢复的中断")
            pending = stored.interrupt
            answered = [entry.interrupt_id for entry in payload.resume]
            expected = {item.id for item in pending.interrupts}
            if (
                stored.internal is not None
                or len(answered) != len(expected)
                or set(answered) != expected
            ):
                raise TurnError(409, "恢复内容与待处理中断不匹配")
            return pending.turn_id
        if stored is not None:
            raise TurnError(409, "请先处理待确认的中断")
        turn_id, _ = await self._add_message(payload)
        return turn_id

    async def _launch(
        self,
        payload: RunAgentInput,
        identity: Identity,
        graph: Any = None,
        agent: AskAgent | None = None,
    ) -> AsyncIterator[Any]:
        if self._closing:
            raise TurnError(503, "服务正在停止，请稍后重试")
        thread = payload.thread_id
        stack = AsyncExitStack()
        active = _Active(identity.scope)
        try:
            if payload.resume:
                await self._runtime.require_owner(thread, identity.id, identity.scope)
                payload = payload.model_copy(update={"messages": []})
            else:
                await self._runtime.ensure_thread(
                    thread, identity.id, identity.scope, self._clock.now()
                )
            await stack.enter_async_context(self._runtime.run_lock(thread))
            if agent is not None:
                # 拿到锁就登记，释放锁时注销，准备阶段的停止请求也不会丢。
                self._active[thread] = active
                stack.callback(self._active.pop, thread, None)
            who = (identity.id, identity.scope, payload.run_id)
            if agent is None:
                turn_id = await self._prepare_verify(payload)
                recorder = await self._run_log.start(thread, turn_id, *who)
                events = self._persist(stream_events(graph, payload), thread, turn_id)
            else:
                stored = await agent.reconcile(thread, identity)
                resume: Resume | None = None
                question = ""
                if payload.resume:
                    resume = await agent.prepare_resume(payload, identity, stored)
                    turn_id = resume.stored.interrupt.turn_id
                elif stored is not None:
                    raise TurnError(409, "请先处理待确认的中断")
                else:
                    turn_id, question = await self._add_message(payload)
                recorder = await agent.run_log.start(thread, turn_id, *who)
                if recorder is None:
                    # 查询结果必须挂在执行记录下，登记失败就不执行，中断保持不变。
                    if resume is None:
                        await self._runtime.drop_message(thread, turn_id)
                    raise TurnError(503, "服务暂时不可用，请稍后重试")
                events = agent.stream(
                    payload, identity, recorder, turn_id, question.strip(), resume, active.stop
                )
        except ThreadAccessError as exc:
            await stack.aclose()
            raise TurnError(403, str(exc)) from exc
        except (ThreadBusyError, DuplicateMessageError) as exc:
            await stack.aclose()
            raise TurnError(409, str(exc)) from exc
        except TooManyRunsError as exc:
            await stack.aclose()
            raise TurnError(429, str(exc)) from exc
        except BaseException:
            await stack.aclose()
            raise

        queue: asyncio.Queue[Any] = asyncio.Queue()
        task = asyncio.create_task(
            self._execute(events, payload, stack, queue, recorder, agent is None)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        active.task = task

        async def stream() -> AsyncIterator[Any]:
            while (event := await queue.get()) is not None:
                yield event

        return stream()

    async def _persist(
        self, events: AsyncIterator[Any], thread_id: str, turn_id: str
    ) -> AsyncIterator[Any]:
        """验证流程逐个事件落库。只有成功结束才清除中断。"""

        async for event in events:
            if isinstance(event, CustomEvent):
                block = ContentBlock.model_validate(event.value)
                stored = await self._runtime.save_block(
                    thread_id, turn_id, block, self._clock.now()
                )
                yield CustomEvent(name=event.name, value=stored.model_dump(by_alias=True))
                continue
            if isinstance(event, RunFinishedEvent):
                if isinstance(event.outcome, RunFinishedInterruptOutcome):
                    interrupts = [
                        PendingInterrupt(
                            id=item.id,
                            reason=item.reason,
                            message=item.message,
                            response_schema=item.response_schema,
                        )
                        for item in event.outcome.interrupts
                    ]
                    await self._runtime.save_interrupt(
                        thread_id,
                        ThreadInterrupt(turn_id=turn_id, interrupts=interrupts),
                        self._clock.now(),
                    )
                else:
                    await self._runtime.clear_interrupt(thread_id)
            yield event

    async def _execute(
        self,
        events: AsyncIterator[Any],
        payload: RunAgentInput,
        stack: AsyncExitStack,
        queue: asyncio.Queue[Any],
        recorder: RunRecorder | None,
        record_steps: bool,
    ) -> None:
        terminal: Any = None
        steps: dict[str, float] = {}
        try:
            async for event in events:
                if recorder and record_steps and isinstance(event, StepStartedEvent):
                    steps[event.step_name] = time.monotonic()
                elif recorder and isinstance(event, StepFinishedEvent):
                    if event.step_name in steps:
                        spent = elapsed_ms(steps.pop(event.step_name))
                        await recorder.event("step", event.step_name, "ok", spent)
                if isinstance(event, RunFinishedEvent | RunErrorEvent):
                    terminal = event
                else:
                    queue.put_nowait(event)
        except Exception:
            logger.exception("运行处理失败")
            terminal = RunErrorEvent(message=RUN_ERROR_MESSAGE)
        finally:
            # 先写完日志、释放锁，再推送结束事件，客户端收到后可以立刻发起下一次请求。
            try:
                try:
                    if recorder:
                        status = _final_status(terminal, payload)
                        for name, started in steps.items():
                            outcome = "error" if status == "failed" else "ok"
                            await recorder.event("step", name, outcome, elapsed_ms(started))
                        await recorder.finish(status)
                        current = asyncio.current_task()
                        if (
                            not record_steps
                            and recorder.final in AUTO_SOURCES
                            and not (current and current.cancelling())
                        ):
                            await self.feedback.cases.collect(recorder.run_id)
                finally:
                    await stack.aclose()
            finally:
                if terminal is not None:
                    queue.put_nowait(terminal)
                queue.put_nowait(None)
