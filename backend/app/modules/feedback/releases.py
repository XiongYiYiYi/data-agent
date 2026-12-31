"""回归发布：开 PR、跑回归、合并或关闭、重试、回滚和生效。"""

import asyncio
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.content import ApiModel
from app.modules.feedback.cases import MAX_LISTED, ConflictError, NotFoundError, log_event
from app.modules.feedback.checks import title_of
from app.modules.feedback.drafts import (
    ChangeDraft,
    DraftService,
    addition_of,
    change_of,
    lock_draft,
)
from app.modules.feedback.gate import (
    FIXED_FILE,
    FileDiff,
    Gate,
    GateError,
    GateJob,
    GateReport,
    SuiteRun,
    diffs,
    digest,
    dump_fixed,
    fixed_case,
    fixed_id,
    judge,
    load_fixed,
)
from app.modules.runtime.models import ChangeDraftRecord, FailureCaseRecord, ReleaseRecord
from app.modules.runtime.runlog import RunLog, to_json
from app.modules.semantic.additions import (
    ADDITIONS_FILE,
    Addition,
    Config,
    dump_additions,
    load_additions,
)
from app.modules.semantic.catalog import load_catalog, semantic_version

logger = logging.getLogger(__name__)

MAX_FAILURES = 2
ReleaseStatus = Literal["running", "merged", "failed", "error", "reverted"]


class ChannelError(Exception):
    """发布通道出错。信息会展示给管理员，不能含密钥。"""


@dataclass(frozen=True)
class Snapshot:
    sha: str
    files: dict[str, str]
    # 最近一次改动增量配置的发布提交号，从未发布过时为空。
    version: str | None


@dataclass(frozen=True)
class Pull:
    number: int
    branch: str
    base: str
    head: str
    url: str | None = None


class Channel(Protocol):
    name: str

    async def head(self) -> Snapshot: ...

    async def open(
        self, branch: str, base: str, files: dict[str, str], title: str, body: str
    ) -> Pull: ...

    async def merge(self, pull: Pull, title: str) -> str: ...

    async def close(self, pull: Pull) -> None: ...

    async def merged(self, pull: Pull) -> str | None:
        """已合并时返回合并提交号。"""
        ...


class Release(ApiModel):
    release_id: str
    draft_id: str
    case_id: str
    kind: Literal["change", "revert"]
    status: ReleaseStatus
    title: str
    channel: str
    number: int | None
    url: str | None
    commit: str | None
    stage: str
    files: list[FileDiff]
    report: GateReport | None
    error: str | None
    can_revert: bool
    created_at: datetime
    finished_at: datetime | None


class ReleaseList(ApiModel):
    version: str
    released: bool
    channel: str
    additions: list[Addition]
    items: list[Release]


def release_view(r: ReleaseRecord) -> Release:
    d = r.detail
    pull = d.get("pull") or {}
    return Release.model_validate(
        {
            "release_id": r.release_id,
            "draft_id": r.draft_id,
            "case_id": d["case_id"],
            "kind": r.kind,
            "status": r.status,
            "title": r.title,
            "channel": r.channel,
            "number": pull.get("number"),
            "url": pull.get("url"),
            "commit": r.commit_sha,
            "stage": d.get("stage", ""),
            "files": d.get("files", []),
            "report": d.get("report"),
            "error": d.get("error"),
            "can_revert": r.kind == "change" and r.status == "merged",
            "created_at": r.created_at,
            "finished_at": r.finished_at,
        }
    )


def _update(r: ReleaseRecord, **values: Any) -> None:
    r.detail = {**r.detail, **to_json(values)}


def _plain(value: ApiModel) -> Any:
    return value.model_dump(mode="json")


