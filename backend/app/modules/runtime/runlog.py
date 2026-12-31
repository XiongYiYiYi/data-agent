"""执行日志的写入和按权限读取。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock
from app.core.content import ApiModel
from app.modules.runtime.models import (
    MessageRecord,
    QueryResultRecord,
    RunEventRecord,
    RunRecord,
    ThreadRecord,
)
from app.modules.runtime.service import ThreadAccessError

logger = logging.getLogger(__name__)

RunStatus = Literal[
    "running",
    "succeeded",
    "interrupted",
    "rejected",
    "forbidden",
    "invalid",
    "failed",
    "cancelled",
]
FinalStatus = Literal[
    "succeeded", "interrupted", "rejected", "forbidden", "invalid", "failed", "cancelled"
]
EventKind = Literal["step", "model", "tool", "query"]
EventStatus = Literal["ok", "invalid", "forbidden", "error"]
# 拒答和无权限只能经 set_outcome 带原因声明。
EndStatus = Literal["succeeded", "interrupted", "invalid", "failed", "cancelled"]
MAX_PAGE_SIZE = 100
WRITE_TIMEOUT = 2.0


def clean_text(value: str) -> str:
    # PostgreSQL 不接受 NUL 和孤立代理字符。
    return value.replace("\x00", "\ufffd").encode("utf-8", "replace").decode()


def to_json(value: Any) -> Any:
    """转成可存入 JSONB 的值。Decimal 存为字符串以保留精度。"""

    match value:
        case None | bool() | int():
            return value
        case float():
            return value if value == value and abs(value) != float("inf") else None
        case str():
            return clean_text(value)
        case Decimal():
            return str(value)
        case date():
            return value.isoformat()
        case dict():
            return {clean_text(str(k)): to_json(v) for k, v in value.items()}
        case list() | tuple():
            return [to_json(v) for v in value]
    return clean_text(str(value))


def elapsed_ms(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


@dataclass(frozen=True)
class Versions:
    code: str
    prompt: str
    model: str


@dataclass(frozen=True)
class Reader:
    """读取日志的人。all_users 只给管理员。"""

    user_id: str
    scope: str
    all_users: bool = False

    def conditions(self) -> list[Any]:
        found: list[Any] = []
        if not self.all_users:
            found.append(RunRecord.user_id == self.user_id)
        if self.scope != "all":
            found.append(RunRecord.scope == self.scope)
        return found


class RunSummary(ApiModel):
    run_id: str
    client_run_id: str | None
    thread_id: str
    turn_id: str
    user_id: str
    scope: str
    question: str
    intent: str | None
    status: RunStatus
    reject_reason: str | None
    started_at: datetime
    duration_ms: int | None
    tokens: int
    cost: Decimal
    code_version: str
    prompt_version: str
    model: str


class RunPage(ApiModel):
    items: list[RunSummary]
    total: int
    page: int
    page_size: int


class RunEvent(ApiModel):
    step_no: int
    kind: EventKind
    name: str
    status: EventStatus
    duration_ms: int
    detail: dict[str, Any]


class StoredQuery(ApiModel):
    query_id: str
    run_id: str
    scope: str
    query_spec: dict[str, Any]
    sql_text: str
    result: dict[str, Any]
    data_as_of: date
    semantic_version: str
    created_at: datetime


class RunDetail(RunSummary):
    config_version: str | None = None
    events: list[RunEvent]
    queries: list[StoredQuery]


@dataclass
class Step:
    status: EventStatus = "ok"
    detail: dict[str, Any] = field(default_factory=dict)


class RunRecorder:
    """一次执行的写入句柄。日志写失败只记错误，不打断执行；查询结果除外。"""

    def __init__(self, log: "RunLog", run_id: str, user_id: str, scope: str) -> None:
        self._log = log
        self.run_id = run_id
        self.user_id = user_id
        self.scope = scope
        self._start = time.monotonic()
        self._steps = 0
        self._tokens = 0
        self._cost = Decimal(0)
        self._intent: str | None = None
        self._outcome: tuple[FinalStatus, str | None] | None = None
        self.final: FinalStatus | None = None
        # 本次执行使用的发布版本，未发布过增量配置时为空。
        self.config_version: str | None = None
        # 本次执行已记录的步骤，供交付时整理分析过程。
        self.trail: list[tuple[str, str, str, int, dict[str, Any]]] = []

    def set_intent(self, intent: str) -> None:
        self._intent = clean_text(intent)[:64]

    def add_usage(self, tokens: int, cost: Decimal) -> None:
        if tokens < 0 or cost < 0:
            raise ValueError("用量不能为负")
        self._tokens += tokens
        self._cost += cost

    def set_outcome(self, status: FinalStatus, reason: str | None = None) -> None:
        """由执行过程声明业务结果，例如拒答。"""

        if status in ("rejected", "forbidden") and not reason:
            raise ValueError("拒答和无权限必须写明原因")
        self._outcome = (status, reason)

    async def event(
        self,
        kind: EventKind,
        name: str,
        status: EventStatus,
        duration_ms: int,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self._steps += 1
        self.trail.append((kind, name, status, duration_ms, dict(detail or {})))
        record = RunEventRecord(
            run_id=self.run_id,
            step_no=self._steps,
            scope=self.scope,
            kind=kind,
            name=clean_text(name)[:128],
            status=status,
            duration_ms=duration_ms,
            detail=to_json(detail or {}),
        )
        try:
            async with asyncio.timeout(WRITE_TIMEOUT), self._log.sessions() as session:
                session.add(record)
                await session.commit()
        except Exception:
            logger.exception("写入执行步骤失败：%s", self.run_id)

    @asynccontextmanager
    async def step(self, kind: EventKind, name: str, **detail: Any) -> AsyncIterator[Step]:
        step = Step(detail=detail)
        start = time.monotonic()
        try:
            yield step
        except BaseException as exc:
            # 超时取消也算失败。只记异常类型，异常文本可能带内部信息。
            step.status = "error"
            step.detail["error"] = type(exc).__name__
            raise
        finally:
            await self.event(kind, name, step.status, elapsed_ms(start), step.detail)

    async def save_query(
        self,
        query_spec: dict[str, Any],
        sql_text: str,
        result: dict[str, Any],
        data_as_of: date,
        semantic_version: str,
    ) -> str:
        """保存查询结果并返回编号。失败时抛出，调用方不能交付未落库的结果。"""

        query_id = uuid4().hex
        async with self._log.sessions() as session:
            session.add(
                QueryResultRecord(
                    query_id=query_id,
                    run_id=self.run_id,
                    scope=self.scope,
                    query_spec=to_json(query_spec),
                    sql_text=sql_text,
                    result=to_json(result),
                    data_as_of=data_as_of,
                    semantic_version=semantic_version,
                    created_at=self._log.clock.now(),
                )
            )
            await session.commit()
        return query_id

    async def finish(self, status: EndStatus) -> None:
        """结束执行。执行出错时以出错为准，否则采用已声明的业务结果。"""

        final: FinalStatus = status
        reason = None
        if self._outcome and status != "failed":
            final, reason = self._outcome
        elif self._outcome and self._outcome[0] == "failed":
            # 保留失败代码，页面刷新后仍能提示原因。
            reason = self._outcome[1]
        self.final = final
        try:
            async with asyncio.timeout(WRITE_TIMEOUT), self._log.sessions() as session:
                await session.execute(
                    update(RunRecord)
                    .where(RunRecord.run_id == self.run_id, RunRecord.status == "running")
                    .values(
                        status=final,
                        reject_reason=clean_text(reason) if reason else None,
                        intent=self._intent,
                        duration_ms=elapsed_ms(self._start),
                        tokens=self._tokens,
                        cost=self._cost,
                        config_version=self.config_version,
                    )
                )
                await session.commit()
        except Exception:
            logger.exception("结束执行记录失败：%s", self.run_id)


class TrialRecorder(RunRecorder):
    """试跑用的记录，只留在内存里。"""

    def __init__(self, log: "RunLog", user_id: str, scope: str) -> None:
        super().__init__(log, "trial", user_id, scope)
        self.queries: list[dict[str, Any]] = []

    @property
    def intent(self) -> str | None:
        return self._intent

    async def event(
        self,
        kind: EventKind,
        name: str,
        status: EventStatus,
        duration_ms: int,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.trail.append((kind, name, status, duration_ms, dict(detail or {})))

    async def save_query(
        self,
        query_spec: dict[str, Any],
        sql_text: str,
        result: dict[str, Any],
        data_as_of: date,
        semantic_version: str,
    ) -> str:
        self.queries.append(to_json(query_spec))
        return "trial"


def _summary(run: RunRecord, question: str) -> dict[str, Any]:
    values = {c: getattr(run, c) for c in RunSummary.model_fields if c != "question"}
    return {**values, "question": question}


def _runs_with_question():
    return select(RunRecord, MessageRecord.content).join(
        MessageRecord,
        (MessageRecord.thread_id == RunRecord.thread_id)
        & (MessageRecord.message_id == RunRecord.turn_id),
    )


class RunLog:
    """clock 用真实时间，便于按发生时间排查。"""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], clock: Clock, versions: Versions
    ) -> None:
        self.sessions = sessions
        self.clock = clock
        self.versions = versions

    async def start(
        self,
        thread_id: str,
        turn_id: str,
        user_id: str,
        scope: str,
        client_run_id: str | None = None,
    ) -> RunRecorder | None:
        """登记一次执行。调用方须持有该会话的运行锁。登记失败返回 None。"""

        run_id = uuid4().hex
        try:
            async with asyncio.timeout(WRITE_TIMEOUT), self.sessions() as session:
                thread = await session.get(ThreadRecord, thread_id)
                if thread is None or thread.owner_id != user_id:
                    raise ThreadAccessError("无权访问该会话")
                # 持锁时仍在运行的旧记录，是进程异常退出留下的。
                await session.execute(
                    update(RunRecord)
                    .where(RunRecord.thread_id == thread_id, RunRecord.status == "running")
                    .values(status="failed")
                )
                session.add(
                    RunRecord(
                        run_id=run_id,
                        client_run_id=client_run_id,
                        thread_id=thread_id,
                        turn_id=turn_id,
                        user_id=user_id,
                        scope=scope,
                        status="running",
                        started_at=self.clock.now(),
                        tokens=0,
                        cost=Decimal(0),
                        code_version=self.versions.code,
                        prompt_version=self.versions.prompt,
                        model=self.versions.model,
                    )
                )
                await session.commit()
        except ThreadAccessError:
            raise
        except Exception:
            logger.exception("登记执行记录失败")
            return None
        return RunRecorder(self, run_id, user_id, scope)

    async def list_runs(
        self,
        reader: Reader,
        page: int = 1,
        page_size: int = 20,
        status: RunStatus | None = None,
        thread_id: str | None = None,
        client_run_id: str | None = None,
        prompt_prefix: str | None = None,
    ) -> RunPage:
        page_size = max(1, min(page_size, MAX_PAGE_SIZE))
        where = reader.conditions()
        if status:
            where.append(RunRecord.status == status)
        if thread_id:
            where.append(RunRecord.thread_id == thread_id)
        if client_run_id:
            where.append(RunRecord.client_run_id == client_run_id)
        if prompt_prefix:
            where.append(RunRecord.prompt_version.startswith(prompt_prefix))
        async with self.sessions() as session:
            total = await session.scalar(select(func.count()).select_from(RunRecord).where(*where))
            rows = await session.execute(
                _runs_with_question()
                .where(*where)
                .order_by(RunRecord.started_at.desc(), RunRecord.run_id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            items = [RunSummary.model_validate(_summary(r, q)) for r, q in rows]
        return RunPage(items=items, total=total or 0, page=page, page_size=page_size)

    async def get_run(self, reader: Reader, run_id: str) -> RunDetail:
        async with self.sessions() as session:
            row = (
                await session.execute(
                    _runs_with_question().where(RunRecord.run_id == run_id, *reader.conditions())
                )
            ).first()
            if row is None:
                raise ThreadAccessError("无权访问该执行记录")
            events = await session.scalars(
                select(RunEventRecord)
                .where(RunEventRecord.run_id == run_id)
                .order_by(RunEventRecord.step_no)
            )
            queries = await session.scalars(
                select(QueryResultRecord)
                .where(QueryResultRecord.run_id == run_id)
                .order_by(QueryResultRecord.created_at, QueryResultRecord.query_id)
            )
            return RunDetail.model_validate(
                {
                    **_summary(row[0], row[1]),
                    "config_version": row[0].config_version,
                    "events": [RunEvent.model_validate(e, from_attributes=True) for e in events],
                    "queries": [
                        StoredQuery.model_validate(q, from_attributes=True) for q in queries
                    ],
                }
            )

    async def get_query(self, reader: Reader, query_id: str) -> StoredQuery:
        async with self.sessions() as session:
            record = await session.scalar(
                select(QueryResultRecord)
                .join(RunRecord, RunRecord.run_id == QueryResultRecord.run_id)
                .where(QueryResultRecord.query_id == query_id, *reader.conditions())
            )
            if record is None:
                raise ThreadAccessError("无权访问该查询结果")
            return StoredQuery.model_validate(record, from_attributes=True)
