"""行动闭环接口。"""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from app.api.sanitize import ID_PATTERN, MAX_ID_LENGTH
from app.core.content import ApiModel
from app.modules.actions.checker import EffectTrend
from app.modules.actions.rules import Operation, TaskStatus
from app.modules.actions.service import (
    ArchiveBody,
    CreateBody,
    DecisionBody,
    ReanalyzeBody,
    Task,
    TaskCandidates,
    TaskConflictError,
    TaskForbiddenError,
    TaskInvalidError,
    TaskList,
    TaskService,
    TaskUnavailableError,
)
from app.modules.identity.catalog import Identity
from app.modules.runtime.advance import Advance, AdvanceBody, AdvanceError, ClockService, ClockState

IdempotencyKey = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        max_length=MAX_ID_LENGTH,
        pattern=ID_PATTERN,
        description="同一次操作重试时沿用同一个值",
    ),
]


TaskId = Annotated[str, Path(max_length=MAX_ID_LENGTH, pattern=ID_PATTERN)]
SourceId = Annotated[str | None, Query(max_length=32, pattern=ID_PATTERN)]


class TaskConflict(ApiModel):
    detail: str
    task_id: str | None = Field(description="挡住本次创建的已有任务")


CONFLICT: dict[int | str, dict[str, Any]] = {409: {"model": TaskConflict}}


class Conflict(Exception):
    def __init__(self, body: TaskConflict) -> None:
        self.body = body


async def conflict_response(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, Conflict)
    return JSONResponse(exc.body.model_dump(by_alias=True), status_code=409)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except TaskForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except TaskInvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except TaskUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TaskConflictError as exc:
        raise Conflict(TaskConflict(detail=exc.message, task_id=exc.task_id)) from exc


def actions_router(
    current_identity: Callable[[Request], Awaitable[Identity]],
    clock: ClockService,
    tasks: TaskService,
) -> APIRouter:
    router = APIRouter()

    async def admin(request: Request) -> Identity:
        identity = await current_identity(request)
        if not identity.is_admin:
            raise HTTPException(status_code=403, detail="只有管理员可以管理业务时钟")
        return identity

    @router.get("/api/clock")
    async def get_clock(_: Annotated[Identity, Depends(admin)]) -> ClockState:
        """业务时钟和推进记录，仅管理员可读。"""

        try:
            return await clock.state()
        except AdvanceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/api/clock/advance")
    async def advance_clock(
        identity: Annotated[Identity, Depends(admin)], body: AdvanceBody, key: IdempotencyKey
    ) -> Advance:
        """推进业务时钟并追加数据，完成后自动验证到期任务并巡检。仅管理员可用。"""

        try:
            return await clock.advance(identity.id, body.days, key)
        except AdvanceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/api/tasks")
    async def list_tasks(
        identity: Annotated[Identity, Depends(current_identity)],
        status: TaskStatus | None = None,
    ) -> TaskList:
        """当前身份可见的任务，最近创建的在前。"""

        return await tasks.overview(identity, status)

    @router.get("/api/task-candidates")
    async def task_candidates(
        identity: Annotated[Identity, Depends(current_identity)],
        event_id: SourceId = None,
        run_id: SourceId = None,
        parent_id: SourceId = None,
    ) -> TaskCandidates:
        """一次归因可以创建的任务。event_id、run_id 和 parent_id 三选一。"""

        if sum(v is not None for v in (event_id, run_id, parent_id)) != 1:
            raise HTTPException(
                status_code=422, detail="event_id、run_id 和 parent_id 必须且只能给出一个"
            )
        with _errors():
            return await tasks.preview(identity, event_id, run_id, parent_id)

    @router.post("/api/tasks", status_code=201, responses=CONFLICT)
    async def create_task(
        identity: Annotated[Identity, Depends(current_identity)],
        body: CreateBody,
        key: IdempotencyKey,
    ) -> Task:
        """按归因主因自动匹配动作并创建待确认任务。"""

        with _errors():
            return await tasks.create(identity, body, key)

    @router.get("/api/tasks/{task_id}")
    async def get_task(
        task_id: TaskId, identity: Annotated[Identity, Depends(current_identity)]
    ) -> Task:
        with _errors():
            return await tasks.get(identity, task_id)

    @router.get("/api/tasks/{task_id}/trend", responses=CONFLICT)
    async def task_trend(
        task_id: TaskId, identity: Annotated[Identity, Depends(current_identity)]
    ) -> EffectTrend:
        """处理组与对照组的逐日走势，观察期内截止到最新一天。"""

        with _errors():
            return await tasks.trend(identity, task_id)

    @router.post("/api/tasks/{task_id}/reanalyze", responses=CONFLICT)
    async def reanalyze_task(
        task_id: TaskId,
        identity: Annotated[Identity, Depends(current_identity)],
        body: ReanalyzeBody,
        key: IdempotencyKey,
    ) -> Task:
        """无效任务排除原主因后重新分析一次。未能完成时返回 503，不计次数。"""

        with _errors():
            return await tasks.reanalyze(identity, task_id, body.version, key)

    async def decide(
        identity: Identity, task_id: str, op: Operation, version: int, note: str | None, key: str
    ) -> Task:
        with _errors():
            return await tasks.decide(identity, task_id, op, version, note, key)

    @router.post("/api/tasks/{task_id}/confirm", responses=CONFLICT)
    async def confirm_task(
        task_id: TaskId,
        identity: Annotated[Identity, Depends(current_identity)],
        body: DecisionBody,
        key: IdempotencyKey,
    ) -> Task:
        """确认执行：待确认 → 执行中。"""

        return await decide(identity, task_id, "confirm", body.version, body.reason, key)

    @router.post("/api/tasks/{task_id}/reject", responses=CONFLICT)
    async def reject_task(
        task_id: TaskId,
        identity: Annotated[Identity, Depends(current_identity)],
        body: DecisionBody,
        key: IdempotencyKey,
    ) -> Task:
        """驳回：待确认 → 已驳回。"""

        return await decide(identity, task_id, "reject", body.version, body.reason, key)

    @router.post("/api/tasks/{task_id}/archive", responses=CONFLICT)
    async def archive_task(
        task_id: TaskId,
        identity: Annotated[Identity, Depends(current_identity)],
        body: ArchiveBody,
        key: IdempotencyKey,
    ) -> Task:
        """审核存档：已出结果 → 已存档。仅管理员可用。"""

        return await decide(identity, task_id, "archive", body.version, body.note, key)

    return router
