"""回答的赞踩反馈。"""

from typing import Literal

from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.core.content import ApiModel
from app.modules.feedback.cases import CaseService
from app.modules.runtime.models import FeedbackRecord, RunRecord
from app.modules.runtime.runlog import Reader, RunLog, clean_text
from app.modules.runtime.service import ThreadAccessError

Rating = Literal["up", "down"]
# 只有给出了结果的执行才能评价。
RATEABLE = ("succeeded", "invalid")


class FeedbackError(Exception):
    """这次执行不能评价。"""


class FeedbackBody(ApiModel):
    """rating 为空表示撤销。"""

    rating: Rating | None
    comment: str | None = Field(default=None, max_length=500)


class Feedback(ApiModel):
    run_id: str
    rating: Rating | None
    comment: str | None = None


class FeedbackService:
    def __init__(self, run_log: RunLog) -> None:
        self._log = run_log
        self.cases = CaseService(run_log)

    async def save(self, reader: Reader, run_id: str, body: FeedbackBody) -> Feedback:
        """只有发起执行的本人可以评价，管理员也不能代评。"""

        owner = Reader(reader.user_id, reader.scope)
        async with self._log.sessions() as session:
            run = await session.scalar(
                select(RunRecord).where(RunRecord.run_id == run_id, *owner.conditions())
            )
            if run is None:
                raise ThreadAccessError("无权评价该执行记录")
            if run.status not in RATEABLE:
                raise FeedbackError("只有已给出结果的回答才能评价")
            comment = clean_text((body.comment or "").strip()) or None
            if body.rating is None:
                await session.execute(
                    delete(FeedbackRecord).where(
                        FeedbackRecord.run_id == run_id, FeedbackRecord.user_id == owner.user_id
                    )
                )
                comment = None
            else:
                values = {
                    "rating": body.rating,
                    "comment": comment,
                    "updated_at": self._log.clock.now(),
                }
                await session.execute(
                    insert(FeedbackRecord)
                    .values(run_id=run_id, user_id=owner.user_id, scope=run.scope, **values)
                    .on_conflict_do_update(index_elements=["run_id", "user_id"], set_=values)
                )
            await session.commit()
        if body.rating == "down":
            await self.cases.collect(run_id, down=True, comment=comment)
        return Feedback(run_id=run_id, rating=body.rating, comment=comment)

    async def for_thread(self, reader: Reader, thread_id: str) -> dict[str, str]:
        """会话里各次执行的评价，键为执行编号。"""

        async with self._log.sessions() as session:
            rows = await session.execute(
                select(FeedbackRecord.run_id, FeedbackRecord.rating)
                .join(RunRecord, RunRecord.run_id == FeedbackRecord.run_id)
                .where(
                    RunRecord.thread_id == thread_id,
                    FeedbackRecord.user_id == RunRecord.user_id,
                    *reader.conditions(),
                )
            )
            return {run_id: rating for run_id, rating in rows}
