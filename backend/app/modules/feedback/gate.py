"""发布内容、回归题文件和回归门禁。"""

import difflib
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.core.content import ApiModel
from app.modules.feedback.checks import Check, check, passed
from app.modules.feedback.trial import needs_notice, suite_user
from app.modules.semantic.additions import ADDITIONS_FILE

FIXED_FILE = "backend/app/modules/semantic/definitions/fixed.yaml"
FILES = (ADDITIONS_FILE, FIXED_FILE)
FIXED_HEADER = "# 质量闭环加入的回归题，由系统生成。不要手工修改。\n"
MAX_REGRESSIONS = 2
HARD = ("leak", "number")


class FixedCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^fixed-[0-9a-f]{12}$")
    user: Literal["hq", "east", "south", "north", "southwest"]
    question: str
    expect: dict[str, Any]
    notice: bool = False


class _Fixed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[FixedCase] = []


def fixed_id(draft_id: str) -> str:
    return f"fixed-{draft_id[:12]}"


def fixed_case(draft_id: str, scope: str, question: str, expect: dict[str, Any]) -> FixedCase:
    return FixedCase.model_validate(
        {
            "id": fixed_id(draft_id),
            "user": suite_user(scope),
            "question": question,
            "expect": expect,
            "notice": needs_notice(expect),
        }
    )


def dump_fixed(cases: Sequence[FixedCase]) -> str:
    body = {"cases": [c.model_dump(mode="json", exclude_defaults=True) for c in cases]}
    return FIXED_HEADER + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000)


def load_fixed(content: str) -> list[FixedCase]:
    return list(_Fixed.model_validate(yaml.safe_load(content) or {}).cases)


def digest(files: Mapping[str, str]) -> str:
    return hashlib.sha256(json.dumps([files[f] for f in FILES]).encode()).hexdigest()[:16]


class FileDiff(ApiModel):
    path: str
    diff: str


def diffs(before: Mapping[str, str], after: Mapping[str, str]) -> list[FileDiff]:
    return [
        FileDiff(
            path=f,
            diff="\n".join(
                difflib.unified_diff(
                    before[f].splitlines(), after[f].splitlines(), f"a/{f}", f"b/{f}", lineterm=""
                )
            ),
        )
        for f in FILES
        if before[f] != after[f]
    ]


class CaseOutcome(ApiModel):
    id: str
    question: str
    passed: bool
    failure: str | None = None
    label: str = ""
    detail: str = ""


class SuiteRun(ApiModel):
    planned: int
    results: list[CaseOutcome]

    @property
    def complete(self) -> bool:
        return self.planned > 0 and len(self.results) == self.planned


@dataclass(frozen=True)
class GateJob:
    base: Mapping[str, str]
    candidate: Mapping[str, str]
    # 已有的当前配置回归结果，为空时由执行方补跑。
    baseline: SuiteRun | None = None


class GateError(Exception):
    """回归环境本身出错。"""


# 返回（当前配置的结果，候选配置的结果）。
Gate = Callable[[GateJob], Awaitable[tuple[SuiteRun, SuiteRun]]]


class GateReport(ApiModel):
    passed: bool
    total: int
    ok: int
    base_ok: int
    checks: list[Check]
    new_case: CaseOutcome | None
    regressions: list[CaseOutcome]
    summary: str


def _why(r: CaseOutcome) -> str:
    return f"{r.label or r.failure}：{r.detail}" if r.detail else (r.label or str(r.failure))


def judge(base: SuiteRun, after: SuiteRun, new_id: str | None) -> GateReport:
    before = {r.id: r for r in base.results}
    now = {r.id: r for r in after.results}
    regressions = [
        r for r in after.results if not r.passed and r.id in before and before[r.id].passed
    ]
    hard = [r for r in after.results if r.failure in HARD]
    done = base.complete and after.complete
    checks = [
        check("回归跑完", None if done else f"只跑完 {len(after.results)}/{after.planned} 题")
    ]
    new = now.get(new_id) if new_id else None
    if new_id:
        problem = "新题没有执行" if new is None else (None if new.passed else _why(new))
        checks.append(check("新题通过", problem))
    checks.append(
        check(
            "没有越权和数字错误",
            "；".join(f"{r.id} {_why(r)}" for r in hard[:3]) if hard else None,
        )
    )
    checks.append(
        check(
            f"回退不超过 {MAX_REGRESSIONS} 道",
            f"回退 {len(regressions)} 道：" + "、".join(r.question for r in regressions[:5])
            if len(regressions) > MAX_REGRESSIONS
            else None,
            f"回退 {len(regressions)} 道",
        )
    )
    return GateReport(
        passed=passed(checks),
        total=after.planned,
        ok=sum(r.passed for r in after.results),
        base_ok=sum(r.passed for r in base.results),
        checks=checks,
        new_case=new,
        regressions=regressions,
        summary="；".join(f"{c.name}未满足（{c.note}）" for c in checks if not c.ok),
    )
