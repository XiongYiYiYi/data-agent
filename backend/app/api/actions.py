"""行动闭环接口。"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from app.api.sanitize import ID_PATTERN, MAX_ID_LENGTH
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


def actions_router(
    current_identity: Callable[[Request], Awaitable[Identity]], clock: ClockService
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
        """推进业务时钟并追加数据，完成后自动巡检。仅管理员可用。"""

        try:
            return await clock.advance(identity.id, body.days, key)
        except AdvanceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return router