class ReleaseService:
    def __init__(
        self, run_log: RunLog, drafts: DraftService, channel: Channel, gate: Gate, engine: str
    ) -> None:
        """engine 标识回归所用的模型和代码，变了就不能沿用旧的回归结果。"""

        self._log = run_log
        self._drafts = drafts
        self._channel = channel
        self._gate = gate
        self._engine = engine
        self._tasks: set[asyncio.Task[None]] = set()
        self._cache: dict[str, SuiteRun] = {}

    # ---------- 查询 ----------

    async def overview(self) -> ReleaseList:
        async with self._log.sessions() as session:
            rows = await session.scalars(
                select(ReleaseRecord).order_by(ReleaseRecord.seq.desc()).limit(MAX_LISTED)
            )
            items = [release_view(r) for r in rows]
        config = self._drafts.live.current
        return ReleaseList(
            version=config.version,
            released=config.released,
            channel=self._channel.name,
            additions=list(config.additions),
            items=items,
        )

    async def get(self, release_id: str) -> Release:
        async with self._log.sessions() as session:
            r = await session.get(ReleaseRecord, release_id)
            if r is None:
                raise NotFoundError("没有这次发布")
            return release_view(r)

    # ---------- 发起 ----------

    async def _register(
        self, session: AsyncSession, case: FailureCaseRecord, draft: ChangeDraftRecord, kind: str
    ) -> ReleaseRecord:
        if self._channel.name == "off":
            raise ConflictError("发布通道已关闭")
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('releases'))"))
        busy = await session.scalar(
            select(ReleaseRecord.release_id).where(ReleaseRecord.status == "running")
        )
        if busy:
            raise ConflictError("已有一个 PR 正在回归，请等它结束")
        title = title_of(load_catalog(), change_of(draft))
        record = ReleaseRecord(
            release_id=uuid4().hex,
            draft_id=draft.draft_id,
            kind=kind,
            status="running",
            title=title if kind == "change" else f"回滚：{title}",
            channel=self._channel.name,
            detail={"case_id": case.case_id, "stage": "opening"},
            created_at=self._log.clock.now(),
        )
        session.add(record)
        await session.flush()
        return record

    async def approve(self, draft_id: str) -> ChangeDraft:
        started: list[str] = []

        async def then(
            session: AsyncSession, case: FailureCaseRecord, draft: ChangeDraftRecord
        ) -> None:
            started.append((await self._register(session, case, draft, "change")).release_id)

        await self._recover("unknown")
        view = await self._drafts.approve(draft_id, then)
        self._start(started[0])
        return view

    async def revert(self, release_id: str) -> Release:
        await self._recover("unknown")
        async with self._log.sessions() as session:
            draft_id = await session.scalar(
                select(ReleaseRecord.draft_id).where(ReleaseRecord.release_id == release_id)
            )
            if draft_id is None:
                raise NotFoundError("没有这次发布")
            case, draft = await lock_draft(session, draft_id)
            origin = await session.get(ReleaseRecord, release_id, with_for_update=True)
            assert origin is not None
            if origin.kind != "change" or origin.status != "merged":
                raise ConflictError("只能回滚仍在生效的变更")
            record = await self._register(session, case, draft, "revert")
            _update(record, origin=release_id)
            log_event(case, self._log.clock.now(), "发起回滚")
            await session.commit()
            view = release_view(record)
        self._start(view.release_id)
        return view

    def _start(self, release_id: str) -> None:
        task = asyncio.create_task(self._run(release_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def wait(self) -> None:
        while self._tasks:
            await asyncio.wait(set(self._tasks))

    async def stop(self) -> None:
        """停机时中断进行中的发布，留到下次启动时收尾。"""

        for task in self._tasks:
            task.cancel()
        await self.wait()

    # ---------- 执行 ----------

    def _activate(self, snap: Snapshot) -> None:
        items = load_additions(snap.files[ADDITIONS_FILE])
        if snap.version:
            self._drafts.live.current = Config.of(items, snap.version)
        elif items:
            self._drafts.live.current = Config.of(items, semantic_version(), False)

    async def _save(self, release_id: str, **values: Any) -> None:
        async with self._log.sessions() as session:
            r = await session.get(ReleaseRecord, release_id, with_for_update=True)
            assert r is not None
            _update(r, **values)
            await session.commit()

    @staticmethod
    def _candidate(
        files: dict[str, str], kind: str, draft: ChangeDraftRecord, scope: str
    ) -> dict[str, str]:
        items = load_additions(files[ADDITIONS_FILE])
        cases = load_fixed(files[FIXED_FILE])
        key = fixed_id(draft.draft_id)
        present = any(a.id == draft.draft_id for a in items)
        if kind == "change":
            if present:
                raise ChannelError("这项变更已经在仓库里")
            items.append(addition_of(draft))
            cases.append(fixed_case(draft.draft_id, scope, draft.question, draft.detail["expect"]))
        else:
            if not present:
                raise ChannelError("仓库里已经没有这项变更")
            items = [a for a in items if a.id != draft.draft_id]
            cases = [c for c in cases if c.id != key]
        return {ADDITIONS_FILE: dump_additions(items), FIXED_FILE: dump_fixed(cases)}

    async def _baseline(self, files: dict[str, str]) -> SuiteRun | None:
        key = f"{self._engine}:{digest(files)}"
        if key in self._cache:
            return self._cache[key]
        async with self._log.sessions() as session:
            saved = await session.scalar(
                select(ReleaseRecord.detail["baseline"])
                .where(ReleaseRecord.detail["baseline"]["key"].astext == key)
                .order_by(ReleaseRecord.seq.desc())
                .limit(1)
            )
        return SuiteRun.model_validate(saved["run"]) if saved else None

    async def _run(self, release_id: str) -> None:
        pull: Pull | None = None
        try:
            async with self._log.sessions() as session:
                r = await session.get(ReleaseRecord, release_id)
                assert r is not None
                draft = await session.get(ChangeDraftRecord, r.draft_id)
                case = await session.get(FailureCaseRecord, r.detail["case_id"])
                assert draft is not None and case is not None
                kind, title = r.kind, r.title

            snap = await self._channel.head()
            live = self._drafts.live.current
            if load_additions(snap.files[ADDITIONS_FILE]) != list(live.additions):
                self._activate(snap)
                raise ChannelError("仓库里的配置已被改动，已同步最新配置，请重新试跑")
            files = self._candidate(snap.files, kind, draft, case.scope)
            # 先确认候选配置能加载。
            Config.of(load_additions(files[ADDITIONS_FILE]), "candidate")
            body = "由质量闭环自动创建，回归通过后自动合并。"
            pull = await self._channel.open(
                f"improve/{release_id[:12]}", snap.sha, files, title, body
            )
            await self._save(
                release_id,
                pull=asdict(pull),
                files=[_plain(d) for d in diffs(snap.files, files)],
                stage="testing",
            )

            base, after = await self._gate(
                GateJob(snap.files, files, await self._baseline(snap.files))
            )
            if base.complete:
                self._cache[f"{self._engine}:{digest(snap.files)}"] = base
            report = judge(base, after, fixed_id(draft.draft_id) if kind == "change" else None)
            if not report.passed:
                await self._channel.close(pull)
                pull = None
                await self._finish(release_id, "failed", report=report)
                return

            await self._save(
                release_id,
                stage="merging",
                report=_plain(report),
                additions=files[ADDITIONS_FILE],
            )
            sha = await self._channel.merge(pull, title)
            self._drafts.live.current = Config.of(load_additions(files[ADDITIONS_FILE]), sha)
            key = f"{self._engine}:{digest(files)}"
            self._cache = {key: after}
            await self._finish(
                release_id,
                "merged",
                sha=sha,
                report=report,
                baseline={"key": key, "run": _plain(after)},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            known = isinstance(exc, ChannelError | GateError)
            if not known:
                logger.exception("发布出错：%s", release_id)
            message = str(exc) if known else "发布过程出错"
            try:
                await self._abandon(release_id, pull, message)
            except Exception:
                logger.exception("发布收尾失败：%s", release_id)

    async def _abandon(self, release_id: str, pull: Pull | None, message: str) -> None:
        if pull is not None:
            try:
                # 合并请求可能已经生效，只是响应丢了。
                sha = await self._channel.merged(pull)
                if sha:
                    self._activate(await self._channel.head())
            except ChannelError:
                # 无法确认是否已合并，保留进行中状态，下次启动或发起发布时再核对。
                logger.warning("无法确认 PR 状态：%s", release_id)
                await self._save(release_id, stage="unknown", error=message)
                return
            if sha:
                await self._finish(release_id, "merged", sha=sha)
                return
            try:
                await self._channel.close(pull)
            except ChannelError as exc:
                message = f"{message}；关闭 PR 失败：{exc}"
        await self._finish(release_id, "error", error=message)

    async def _finish(
        self,
        release_id: str,
        status: ReleaseStatus,
        sha: str | None = None,
        report: GateReport | None = None,
        error: str | None = None,
        baseline: dict[str, Any] | None = None,
    ) -> None:
        again: str | None = None
        now = self._log.clock.now()
        async with self._log.sessions() as session:
            draft_id = await session.scalar(
                select(ReleaseRecord.draft_id).where(ReleaseRecord.release_id == release_id)
            )
            assert draft_id is not None
            case, draft = await lock_draft(session, draft_id)
            r = await session.get(ReleaseRecord, release_id, with_for_update=True)
            assert r is not None
            if r.status != "running":
                return
            r.status, r.commit_sha, r.finished_at = status, sha, now
            _update(r, stage="done", error=error)
            if report:
                _update(r, report=_plain(report))
            if baseline:
                _update(r, baseline=baseline)

            if status == "error":
                if r.kind == "change":
                    draft.status, draft.decided_at = "pending", None
                log_event(case, now, f"发布出错：{error}")
            elif r.kind == "revert":
                if status == "merged":
                    origin = await session.get(ReleaseRecord, r.detail["origin"])
                    assert origin is not None
                    origin.status = draft.status = "reverted"
                    case.status = "manual"
                    log_event(case, now, f"已回滚（{str(sha)[:12]}），转人工处理")
                else:
                    log_event(case, now, "回滚未通过回归，原变更保持生效")
            elif status == "merged":
                draft.status, case.status = "merged", "fixed"
                log_event(case, now, f"回归通过，已发布（{str(sha)[:12]}）")
            else:
                assert report is not None
                draft.status = "failed"
                draft.detail = {**draft.detail, "failure": report.summary[:800]}
                case.fail_count += 1
                log_event(case, now, f"回归未通过：{report.summary[:300]}")
                if case.fail_count >= MAX_FAILURES:
                    case.status = "manual"
                    log_event(case, now, f"连续 {MAX_FAILURES} 次未通过，转人工处理")
                else:
                    again = case.case_id
            await session.commit()
        if again:
            await self._drafts.draft_quietly(again)

    # ---------- 启动 ----------

    async def start(self) -> None:
        """读取当前生效的配置，并给上次中断的发布收尾。"""

        try:
            self._activate(await self._channel.head())
        except Exception:
            logger.exception("读取已发布的配置失败，沿用最近一次发布时保存的配置")
            await self._restore()
        await self._recover()

    async def _restore(self) -> None:
        async with self._log.sessions() as session:
            last = await session.scalar(
                select(ReleaseRecord)
                .where(
                    ReleaseRecord.channel == self._channel.name,
                    ReleaseRecord.status.in_(("merged", "reverted")),
                )
                .order_by(ReleaseRecord.seq.desc())
                .limit(1)
            )
        if last is not None and last.commit_sha and "additions" in last.detail:
            items = load_additions(last.detail["additions"])
            self._drafts.live.current = Config.of(items, last.commit_sha)

    async def _recover(self, stage: str | None = None) -> None:
        async with self._log.sessions() as session:
            rows = list(
                await session.scalars(
                    select(ReleaseRecord).where(ReleaseRecord.status == "running")
                )
            )
        for r in rows:
            if stage and r.detail.get("stage") != stage:
                continue
            saved = r.detail.get("pull")
            same = r.channel == self._channel.name
            pull = Pull(**saved) if saved and same else None
            await self._abandon(r.release_id, pull, r.detail.get("error") or "服务重启，发布被中断")
