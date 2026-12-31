"""改进中心接口，仅管理员可用。"""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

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
from app.modules.feedback.drafts import (
    ChangeDraft,
    ChangeDraftList,
    DraftService,
    DraftStatus,
    RejectBody,
    RewriteBody,
)
from app.modules.feedback.releases import Release, ReleaseList, ReleaseService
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
    current_identity: Callable[[Request], Awaitable[Identity]],
    cases: CaseService,
    drafts: DraftService,
    releases: ReleaseService,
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
        """标注原因。缺同义词或模板时立即起草。"""

        with _errors():
            labeled = await cases.label(case_id, body)
            if labeled.status != "drafting":
                return labeled
            await drafts.draft_quietly(case_id)
            return await cases.get(case_id)

    @router.post("/cases/{case_id}/unlabel")
    async def unlabel_failure_case(case_id: Key) -> FailureCase:
        """撤回标注，回到待标注。"""

        with _errors():
            return await cases.unlabel(case_id)

    @router.post("/cases/{case_id}/drafts")
    async def redraft_failure_case(case_id: Key) -> ChangeDraft:
        """重新起草。"""

        with _errors():
            return await drafts.draft(case_id)

    @router.get("/drafts")
    async def list_change_drafts(
        case_id: Annotated[str | None, Query(max_length=64, pattern=ID_PATTERN)] = None,
        status: DraftStatus | None = None,
    ) -> ChangeDraftList:
        """变更草稿，新的在前。"""

        return await drafts.overview(case_id, status)

    @router.get("/drafts/{draft_id}")
    async def get_change_draft(draft_id: Key) -> ChangeDraft:
        with _errors():
            return await drafts.get(draft_id)

    @router.put("/drafts/{draft_id}/question")
    async def rewrite_draft_question(draft_id: Key, body: RewriteBody) -> ChangeDraft:
        """改写写入回归集的提问，并重新校验和试跑。"""

        with _errors():
            return await drafts.retrial(draft_id, body.question)

    @router.post("/drafts/{draft_id}/retrial")
    async def retrial_change_draft(draft_id: Key) -> ChangeDraft:
        """按当前配置重新校验和试跑。"""

        with _errors():
            return await drafts.retrial(draft_id)

    @router.post("/drafts/{draft_id}/approve")
    async def approve_change_draft(draft_id: Key) -> ChangeDraft:
        """批准草稿并在后台发起回归发布。"""

        with _errors():
            return await releases.approve(draft_id)

    @router.post("/drafts/{draft_id}/reject")
    async def reject_change_draft(draft_id: Key, body: RejectBody | None = None) -> ChangeDraft:
        with _errors():
            return await drafts.reject(draft_id, body.note if body else None)

    @router.get("/releases")
    async def list_releases() -> ReleaseList:
        """当前生效的版本和历次发布，新的在前。"""

        return await releases.overview()

    @router.get("/releases/{release_id}")
    async def get_release(release_id: Key) -> Release:
        with _errors():
            return await releases.get(release_id)

    @router.post("/releases/{release_id}/revert")
    async def revert_release(release_id: Key) -> Release:
        """发起回滚，返回新建的撤销发布。"""

        with _errors():
            return await releases.revert(release_id)

    return router
