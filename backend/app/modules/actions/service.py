"""行动任务的创建、查看和状态流转。"""

import hashlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Any, Self, cast
from uuid import uuid4

from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock
from app.core.content import ApiModel
from app.modules.actions.checker import Checker, Effect, EffectTrend, Subject, criteria
from app.modules.actions.effects import VERDICT_NAMES
from app.modules.actions.plan import (
    Candidate,
    Plan,
    PlanError,
    Planner,
    candidates,
    local_evidence,
    local_facts,
    object_label,
)
from app.modules.actions.rules import (
    BY_ACTION,
    ONE,
    RULES,
    TRANSITIONS,
    Action,
    ActionRule,
    ObjectType,
    Operation,
    Span,
    TaskStatus,
    conflicts,
    windows,
)
from app.modules.analysis.attribution import AttrRequest
from app.modules.analysis.baseline import to_decimal
from app.modules.analysis.evidence import CAUSE_NAMES
from app.modules.identity.catalog import ALL_SCOPE, REGIONS, Identity
from app.modules.runtime.advance import MAX_TOTAL, used_days
from app.modules.runtime.jobs import SYSTEM
from app.modules.runtime.models import (
    AnomalyRecord,
    ClockAdvanceRecord,
    ClockRecord,
    ContentBlockRecord,
    DataLoadRecord,
    EffectCheckRecord,
    InterventionRecord,
    RunRecord,
    TaskRecord,
    TaskRequestRecord,
)
from app.modules.runtime.runlog import Reader, clean_text, to_json
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.query import DateRange, QueryError

logger = logging.getLogger(__name__)

MAX_LISTED = 200
SYSTEM_NAME = "系统"
REF = r"^[A-Za-z0-9_.:-]+$"
# 排除给定原因后重新归因，返回归因结果。
Reanalyst = Callable[[Identity, AttrRequest, str], Awaitable[dict[str, Any]]]
# 重新分析结果里留给后续任务使用的部分。
KEPT = (
    "status",
    "cause",
    "metric",
    "period",
    "filters",
    "scope",
    "cited",
    "evidence",
    "text",
    "basisText",
)


class TaskForbiddenError(Exception):
    pass


