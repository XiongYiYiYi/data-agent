"""失败案例的收集、合并和标注。"""

import asyncio
import hashlib
import logging
import re
from datetime import datetime
from typing import Any, Literal, get_args
from uuid import uuid4

from pydantic import Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.content import ApiModel
from app.modules.retrieval.recall import normalize
from app.modules.runtime.models import (
    ChangeDraftRecord,
    ContentBlockRecord,
    FailureCaseRecord,
    FailureOccurrenceRecord,
    MessageRecord,
    QueryResultRecord,
    RunRecord,
)
from app.modules.runtime.runlog import WRITE_TIMEOUT, RunLog, clean_text

logger = logging.getLogger(__name__)

Source = Literal["down", "rejected", "invalid", "failed"]
Cause = Literal["missing_synonym", "missing_template", "needs_code", "out_of_scope", "not_issue"]
CaseStatus = Literal["pending", "drafting", "backlog", "fixed", "manual", "closed"]

SOURCE_NAMES = {"down": "点踩", "rejected": "拒答", "invalid": "校验失败", "failed": "执行出错"}
CAUSE_NAMES = {
    "missing_synonym": "缺同义词",
    "missing_template": "缺查询模板",
    "needs_code": "需要改代码",
    "out_of_scope": "超出支持范围",
    "not_issue": "不是问题",
}
NEXT: dict[str, CaseStatus] = {
    "missing_synonym": "drafting",
    "missing_template": "drafting",
    "needs_code": "backlog",
    "out_of_scope": "closed",
    "not_issue": "closed",
}
AUTO_SOURCES = ("rejected", "invalid", "failed")
MAX_LISTED = 200
# 最新草稿处于这些状态时，可以重新起草或撤回标注。
IDLE_DRAFTS = ("invalid", "rejected", "failed", "reverted")


class ImproveError(Exception):
    """改进中心的操作被拒绝。"""


class NotFoundError(ImproveError):
    pass


class ConflictError(ImproveError):
    pass


class InvalidError(ImproveError):
    pass


def fingerprint(question: str) -> str:
    bare = re.sub(r"[?!。.,~…]+$", "", normalize(question)) or normalize(question)
    return hashlib.sha256(bare.encode()).hexdigest()


class CaseEvent(ApiModel):
    at: datetime
    text: str


class FailureCase(ApiModel):
    case_id: str
    run_id: str
    user_id: str
    scope: str
    source: Source
    question: str
    occurrences: int
    status: CaseStatus
    cause: Cause | None
    note: str | None
    fail_count: int
    answer: str
    reason: str | None
    intent: str | None
    feedback: str | None
    query: dict[str, Any] | None
    version: str
    history: list[CaseEvent]
    created_at: datetime
    last_seen_at: datetime


class FailureCaseList(ApiModel):
    items: list[FailureCase]
    counts: dict[str, int]


class LabelBody(ApiModel):
    cause: Cause
    note: str | None = Field(default=None, max_length=500)


def view(r: FailureCaseRecord) -> FailureCase:
    d = r.detail
    return FailureCase.model_validate(
        {
            **{k: getattr(r, k) for k in FailureCase.model_fields if hasattr(r, k)},
            "cause": r.confirmed_cause,
            "answer": d.get("answer", ""),
            "reason": d.get("reason"),
            "intent": d.get("intent"),
            "feedback": d.get("feedback"),
            "query": d.get("query"),
            "version": d.get("version", ""),
        }
    )


def log_event(r: FailureCaseRecord, at: datetime, message: str) -> None:
    r.history = [*r.history, {"at": at.isoformat(), "text": message}]


async def lock_case(session: AsyncSession, case_id: str) -> FailureCaseRecord:
    record = await session.get(FailureCaseRecord, case_id, with_for_update=True)
    if record is None:
        raise NotFoundError("没有这个失败案例")
    return record


async def latest_draft(session: AsyncSession, case_id: str) -> ChangeDraftRecord | None:
    return await session.scalar(
        select(ChangeDraftRecord)
        .where(ChangeDraftRecord.case_id == case_id)
        .order_by(ChangeDraftRecord.seq.desc())
        .limit(1)
    )


async def idle_case(session: AsyncSession, case_id: str) -> FailureCaseRecord:
    """锁住一个起草中、且没有待处理草稿的案例。"""

    case = await lock_case(session, case_id)
    if case.status != "drafting":
        raise ConflictError("只有起草中的案例可以这样操作")
    draft = await latest_draft(session, case_id)
    if draft is not None and draft.status not in IDLE_DRAFTS:
        raise ConflictError("这个案例还有待处理的草稿")
    return case


