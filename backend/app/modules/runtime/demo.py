"""演示环境保护：预置案例、滑动窗口限流和当日模型成本。"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from time import monotonic

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.content import ApiModel
from app.modules.runtime.models import RunRecord

CN_TZ = timezone(timedelta(hours=8))
CASES_PATH = Path(__file__).with_name("demo_cases.json")


class DemoCaseSummary(ApiModel):
    """预置案例列表项。"""

    id: str
    title: str
    question: str


class DemoCase(DemoCaseSummary):
    """一条完整的预置案例。数字来自语义层查询。"""

    conclusion: str
    columns: list[str]
    rows: list[list[str]]


class DemoCaseList(ApiModel):
    """预置案例目录。"""

    as_of: date
    scope: str
    note: str
    items: list[DemoCaseSummary]


class DemoStatus(ApiModel):
    """演示保护是否开启，以及当日额度是否用尽。"""

    protect: bool
    over_budget: bool
    daily_limit: str | None = None


@dataclass(frozen=True)
class DemoLimits:
    """演示环境的限流和成本上限。"""

    ip_api_per_minute: int = 120
    ip_ask_per_minute: int = 8
    session_ask_per_minute: int = 6
    ip_concurrent_asks: int = 2
    daily_cost: Decimal = Decimal("2")


class SlidingWindow:
    """按键记录最近一段时间的请求次数。"""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = monotonic()
        bucket = self._hits[key]
        cutoff = now - window
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True


class ConcurrentCounter:
    """按键统计尚未结束的请求。"""

    def __init__(self) -> None:
        self._counts: dict[str, int] = defaultdict(int)

    def acquire(self, key: str, limit: int) -> bool:
        if self._counts[key] >= limit:
            return False
        self._counts[key] += 1
        return True

    def release(self, key: str) -> None:
        current = self._counts.get(key, 0)
        if current <= 1:
            self._counts.pop(key, None)
        else:
            self._counts[key] = current - 1


def load_cases(path: Path = CASES_PATH) -> tuple[DemoCaseList, dict[str, DemoCase]]:
    """读取仓库里的预置案例。"""

    raw = json.loads(path.read_text(encoding="utf-8"))
    items = [DemoCase.model_validate(item) for item in raw["items"]]
    catalog = DemoCaseList(
        as_of=date.fromisoformat(raw["asOf"]),
        scope=raw["scope"],
        note=raw["note"],
        items=[
            DemoCaseSummary(id=item.id, title=item.title, question=item.question) for item in items
        ],
    )
    return catalog, {item.id: item for item in items}


def beijing_day_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """返回北京时间当天的起止时刻。"""

    current = (now or datetime.now(CN_TZ)).astimezone(CN_TZ)
    start = datetime.combine(current.date(), time.min, CN_TZ)
    return start, start + timedelta(days=1)


class DemoGuard:
    """单进程内的演示限流，以及按执行日志统计的当日成本。"""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        limits: DemoLimits | None = None,
        cases: Mapping[str, DemoCase] | None = None,
        catalog: DemoCaseList | None = None,
    ) -> None:
        loaded_catalog, loaded_cases = load_cases()
        self._session_factory = session_factory
        self.limits = limits or DemoLimits()
        self.catalog = catalog or loaded_catalog
        self.cases = dict(cases or loaded_cases)
        self.windows = SlidingWindow()
        self.concurrent = ConcurrentCounter()

    def case_list(self) -> DemoCaseList:
        return self.catalog

    def case(self, case_id: str) -> DemoCase | None:
        return self.cases.get(case_id)

    async def today_cost(self) -> Decimal:
        start, end = beijing_day_bounds()
        async with self._session_factory() as session:
            total = await session.scalar(
                select(func.coalesce(func.sum(RunRecord.cost), 0)).where(
                    RunRecord.started_at >= start, RunRecord.started_at < end
                )
            )
        return Decimal(total or 0)

    async def over_budget(self) -> bool:
        return await self.today_cost() >= self.limits.daily_cost

    async def status(self, protect: bool) -> DemoStatus:
        if not protect:
            return DemoStatus(protect=False, over_budget=False)
        spent = await self.today_cost()
        return DemoStatus(
            protect=True,
            over_budget=spent >= self.limits.daily_cost,
            daily_limit=str(self.limits.daily_cost),
        )


def client_ip(headers: Mapping[str, str], fallback: str, trusted_proxy: bool) -> str:
    """反向代理后取访客地址。只在明确信任代理时读取转发头。"""

    if trusted_proxy:
        forwarded = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
        if forwarded:
            first = forwarded.split(",", 1)[0].strip()
            if first:
                return first[:64]
        real_ip = headers.get("x-real-ip") or headers.get("X-Real-IP")
        if real_ip:
            return real_ip.strip()[:64]
    return (fallback or "unknown")[:64]
