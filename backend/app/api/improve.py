"""改进中心接口，仅管理员可用。"""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from app.api.sanitize import ID_PATTERN
from app.modules.feedback.cases import (
    CaseService,
    CaseStatus,
    ConflictError,
    FailureCase,
    FailureCaseList,
    InvalidError,
    LabelBody,
    NotFoundError,
    Source,
)
from app.modules.identity.catalog import Identity

Key = Annotated[str, Path(max_length=64, pattern=ID_PATTERN)]


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def improve_router(
    current_identity: Callable[[Request], Awaitable[Identity]], cases: CaseService
) -> APIRouter:
    async def admin(request: Request) -> Identity:
        identity = await current_identity(request)
        if not identity.is_admin:
            raise HTTPException(status_code=403, detail="改进中心仅管理员可用")
        return identity

    router = APIRouter(prefix="/api/improve", dependencies=[Depends(admin)])

    @router.get("/cases")
    async def list_failure_cases(
        status: CaseStatus | None = None, source: Source | None = None
    ) -> FailureCaseList:
        """失败案例，最近出现的在前。"""

        return await cases.overview(status, source)

    @router.get("/cases/{case_id}")
    async def get_failure_case(case_id: Key) -> FailureCase:
        with _errors():
            return await cases.get(case_id)

    @router.post("/cases/{case_id}/label")
    async def label_failure_case(case_id: Key, body: LabelBody) -> FailureCase:
        """标注原因。"""

        with _errors():
            return await cases.label(case_id, body)

    @router.post("/cases/{case_id}/unlabel")
    async def unlabel_failure_case(case_id: Key) -> FailureCase:
        """撤回标注，回到待标注。"""

        with _errors():
            return await cases.unlabel(case_id)

    return router
