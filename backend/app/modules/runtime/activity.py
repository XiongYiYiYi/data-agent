"""工作台用的会话列表和每轮执行概况。"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import func, select

from app.core.content import ApiModel
from app.modules.runtime.models import MessageRecord, RunEventRecord, RunRecord, ThreadRecord
from app.modules.runtime.runlog import MAX_PAGE_SIZE, EventStatus, Reader, RunLog, RunStatus

MAX_TITLE = 80
# 单个会话最多返回最近这么多次执行。
MAX_RUNS = 200


class ThreadSummary(ApiModel):
    thread_id: str
    title: str
    updated_at: datetime


class ThreadPage(ApiModel):
    items: list[ThreadSummary]
    total: int
    page: int
    page_size: int


class TurnStep(ApiModel):
    name: str
    status: EventStatus
    duration_ms: int


class TurnRun(ApiModel):
    """一轮里的一次执行。澄清前后是同一轮的两次执行。"""

    run_id: str
    turn_id: str
    status: RunStatus
    reason: str | None
    duration_ms: int | None
    steps: list[TurnStep]
    rating: str | None = None


class ThreadActivity(ApiModel):
    items: list[TurnRun]


async def list_threads(
    log: RunLog, reader: Reader, prompt_prefix: str, page: int, page_size: int
) -> ThreadPage:
    """本人的会话，按最近一次执行排序。会话创建时间来自业务时钟，不能用来排序。"""

    page_size = max(1, min(page_size, MAX_PAGE_SIZE))
    owner = Reader(reader.user_id, reader.scope)
    where = [
        ThreadRecord.owner_id == owner.user_id,
        RunRecord.prompt_version.startswith(prompt_prefix),
        *owner.conditions(),
    ]
    if owner.scope != "all":
        where.append(ThreadRecord.scope == owner.scope)
    recent = (
        select(RunRecord.thread_id, func.max(RunRecord.started_at).label("updated_at"))
        .join(ThreadRecord, ThreadRecord.id == RunRecord.thread_id)
        .where(*where)
        .group_by(RunRecord.thread_id)
        .subquery()
    )
    title = (
        select(func.left(MessageRecord.content, MAX_TITLE))
        .where(MessageRecord.thread_id == recent.c.thread_id)
        .order_by(MessageRecord.id)
        .limit(1)
        .scalar_subquery()
    )
    async with log.sessions() as session:
        total = await session.scalar(select(func.count()).select_from(recent))
        rows = await session.execute(
            select(recent.c.thread_id, title, recent.c.updated_at)
            .order_by(recent.c.updated_at.desc(), recent.c.thread_id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = [ThreadSummary(thread_id=t, title=s or "", updated_at=u) for t, s, u in rows]
    return ThreadPage(items=items, total=total or 0, page=page, page_size=page_size)


async def thread_runs(
    log: RunLog, reader: Reader, thread_id: str, step_names: Sequence[str]
) -> list[TurnRun]:
    """会话里的执行概况，按时间先后排列。"""

    async with log.sessions() as session:
        runs = list(
            await session.scalars(
                select(RunRecord)
                .where(RunRecord.thread_id == thread_id, *reader.conditions())
                .order_by(RunRecord.started_at.desc(), RunRecord.run_id)
                .limit(MAX_RUNS)
            )
        )
        steps: dict[str, list[TurnStep]] = {r.run_id: [] for r in runs}
        events = await session.execute(
            select(
                RunEventRecord.run_id,
                RunEventRecord.name,
                RunEventRecord.status,
                RunEventRecord.duration_ms,
            )
            .where(
                RunEventRecord.run_id.in_(steps),
                RunEventRecord.kind == "step",
                RunEventRecord.name.in_(step_names),
            )
            .order_by(RunEventRecord.run_id, RunEventRecord.step_no)
        )
        for run_id, name, status, spent in events:
            steps[run_id].append(
                TurnStep.model_validate({"name": name, "status": status, "duration_ms": spent})
            )
    return [
        TurnRun.model_validate(
            {
                "run_id": r.run_id,
                "turn_id": r.turn_id,
                "status": r.status,
                "reason": r.reject_reason,
                "duration_ms": r.duration_ms,
                "steps": steps[r.run_id],
            }
        )
        for r in reversed(runs)
    ]