class CaseService:
    def __init__(self, run_log: RunLog, prompt_prefix: str = "ask-") -> None:
        self._log = run_log
        self._prefix = prompt_prefix

    async def collect(self, run_id: str, down: bool = False, comment: str | None = None) -> None:
        """收集一次执行。出错只记日志，不影响问答和评价。"""

        try:
            async with asyncio.timeout(WRITE_TIMEOUT):
                await self._collect(run_id, down, comment)
        except Exception:
            logger.exception("收集失败案例出错：%s", run_id)

    async def _collect(self, run_id: str, down: bool, comment: str | None) -> None:
        now = self._log.clock.now()
        async with self._log.sessions() as session:
            row = (
                await session.execute(
                    select(RunRecord, MessageRecord.content)
                    .join(
                        MessageRecord,
                        (MessageRecord.thread_id == RunRecord.thread_id)
                        & (MessageRecord.message_id == RunRecord.turn_id),
                    )
                    .where(RunRecord.run_id == run_id)
                )
            ).first()
            if row is None:
                return
            run, question = row[0], row[1].strip()
            if not run.prompt_version.startswith(self._prefix) or not question:
                return
            if run.status in AUTO_SOURCES:
                source = run.status
            elif down and run.status == "succeeded":
                source = "down"
            else:
                return

            key = fingerprint(question)
            # 同一问题的收集排队进行。
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"failure:{key}"}
            )
            seen = await session.get(FailureOccurrenceRecord, run_id)
            if seen is not None:
                if comment:
                    case = await lock_case(session, seen.case_id)
                    case.detail = {**case.detail, "feedback": comment}
                    await session.commit()
                return

            case = await session.scalar(
                select(FailureCaseRecord)
                .where(
                    FailureCaseRecord.scope == run.scope,
                    FailureCaseRecord.fingerprint == key,
                    FailureCaseRecord.status != "fixed",
                )
                .order_by(FailureCaseRecord.created_at.desc())
                .limit(1)
                .with_for_update()
            )
            if case is not None:
                case.occurrences += 1
                case.last_seen_at = now
                if comment:
                    case.detail = {**case.detail, "feedback": comment}
            else:
                case = FailureCaseRecord(
                    case_id=uuid4().hex,
                    run_id=run_id,
                    scope=run.scope,
                    user_id=run.user_id,
                    source=source,
                    question=question,
                    fingerprint=key,
                    occurrences=1,
                    status="pending",
                    fail_count=0,
                    detail=await self._detail(session, run, comment),
                    history=[],
                    created_at=now,
                    last_seen_at=now,
                )
                log_event(case, now, f"系统收集：{SOURCE_NAMES[source]}")
                session.add(case)
                await session.flush()
            session.add(
                FailureOccurrenceRecord(run_id=run_id, case_id=case.case_id, created_at=now)
            )
            await session.commit()

    @staticmethod
    async def _detail(session: AsyncSession, run: RunRecord, comment: str | None) -> dict[str, Any]:
        blocks = await session.scalars(
            select(ContentBlockRecord)
            .where(
                ContentBlockRecord.thread_id == run.thread_id,
                ContentBlockRecord.turn_id == run.turn_id,
                ContentBlockRecord.kind.in_(("conclusion", "rejection", "error")),
            )
            .order_by(ContentBlockRecord.seq.desc())
        )
        block = blocks.first()
        query = await session.scalar(
            select(QueryResultRecord)
            .where(QueryResultRecord.run_id == run.run_id)
            .order_by(QueryResultRecord.created_at.desc())
            .limit(1)
        )
        return {
            "answer": block.body if block else "",
            "reason": run.reject_reason,
            "intent": run.intent,
            "feedback": comment,
            "query": query.query_spec if query and run.intent != "attribution" else None,
            "version": run.config_version
            or (query.semantic_version if query else run.code_version),
        }

    async def overview(
        self, status: CaseStatus | None = None, source: Source | None = None
    ) -> FailureCaseList:
        where = []
        if status:
            where.append(FailureCaseRecord.status == status)
        if source:
            where.append(FailureCaseRecord.source == source)
        async with self._log.sessions() as session:
            rows = await session.scalars(
                select(FailureCaseRecord)
                .where(*where)
                .order_by(FailureCaseRecord.last_seen_at.desc(), FailureCaseRecord.case_id)
                .limit(MAX_LISTED)
            )
            items = [view(r) for r in rows]
            counted = await session.execute(
                select(FailureCaseRecord.status, func.count()).group_by(FailureCaseRecord.status)
            )
            counts = dict.fromkeys(get_args(CaseStatus), 0) | {s: n for s, n in counted}
        return FailureCaseList(items=items, counts=counts)

    async def get(self, case_id: str) -> FailureCase:
        async with self._log.sessions() as session:
            record = await session.get(FailureCaseRecord, case_id)
            if record is None:
                raise NotFoundError("没有这个失败案例")
            return view(record)

    async def label(self, case_id: str, body: LabelBody) -> FailureCase:
        note = clean_text((body.note or "").strip()) or None
        if body.cause == "needs_code" and not note:
            raise InvalidError("标注为需要改代码时必须填写说明")
        async with self._log.sessions() as session:
            case = await lock_case(session, case_id)
            if case.status not in ("pending", "manual"):
                raise ConflictError("这个案例已经标注过")
            case.confirmed_cause = body.cause
            case.note = note
            case.status = NEXT[body.cause]
            case.fail_count = 0
            log_event(case, self._log.clock.now(), f"标注为“{CAUSE_NAMES[body.cause]}”")
            await session.commit()
            return view(case)

    async def unlabel(self, case_id: str) -> FailureCase:
        """撤回标注，回到待标注。"""

        async with self._log.sessions() as session:
            case = await idle_case(session, case_id)
            case.status, case.confirmed_cause, case.note = "pending", None, None
            case.fail_count = 0
            log_event(case, self._log.clock.now(), "撤回标注")
            await session.commit()
            return view(case)
