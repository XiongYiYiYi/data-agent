"""变更草稿的起草、试跑和审批。"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.content import ApiModel
from app.core.model import ChatModel, ModelError
from app.modules.feedback.cases import (
    MAX_LISTED,
    ConflictError,
    InvalidError,
    NotFoundError,
    idle_case,
    latest_draft,
    lock_case,
    log_event,
)
from app.modules.feedback.checks import (
    Check,
    check,
    passed,
    personal_info,
    pii_check,
    question_problem,
    texts,
    title_of,
    uses,
    validate,
)
from app.modules.feedback.drafting import DraftError, draft_change
from app.modules.feedback.trial import TrialResult, expectation
from app.modules.identity.catalog import Identity
from app.modules.identity.models import UserRecord
from app.modules.runtime.models import ChangeDraftRecord, FailureCaseRecord
from app.modules.runtime.runlog import RunLog, clean_text, to_json
from app.modules.semantic.access import ScopedQueries
from app.modules.semantic.additions import (
    Addition,
    Change,
    Config,
    LiveConfig,
    NewTemplate,
    Synonym,
    extend,
)
from app.modules.semantic.catalog import Catalog, load_catalog

logger = logging.getLogger(__name__)

DraftStatus = Literal["invalid", "pending", "rejected", "approved", "failed", "merged", "reverted"]
KINDS = {"missing_synonym": "synonym", "missing_template": "template"}
CHANGE: TypeAdapter[Synonym | NewTemplate] = TypeAdapter(Change)
Trial = Callable[[Catalog, Identity, str], Awaitable[TrialResult]]


class ChangeDraft(ApiModel):
    draft_id: str
    case_id: str
    seq: int
    kind: Literal["synonym", "template"]
    status: DraftStatus
    title: str
    question: str
    change: Change | None
    reason: str
    checks: list[Check]
    # 个人信息单独检查：命中时草稿保留，改写提问后才能批准。
    privacy: Check
    before: TrialResult | None
    after: TrialResult | None
    expect: dict[str, Any] | None
    base_version: str
    stale: bool
    failure: str | None
    decision_note: str | None
    created_at: datetime
    decided_at: datetime | None


class ChangeDraftList(ApiModel):
    items: list[ChangeDraft]


class RewriteBody(ApiModel):
    question: str = Field(max_length=500)


class RejectBody(ApiModel):
    note: str | None = Field(default=None, max_length=500)


def change_of(r: ChangeDraftRecord) -> Synonym | NewTemplate:
    return CHANGE.validate_python(r.change)


def addition_of(r: ChangeDraftRecord) -> Addition:
    change = change_of(r)
    example = r.question if isinstance(change, NewTemplate) else ""
    return Addition(id=r.draft_id, change=change, example=example)


def draft_view(r: ChangeDraftRecord, live: str) -> ChangeDraft:
    d = r.detail
    change = change_of(r) if r.change else None
    return ChangeDraft.model_validate(
        {
            **{k: getattr(r, k) for k in ChangeDraft.model_fields if hasattr(r, k)},
            "change": change,
            "title": title_of(load_catalog(), change) if change else "没有生成变更",
            "checks": d.get("checks", []),
            "privacy": pii_check(change, r.question),
            "before": d.get("before"),
            "after": d.get("after"),
            "expect": d.get("expect"),
            "failure": d.get("failure"),
            "stale": r.status == "pending" and r.base_version != live,
        }
    )


async def lock_draft(
    session: AsyncSession, draft_id: str
) -> tuple[FailureCaseRecord, ChangeDraftRecord]:
    """先锁案例再锁草稿，各处保持同一顺序。"""

    case_id = await session.scalar(
        select(ChangeDraftRecord.case_id).where(ChangeDraftRecord.draft_id == draft_id)
    )
    if case_id is None:
        raise NotFoundError("没有这份草稿")
    case = await lock_case(session, case_id)
    draft = await session.get(ChangeDraftRecord, draft_id, with_for_update=True)
    assert draft is not None
    return case, draft


def _dump(value: ApiModel) -> Any:
    return to_json(value.model_dump(mode="json"))


class DraftService:
    def __init__(
        self,
        run_log: RunLog,
        model: ChatModel,
        queries: ScopedQueries,
        live: LiveConfig,
        trial: Trial,
    ) -> None:
        self._log = run_log
        self._model = model
        self._queries = queries
        self.live = live
        self._trial = trial

    def view(self, r: ChangeDraftRecord) -> ChangeDraft:
        return draft_view(r, self.live.current.version)

    async def overview(
        self, case_id: str | None = None, status: DraftStatus | None = None
    ) -> ChangeDraftList:
        where = []
        if case_id:
            where.append(ChangeDraftRecord.case_id == case_id)
        if status:
            where.append(ChangeDraftRecord.status == status)
        async with self._log.sessions() as session:
            rows = await session.scalars(
                select(ChangeDraftRecord)
                .where(*where)
                .order_by(ChangeDraftRecord.created_at.desc(), ChangeDraftRecord.seq.desc())
                .limit(MAX_LISTED)
            )
            return ChangeDraftList(items=[self.view(r) for r in rows])

    async def get(self, draft_id: str) -> ChangeDraft:
        async with self._log.sessions() as session:
            r = await session.get(ChangeDraftRecord, draft_id)
            if r is None:
                raise NotFoundError("没有这份草稿")
            return self.view(r)

    async def _asker(self, session: AsyncSession, case: FailureCaseRecord) -> Identity:
        """提问人的身份。账号的范围变了就不再代为试跑。"""

        user = await session.get(UserRecord, case.user_id)
        if user is None:
            raise ConflictError("提问人的账号已不存在")
        who = Identity(user.id, user.display_name, user.role, user.region_id)
        if who.scope != case.scope:
            raise ConflictError("提问人的数据范围已经变化")
        return who

    async def _values(self, change: Synonym | NewTemplate) -> list[str]:
        if isinstance(change, Synonym):
            return []
        # 示例对所有人生效，按全部区域取品类和商品。
        everyone = Identity("admin", "admin", "admin")
        found: list[str] = []
        for k, d in load_catalog().dimensions.items():
            if d.needs_product:
                found += await self._queries.dimension_values(everyone, k)
        return found

    async def _evaluate(
        self,
        config: Config,
        draft_id: str,
        change: Synonym | NewTemplate,
        question: str,
        who: Identity,
    ) -> tuple[DraftStatus, dict[str, Any]]:
        checks = validate(
            config.catalog, change, question, await self._values(change), who.region_name
        )
        if leaked := personal_info("\n".join(texts(change))):
            checks.append(check("配置不含个人信息", f"配置里疑似含有{'、'.join(leaked)}"))
        detail: dict[str, Any] = {}
        if passed(checks):
            example = question if isinstance(change, NewTemplate) else ""
            item = Addition(id=draft_id, change=change, example=example)
            changed = extend(load_catalog(), [*config.additions, item])
            before, after = await asyncio.gather(
                self._trial(config.catalog, who, question), self._trial(changed, who, question)
            )
            detail |= {"before": _dump(before), "after": _dump(after)}
            problem = None
            try:
                expect = expectation(after, who.scope)
            except ValueError as exc:
                problem = str(exc)
            else:
                if uses(change, after.query or {}, who.region_name is not None):
                    detail["expect"] = expect
                else:
                    problem = "试跑结果没有用上这项变更"
            checks.append(check("试跑通过", problem))
        detail["checks"] = [_dump(c) for c in checks]
        return ("pending" if passed(checks) else "invalid"), detail

    async def draft(self, case_id: str) -> ChangeDraft:
        """为起草中的案例生成一份新草稿。调用模型期间不持有锁。"""

        async with self._log.sessions() as session:
            case = await idle_case(session, case_id)
            who = await self._asker(session, case)
            kind = KINDS[str(case.confirmed_cause)]
            earlier = list(
                await session.scalars(
                    select(ChangeDraftRecord)
                    .where(ChangeDraftRecord.case_id == case_id)
                    .order_by(ChangeDraftRecord.seq)
                )
            )
            seq = len(earlier) + 1
            # 沿用管理员改写过的提问。
            question = earlier[-1].question if earlier else case.question
            # 只把没成功的尝试交给模型。已发布或已回滚的草稿不是失败，不能写成驳回。
            previous = [
                {
                    "change": r.change,
                    "problem": r.detail.get("failure")
                    or r.decision_note
                    or "；".join(c["note"] for c in r.detail.get("checks", []) if not c["ok"])
                    or "管理员驳回",
                }
                for r in earlier[-5:]
                if r.kind == kind and r.change and r.status in ("invalid", "rejected", "failed")
            ]
            info = {
                "question": question,
                "answer": case.detail.get("answer", ""),
                "feedback": case.detail.get("feedback"),
                "note": case.note,
                "previous": previous,
            }
            marked = len(case.history)

        config = self.live.current
        draft_id = uuid4().hex
        change: Synonym | NewTemplate | None = None
        reason = ""
        try:
            change, reason = await draft_change(
                self._model, config.catalog, kind, who.region_name, info
            )
            problem = None if change else (reason or "模型没有给出变更")
        except DraftError as exc:
            problem = str(exc)
        except (ModelError, TimeoutError):
            problem = "模型服务暂时不可用，请稍后重新起草"
        status: DraftStatus = "invalid"
        detail: dict[str, Any] = {"checks": [_dump(check("生成变更", problem))]}
        if change:
            status, detail = await self._evaluate(config, draft_id, change, question, who)

        now = self._log.clock.now()
        async with self._log.sessions() as session:
            case = await idle_case(session, case_id)
            if len(case.history) != marked:
                raise ConflictError("起草期间案例状态有变化，请刷新后重试")
            record = ChangeDraftRecord(
                draft_id=draft_id,
                case_id=case_id,
                seq=seq,
                kind=kind,
                status=status,
                question=question,
                change=to_json(change.model_dump(mode="json")) if change else None,
                reason=reason,
                detail=detail,
                base_version=config.version,
                created_at=now,
            )
            session.add(record)
            log_event(
                case, now, f"生成第 {seq} 份草稿" + ("，校验未通过" if status == "invalid" else "")
            )
            await session.commit()
            return self.view(record)

    async def draft_quietly(self, case_id: str) -> None:
        """标注或回归失败后自动起草。出错时案例保持起草中，可以手动重试。"""

        try:
            await self.draft(case_id)
        except Exception:
            logger.exception("自动起草失败：%s", case_id)

    @staticmethod
    async def _editable(
        session: AsyncSession, case: FailureCaseRecord, r: ChangeDraftRecord
    ) -> None:
        latest = await latest_draft(session, case.case_id)
        if (
            case.status != "drafting"
            or latest is None
            or latest.draft_id != r.draft_id
            or r.status not in ("pending", "invalid")
            or not r.change
        ):
            raise ConflictError("这份草稿现在不能修改提问或重新试跑")

    async def retrial(self, draft_id: str, question: str | None = None) -> ChangeDraft:
        """按当前配置重新校验和试跑，可同时改写提问。"""

        if question is not None:
            question = clean_text(question.strip())
            if problem := question_problem(question):
                raise InvalidError(problem)
        async with self._log.sessions() as session:
            case, r = await lock_draft(session, draft_id)
            await self._editable(session, case, r)
            who = await self._asker(session, case)
            change, old, marked = change_of(r), r.question, len(case.history)
        asked = question or old
        config = self.live.current
        status, detail = await self._evaluate(config, draft_id, change, asked, who)

        async with self._log.sessions() as session:
            case, r = await lock_draft(session, draft_id)
            await self._editable(session, case, r)
            if len(case.history) != marked:
                raise ConflictError("试跑期间草稿有变化，请刷新后重试")
            r.question, r.status, r.detail, r.base_version = asked, status, detail, config.version
            what = "改写提问并重新试跑" if asked != old else "重新试跑"
            log_event(
                case, self._log.clock.now(), what + ("，校验未通过" if status == "invalid" else "")
            )
            await session.commit()
            return self.view(r)

    async def approve(
        self,
        draft_id: str,
        then: Callable[[AsyncSession, FailureCaseRecord, ChangeDraftRecord], Awaitable[None]]
        | None = None,
    ) -> ChangeDraft:
        """批准草稿。then 在同一事务里登记发布。"""

        async with self._log.sessions() as session:
            case, r = await lock_draft(session, draft_id)
            if r.status != "pending" or case.status != "drafting":
                raise ConflictError("只有待审批的草稿可以批准")
            change = change_of(r)
            privacy = pii_check(change, r.question)
            if not privacy.ok:
                raise InvalidError(privacy.note)
            config = self.live.current
            if r.base_version != config.version:
                raise ConflictError("配置在试跑之后有变化，请先重新试跑")
            who = await self._asker(session, case)
            checks = validate(
                config.catalog, change, r.question, await self._values(change), who.region_name
            )
            if bad := [c.note for c in checks if not c.ok]:
                raise InvalidError("；".join(bad))
            now = self._log.clock.now()
            r.status, r.decided_at = "approved", now
            log_event(case, now, f"批准第 {r.seq} 份草稿")
            if then:
                await then(session, case, r)
            await session.commit()
            return self.view(r)

    async def reject(self, draft_id: str, note: str | None) -> ChangeDraft:
        async with self._log.sessions() as session:
            case, r = await lock_draft(session, draft_id)
            if r.status != "pending":
                raise ConflictError("只有待审批的草稿可以驳回")
            now = self._log.clock.now()
            r.status, r.decided_at = "rejected", now
            r.decision_note = clean_text((note or "").strip()) or None
            log_event(case, now, f"驳回第 {r.seq} 份草稿")
            await session.commit()
            return self.view(r)