class TaskConflictError(Exception):
    def __init__(self, message: str, task_id: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.task_id = task_id


class TaskInvalidError(Exception):
    pass


class TaskUnavailableError(Exception):
    """依赖的分析暂时没有完成，可以重试。"""


def _forbidden() -> TaskForbiddenError:
    return TaskForbiddenError("任务不存在，或你无权访问")


class _Body(ApiModel):
    model_config = ConfigDict(extra="forbid")


class CreateBody(_Body):
    event_id: str | None = Field(
        default=None, max_length=32, pattern=REF, description="巡检异常事件编号"
    )
    run_id: str | None = Field(
        default=None, max_length=32, pattern=REF, description="本人归因的执行编号"
    )
    parent_id: str | None = Field(
        default=None, max_length=32, pattern=REF, description="已重新分析的来源任务编号"
    )
    evidence_id: str | None = Field(
        default=None, max_length=64, pattern=REF, description="选择候选对象，默认取第一条所引证据"
    )

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if sum(v is not None for v in (self.event_id, self.run_id, self.parent_id)) != 1:
            raise ValueError("eventId、runId 和 parentId 必须且只能给出一个")
        return self


class DecisionBody(_Body):
    version: int = Field(ge=1, le=2**31 - 1)
    reason: str | None = Field(default=None, max_length=500)


class ReanalyzeBody(_Body):
    version: int = Field(ge=1, le=2**31 - 1)


class ArchiveBody(_Body):
    version: int = Field(ge=1, le=2**31 - 1)
    note: str = Field(min_length=1, max_length=500, description="审核意见")


class DateSpan(ApiModel):
    start: date
    end: date


class TaskParams(ApiModel):
    normal: float | None = Field(default=None, description="异常前的正常水平")
    quantity: int | None = Field(default=None, description="补货件数")
    budget_before: str | None = Field(default=None, description="削减后的日预算")
    budget_target: str | None = Field(default=None, description="要恢复到的日预算")


class TaskBasis(ApiModel):
    """创建任务所依据的归因。"""

    metric: str
    scope: str
    facts: list[list[str]]


class TaskPlan(ApiModel):
    cause: str
    cause_name: str
    action: Action
    action_name: str
    region_id: str
    region: str
    object_type: ObjectType
    object_id: str
    target: str
    metric: str
    metric_name: str
    days: int
    window: DateSpan
    evidence: str
    basis: TaskBasis
    goal: str = Field(default="", description="判为有效的门槛")
    sample: str = Field(default="", description="样本要求")


class TaskCandidate(TaskPlan):
    evidence_id: str
    onset: date | None
    params: TaskParams | None
    existing_task_id: str | None
    problem: str | None


class TaskCandidates(ApiModel):
    items: list[TaskCandidate]
    problem: str | None = Field(description="不能创建任务的原因")


class TaskStep(ApiModel):
    status: TaskStatus
    day: date = Field(description="业务日期")
    actor: str
    note: str | None
    at: datetime


class Reanalysis(ApiModel):
    cause: str | None = Field(description="新的主因，未确认或数据不足时为空")
    cause_name: str
    text: str
    basis: str = Field(description="这次归因的口径、本期和基期")
    actionable: bool = Field(description="是否找到了可以创建后续任务的对象")
    day: date
    actor: str


class Task(TaskPlan):
    id: str
    status: TaskStatus
    version: int
    attempt: int
    parent_id: str | None
    event_id: str | None
    run_id: str | None
    onset: date
    params: TaskParams
    pre: DateSpan | None
    post: DateSpan | None
    due: date | None
    history: list[TaskStep]
    effect: Effect | None = None
    reanalysis: Reanalysis | None = None
    child_id: str | None = Field(default=None, description="重新分析后创建的后续任务")
    created_at: datetime
    updated_at: datetime


class TaskList(ApiModel):
    items: list[Task]
    today: date | None
    remaining_days: int = Field(description="时钟还能推进的天数，少于观察天数时不能确认")
    advanced: bool = Field(default=False, description="这份数据的时钟是否推进过")
    events: dict[str, str] = Field(
        default_factory=dict, description="最近一个巡检窗口里，异常事件对应的已有任务"
    )


def _span(s: Span) -> DateSpan:
    return DateSpan(start=s.start, end=s.end)


def _basis(identity: Identity, evidence: str, basis: dict[str, Any]) -> dict[str, Any]:
    facts = basis.get("facts", [])
    if basis.get("wide") and identity.scope != ALL_SCOPE:
        evidence, facts = local_evidence(evidence), local_facts(facts)
    return {
        "evidence": evidence,
        "basis": TaskBasis(
            metric=basis.get("metric", ""), scope=basis.get("scope", ""), facts=facts
        ),
    }


def _common(rule: ActionRule, region_id: str, object_id: str, window: Span) -> dict[str, Any]:
    goal, sample = criteria(rule)
    return {
        "goal": goal,
        "sample": sample,
        "cause": rule.cause,
        "cause_name": CAUSE_NAMES[rule.cause],
        "action": rule.action,
        "action_name": rule.name,
        "region_id": region_id,
        "region": REGIONS[region_id],
        "object_type": rule.object_type,
        "object_id": object_id,
        "target": object_label(rule.object_type, object_id),
        "metric": rule.metric,
        "metric_name": load_catalog().metrics[rule.metric].name,
        "days": rule.days,
        "window": _span(window),
    }


def _subject(r: TaskRecord) -> Subject:
    assert r.confirmed_on is not None
    onset = r.onset or Span.parse(r.time_window).start
    return Subject(
        BY_ACTION[r.action],
        r.region_id,
        r.object_id,
        onset,
        r.confirmed_on,
        r.detail.get("exact", {}),
    )


def _reanalysis(r: TaskRecord) -> Reanalysis | None:
    saved = r.detail.get("reanalysis")
    if not saved:
        return None
    found = saved["result"]
    cause = found.get("cause") if found.get("status") == "ok" else None
    try:
        actionable = bool(candidates(found, r.region_id))
    except PlanError:
        actionable = False
    return Reanalysis(
        cause=cause,
        cause_name=CAUSE_NAMES.get(cause or "", "原因未确认"),
        text=found.get("text", ""),
        basis=found.get("basisText", ""),
        actionable=actionable,
        day=saved["day"],
        actor=saved["actor"],
    )


def _view(
    r: TaskRecord,
    identity: Identity,
    check: EffectCheckRecord | None = None,
    child: str | None = None,
) -> Task:
    rule = BY_ACTION[r.action]
    window = Span.parse(r.time_window)
    w = windows(r.confirmed_on, rule.days) if r.confirmed_on else None
    mine = r.detail.get("createdBy") == identity.id
    return Task(
        **_common(rule, r.region_id, r.object_id, window),
        **_basis(identity, r.detail.get("evidence", ""), r.detail.get("basis", {})),
        id=r.task_id,
        status=cast(TaskStatus, r.status),
        version=r.version,
        attempt=r.attempt,
        parent_id=r.parent_id,
        event_id=r.event_id,
        # 执行编号只给发起归因的本人。
        run_id=r.source_run_id if mine else None,
        onset=r.onset or window.start,
        params=TaskParams.model_validate(r.detail.get("params", {})),
        pre=_span(w.pre) if w else None,
        post=_span(w.post) if w else None,
        due=w.due if w else None,
        history=[TaskStep.model_validate(h) for h in r.history],
        effect=Effect.model_validate(check.detail) if check else None,
        reanalysis=_reanalysis(r),
        child_id=child,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


def _step(status: str, day: date, actor: str, note: str | None, at: datetime) -> dict[str, Any]:
    return {
        "status": status,
        "day": day.isoformat(),
        "actor": actor,
        "note": note,
        "at": at.isoformat(),
    }


def _move(
    r: TaskRecord, status: str, day: date, actor: str, note: str | None, at: datetime
) -> None:
    r.status = status
    r.version += 1
    r.updated_at = at
    r.history = [*r.history, _step(status, day, actor, note, at)]


def _text(value: str | None) -> str | None:
    return clean_text((value or "").strip()) or None


def _fingerprint(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


class TaskService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        queries: ScopedQueries,
        clock: Clock,
        reanalyst: Reanalyst | None = None,
    ) -> None:
        self._sessions = sessions
        self._planner = Planner(sessions, queries)
        self._checker = Checker(sessions, queries)
        self._clock = clock
        self._reanalyst = reanalyst
        # 本进程内正在重新分析的任务，避免重复调用模型。
        self._analyzing: set[str] = set()

    async def _views(
        self, session: AsyncSession, identity: Identity, rows: list[TaskRecord]
    ) -> list[Task]:
        ids = [r.task_id for r in rows if r.status in ("done", "archived")]
        if not ids:
            return [_view(r, identity) for r in rows]
        checks = {
            c.task_id: c
            for c in await session.scalars(
                select(EffectCheckRecord).where(EffectCheckRecord.task_id.in_(ids))
            )
        }
        pairs = await session.execute(
            select(TaskRecord.parent_id, TaskRecord.task_id).where(TaskRecord.parent_id.in_(ids))
        )
        children = {parent: child for parent, child in pairs}
        return [_view(r, identity, checks.get(r.task_id), children.get(r.task_id)) for r in rows]

    async def _one(self, session: AsyncSession, identity: Identity, r: TaskRecord) -> Task:
        return (await self._views(session, identity, [r]))[0]

    async def overview(self, identity: Identity, status: TaskStatus | None = None) -> TaskList:
        query = select(TaskRecord).where(TaskRecord.region_id.in_(identity.regions))
        if status:
            query = query.where(TaskRecord.status == status)
        async with self._sessions() as session:
            clock = await session.get(ClockRecord, 1)
            rows = await session.scalars(
                query.order_by(TaskRecord.created_at.desc(), TaskRecord.task_id).limit(MAX_LISTED)
            )
            used = await used_days(session) if clock else 0
            return TaskList(
                items=await self._views(session, identity, list(rows)),
                today=clock.current_date_cn if clock else None,
                remaining_days=MAX_TOTAL - used if clock else 0,
                advanced=used > 0,
                events=await self._links(session, identity),
            )

    async def _links(self, session: AsyncSession, identity: Identity) -> dict[str, str]:
        """按去重规则找出最近窗口里各事件对应的任务。"""

        latest = select(func.max(AnomalyRecord.anomaly_date)).scalar_subquery()
        leads = await session.scalars(
            select(AnomalyRecord).where(
                AnomalyRecord.anomaly_date == latest,
                AnomalyRecord.is_lead,
                AnomalyRecord.region_id.in_(identity.regions),
                AnomalyRecord.cause.in_(RULES),
            )
        )
        links: dict[str, str] = {}
        for lead in leads:
            try:
                found = candidates(lead.evidence, lead.region_id)
            except PlanError:
                continue
            for c in found:
                if task_id := await self._blocker(session, c):
                    links[lead.event_id] = task_id
                    break
        return links

    async def _find(self, session: AsyncSession, identity: Identity, task_id: str) -> TaskRecord:
        record = await session.get(TaskRecord, task_id)
        if record is None or record.region_id not in identity.regions:
            raise _forbidden()
        return record

    async def get(self, identity: Identity, task_id: str) -> Task:
        async with self._sessions() as session:
            return await self._one(session, identity, await self._find(session, identity, task_id))

    async def trend(self, identity: Identity, task_id: str) -> EffectTrend:
        """观察期内的逐日走势。出结果后返回验证时保存的走势。"""

        async with self._sessions() as session:
            r = await self._find(session, identity, task_id)
            if r.confirmed_on is None:
                raise TaskConflictError("任务确认执行后才有走势")
            if check := await session.get(EffectCheckRecord, task_id):
                return Effect.model_validate(check.detail).trend
            clock = await session.get(ClockRecord, 1)
            assert clock is not None
        return await self._checker.watch(identity, _subject(r), clock.current_date_cn - ONE)

    # ---------- 来源 ----------

    async def _source(
        self,
        session: AsyncSession,
        identity: Identity,
        event_id: str | None,
        run_id: str | None,
        parent_id: str | None = None,
    ) -> tuple[str | None, list[Candidate]]:
        """返回 (异常编号, 候选)。来源不存在和无权访问同样处理。"""

        if parent_id is not None:
            parent = await self._find(session, identity, parent_id)
            saved = parent.detail.get("reanalysis")
            if not saved:
                raise PlanError("这个任务还没有重新分析的结果")
            return parent.anomaly_id, candidates(saved["result"], parent.region_id)
        missing = TaskForbiddenError("归因结果不存在，或你无权访问")
        if event_id is not None:
            lead = await session.scalar(
                select(AnomalyRecord).where(
                    AnomalyRecord.event_id == event_id,
                    AnomalyRecord.is_lead,
                    AnomalyRecord.region_id.in_(identity.regions),
                )
            )
            if lead is None:
                raise missing
            return lead.anomaly_id, candidates(lead.evidence, lead.region_id)

        owner = Reader(identity.id, identity.scope)
        run = await session.scalar(
            select(RunRecord).where(RunRecord.run_id == run_id, *owner.conditions())
        )
        if run is None:
            raise missing
        block = await session.scalar(
            select(ContentBlockRecord).where(
                ContentBlockRecord.thread_id == run.thread_id,
                ContentBlockRecord.turn_id == run.turn_id,
                ContentBlockRecord.extra["runId"].astext == run.run_id,
                ContentBlockRecord.extra.has_key("attribution"),
            )
        )
        if block is None or run.status != "succeeded":
            raise PlanError("这次执行没有可用的归因结论，不能创建任务")
        loaded = await session.get(DataLoadRecord, 1)
        if loaded and run.started_at < loaded.loaded_at:
            raise PlanError("业务数据已重新生成，请重新归因后再创建任务")
        found = candidates(block.extra["attribution"], wide=run.scope == ALL_SCOPE)
        allowed = [c for c in found if c.region_id in identity.regions]
        if not allowed:
            raise missing
        return None, allowed

    async def _blocker(
        self, session: AsyncSession, c: Candidate, parent_id: str | None = None
    ) -> str | None:
        if parent_id is not None:
            child = await session.scalar(
                select(TaskRecord.task_id).where(TaskRecord.parent_id == parent_id)
            )
            if child:
                return child
        rows = await session.scalars(
            select(TaskRecord)
            .where(
                TaskRecord.region_id == c.region_id,
                TaskRecord.object_id == c.object_id,
                TaskRecord.action.in_(
                    [a for a, r in BY_ACTION.items() if r.object_type == c.rule.object_type]
                ),
            )
            .order_by(TaskRecord.created_at.desc())
        )
        for r in rows:
            if r.task_id == parent_id:
                continue
            end = (
                windows(r.confirmed_on, BY_ACTION[r.action].days).post.end
                if r.confirmed_on
                else None
            )
            if conflicts(r.status, Span.parse(r.time_window), end, c.window):
                return r.task_id
        return None

    async def _plan(self, identity: Identity, c: Candidate) -> Plan:
        try:
            return await self._planner.plan(identity, c)
        except QueryError as exc:
            raise PlanError(f"无法计算动作参数：{exc.message}") from exc

    async def preview(
        self,
        identity: Identity,
        event_id: str | None,
        run_id: str | None,
        parent_id: str | None = None,
    ) -> TaskCandidates:
        try:
            async with self._sessions() as session:
                _, found = await self._source(session, identity, event_id, run_id, parent_id)
                blockers = [await self._blocker(session, c, parent_id) for c in found]
        except PlanError as exc:
            return TaskCandidates(items=[], problem=str(exc))
        items = []
        for c, blocker in zip(found, blockers, strict=True):
            plan, problem = None, None
            if blocker is None:
                try:
                    plan = await self._plan(identity, c)
                except PlanError as exc:
                    problem = str(exc)
            items.append(
                TaskCandidate(
                    **_common(c.rule, c.region_id, c.object_id, c.window),
                    **_basis(identity, c.evidence, c.basis),
                    evidence_id=c.evidence_id,
                    onset=plan.onset if plan else None,
                    params=TaskParams.model_validate(plan.params) if plan else None,
                    existing_task_id=blocker,
                    problem=problem,
                )
            )
        return TaskCandidates(items=items, problem=None)

    # ---------- 写操作 ----------

    @asynccontextmanager
    async def _writing(self) -> AsyncIterator[tuple[AsyncSession, ClockRecord]]:
        """任务写操作在时钟行上排队，也与时钟推进和重新灌数互斥。"""

        async with self._sessions() as session, session.begin():
            clock = await session.get(ClockRecord, 1, with_for_update=True)
            if clock is None:
                raise TaskConflictError("业务数据尚未初始化")
            yield session, clock

    async def _replay(
        self, session: AsyncSession, identity: Identity, key: str, mark: str
    ) -> Task | None:
        done = await session.get(TaskRequestRecord, (identity.id, key))
        if done is None:
            return None
        if done.region_id not in identity.regions:
            raise _forbidden()
        if done.fingerprint != mark:
            raise TaskConflictError("同一个幂等键已用于其他请求")
        return Task.model_validate(done.response)

    def _remember(
        self,
        session: AsyncSession,
        identity: Identity,
        key: str,
        mark: str,
        r: TaskRecord,
        task: Task | None = None,
    ) -> Task:
        task = task or _view(r, identity)
        session.add(
            TaskRequestRecord(
                user_id=identity.id,
                idempotency_key=key,
                fingerprint=mark,
                region_id=r.region_id,
                response=task.model_dump(mode="json", by_alias=True),
                created_at=self._clock.now(),
            )
        )
        return task

    async def _pick(
        self, session: AsyncSession, identity: Identity, body: CreateBody
    ) -> tuple[str | None, Candidate]:
        try:
            anomaly_id, found = await self._source(
                session, identity, body.event_id, body.run_id, body.parent_id
            )
        except PlanError as exc:
            raise TaskConflictError(str(exc)) from exc
        chosen = found[0]
        if body.evidence_id is not None:
            picked = [c for c in found if c.evidence_id == body.evidence_id]
            if not picked:
                raise TaskInvalidError("所选对象不在这次归因的候选中")
            chosen = picked[0]
        if blocker := await self._blocker(session, chosen, body.parent_id):
            raise TaskConflictError("这个对象在该时间段已有任务", blocker)
        return anomaly_id, chosen

    async def create(self, identity: Identity, body: CreateBody, key: str) -> Task:
        mark = _fingerprint(
            "create", body.model_dump(exclude=None if body.parent_id else {"parent_id"})
        )
        async with self._sessions() as session:
            if done := await self._replay(session, identity, key, mark):
                return done
            version = await session.scalar(select(ClockRecord.version))
            try:
                _, chosen = await self._pick(session, identity, body)
            except TaskConflictError:
                # 同一请求的另一次提交可能刚刚完成。
                if done := await self._replay(session, identity, key, mark):
                    return done
                raise
        # 取数放在锁外，写入前再核对一次。
        try:
            plan = await self._plan(identity, chosen)
        except PlanError as exc:
            raise TaskConflictError(str(exc)) from exc
        async with self._writing() as (session, clock):
            if done := await self._replay(session, identity, key, mark):
                return done
            if clock.version != version:
                raise TaskConflictError("业务数据已更新，请重试")
            anomaly_id, again = await self._pick(session, identity, body)
            if again != chosen:
                raise TaskConflictError("归因结果已更新，请重试")
            now = self._clock.now()
            record = TaskRecord(
                task_id=uuid4().hex,
                anomaly_id=anomaly_id,
                event_id=body.event_id,
                source_run_id=body.run_id,
                region_id=chosen.region_id,
                object_id=chosen.object_id,
                metric=chosen.rule.metric,
                action=chosen.rule.action,
                time_window=str(chosen.window),
                status="pending",
                version=1,
                attempt=1 if body.parent_id else 0,
                parent_id=body.parent_id,
                onset=plan.onset,
                detail={
                    "createdBy": identity.id,
                    "evidence": chosen.evidence,
                    "basis": chosen.basis,
                    "exact": plan.exact,
                    "params": plan.params,
                },
                history=[_step("pending", clock.current_date_cn, identity.display_name, None, now)],
                created_at=now,
                updated_at=now,
            )
            session.add(record)
            return self._remember(session, identity, key, mark, record)

    async def decide(
        self,
        identity: Identity,
        task_id: str,
        op: Operation,
        version: int,
        note: str | None,
        key: str,
    ) -> Task:
        if op == "archive" and not identity.is_admin:
            raise TaskForbiddenError("只有管理员可以审核存档")
        note = _text(note)
        if op == "archive" and not note:
            raise TaskInvalidError("请填写审核意见")
        mark = _fingerprint(op, task_id, version, note)
        async with self._sessions() as session:
            await self._find(session, identity, task_id)
        async with self._writing() as (session, clock):
            record = await self._find(session, identity, task_id)
            if done := await self._replay(session, identity, key, mark):
                return done
            if record.version != version:
                raise TaskConflictError("任务已被更新，请刷新后重试")
            before, after = TRANSITIONS[op]
            if record.status != before:
                raise TaskConflictError("任务当前的状态不允许这个操作")
            today = clock.current_date_cn
            if op == "confirm":
                rule = BY_ACTION[record.action]
                await self._check_confirmable(session, rule.days)
                record.confirmed_on = today
                params = record.detail.get("params", {})
                session.add(
                    InterventionRecord(
                        event_id=uuid4().hex,
                        task_id=record.task_id,
                        region_id=record.region_id,
                        object_type=rule.object_type,
                        object_id=record.object_id,
                        action=rule.action,
                        params={k: params[k] for k in ("quantity", "budgetTarget") if k in params},
                        effective_date=today,
                        created_at=self._clock.now(),
                    )
                )
            now = self._clock.now()
            _move(record, after, today, identity.display_name, note, now)
            if op != "archive":
                return self._remember(session, identity, key, mark, record)
            if check := await session.get(EffectCheckRecord, task_id):
                check.reviewed_by, check.review_note, check.reviewed_at = identity.id, note, now
            task = await self._one(session, identity, record)
            return self._remember(session, identity, key, mark, record, task)

    # ---------- 重新分析 ----------

    async def _reanalyzable(
        self, session: AsyncSession, identity: Identity, task_id: str, version: int
    ) -> TaskRecord:
        r = await self._find(session, identity, task_id)
        if r.version != version:
            raise TaskConflictError("任务已被更新，请刷新后重试")
        if r.attempt:
            raise TaskConflictError("后续任务不能再分析")
        if "reanalysis" in r.detail:
            raise TaskConflictError("这个任务已经重新分析过")
        check = await session.get(EffectCheckRecord, task_id)
        if r.status not in ("done", "archived") or not check or check.verdict != "ineffective":
            raise TaskConflictError("只有结论为无效的任务可以重新分析")
        return r

    async def reanalyze(self, identity: Identity, task_id: str, version: int, key: str) -> Task:
        mark = _fingerprint("reanalyze", task_id, version)
        async with self._sessions() as session:
            await self._find(session, identity, task_id)
            if done := await self._replay(session, identity, key, mark):
                return done
            try:
                subject = _subject(await self._reanalyzable(session, identity, task_id, version))
            except TaskConflictError:
                if done := await self._replay(session, identity, key, mark):
                    return done
                raise
        if self._reanalyst is None:
            raise TaskUnavailableError("重新分析暂不可用")
        if task_id in self._analyzing:
            raise TaskConflictError("这个任务正在重新分析，请稍后刷新")

        rule, post = subject.rule, subject.windows.post
        filters = {} if identity.region_name else {"region": REGIONS[subject.region_id]}
        filters[rule.object_type] = object_label(rule.object_type, subject.object_id)
        request = AttrRequest("gmv", DateRange(start=post.start, end=post.end), filters)
        self._analyzing.add(task_id)
        try:
            found = await self._reanalyst(identity, request, rule.cause)
        finally:
            self._analyzing.discard(task_id)
        if found.get("status") not in ("ok", "unknown", "insufficient") or (
            found.get("cause") == rule.cause
        ):
            raise TaskUnavailableError("重新分析没有完成，这次不计入次数，请稍后重试")

        async with self._writing() as (session, clock):
            if done := await self._replay(session, identity, key, mark):
                return done
            record = await self._reanalyzable(session, identity, task_id, version)
            record.detail = {
                **record.detail,
                "reanalysis": {
                    "result": to_json({k: found[k] for k in KEPT if k in found}),
                    "runId": found.get("runId"),
                    "day": clock.current_date_cn.isoformat(),
                    "actor": identity.display_name,
                },
            }
            record.version += 1
            record.updated_at = self._clock.now()
            task = await self._one(session, identity, record)
            return self._remember(session, identity, key, mark, record, task)

    async def _check_confirmable(self, session: AsyncSession, days: int) -> None:
        busy = await session.scalar(
            select(ClockAdvanceRecord.advance_id).where(ClockAdvanceRecord.status == "pending")
        )
        if busy:
            raise TaskConflictError("业务时钟正在推进，请稍后再试")
        left = MAX_TOTAL - await used_days(session)
        if left < days:
            raise TaskConflictError(f"时钟还能推进 {left} 天，不够观察 {days} 天，不能执行")

    async def on_advance(self, session: AsyncSession, today: date) -> None:
        """在推进时钟的事务里，把收到新数据的任务转为待验证。"""

        rows = await session.scalars(
            select(TaskRecord).where(TaskRecord.status == "doing", TaskRecord.confirmed_on < today)
        )
        now = self._clock.now()
        for r in rows:
            assert r.confirmed_on is not None
            _move(r, "checking", r.confirmed_on + timedelta(days=1), SYSTEM_NAME, None, now)

    async def verify_due(self) -> int:
        """验证所有到期的任务。单个失败不影响其他任务，最后抛出错误以便重试。"""

        async with self._sessions() as session:
            clock = await session.get(ClockRecord, 1)
            if clock is None:
                return 0
            rows = await session.scalars(
                select(TaskRecord)
                .where(TaskRecord.status == "checking", TaskRecord.confirmed_on.is_not(None))
                .order_by(TaskRecord.confirmed_on, TaskRecord.task_id)
            )
            due = [
                (r.task_id, s)
                for r in rows
                if (s := _subject(r)).windows.due <= clock.current_date_cn
            ]
        finished, failed = 0, 0
        for task_id, s in due:
            try:
                finished += await self._verify(task_id, s, clock.version)
            except Exception:
                logger.exception("任务 %s 效果验证失败", task_id)
                failed += 1
        if failed:
            raise RuntimeError(f"{failed} 个任务的效果验证失败")
        return finished

    async def _verify(self, task_id: str, s: Subject, version: int) -> int:
        # 只用该任务所在区域的只读连接。
        result = await self._checker.check(Identity(SYSTEM, SYSTEM_NAME, "region", s.region_id), s)
        o = result.outcome
        async with self._writing() as (session, clock):
            r = await session.get(TaskRecord, task_id)
            if r is None or r.status != "checking":
                return 0
            if clock.version != version:
                raise RuntimeError("业务数据已更新")
            now = self._clock.now()
            session.add(
                EffectCheckRecord(
                    task_id=task_id,
                    region_id=s.region_id,
                    window_days=s.rule.days,
                    verdict=o.verdict,
                    reason=o.reason,
                    diff_in_diff=None if o.net is None else to_decimal(o.net),
                    control_object_ids=result.controls,
                    detail=result.effect.model_dump(mode="json", by_alias=True),
                    checked_on=clock.current_date_cn,
                    created_at=now,
                )
            )
            note = f"{VERDICT_NAMES[o.verdict]}：{result.effect.summary}"
            _move(r, "done", s.windows.due, SYSTEM_NAME, note, now)
        return 1
