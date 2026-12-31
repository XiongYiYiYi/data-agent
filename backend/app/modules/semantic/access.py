"""按身份取分析连接和数据范围的唯一入口。"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import Clock
from app.modules.identity.catalog import Identity
from app.modules.semantic.compiler import Scope
from app.modules.semantic.evidence import EvidenceQuery, EvidenceRows
from app.modules.semantic.query import CN_TZ, QuerySpec
from app.modules.semantic.service import QueryResult, SemanticService


@dataclass(frozen=True)
class _FixedClock:
    instant: datetime

    def now(self) -> datetime:
        return self.instant


class ScopedQueries:
    """engines 以数据范围为键，每个引擎使用该范围专属的只读角色。"""

    def __init__(
        self,
        engines: Mapping[str, AsyncEngine],
        business_date: Callable[[], Awaitable[date | None]],
        fallback: Clock,
    ) -> None:
        self._engines = engines
        self._business_date = business_date
        self._fallback = fallback

    async def _bind(self, identity: Identity) -> tuple[SemanticService, Scope]:
        engine = self._engines.get(identity.scope)
        if engine is None:
            raise RuntimeError(f"数据范围 {identity.scope} 没有配置只读连接")
        today = await self._business_date()
        clock = _FixedClock(datetime.combine(today, time(), CN_TZ)) if today else self._fallback
        return SemanticService(engine, clock), Scope(identity.region_name)

    async def run(self, identity: Identity, query: QuerySpec | Mapping[str, Any]) -> QueryResult:
        service, scope = await self._bind(identity)
        return await service.run(query, scope)

    async def dimension_values(self, identity: Identity, dim: str) -> list[str]:
        service, scope = await self._bind(identity)
        return await service.dimension_values(dim, scope)

    async def data_start(self, identity: Identity) -> date | None:
        service, scope = await self._bind(identity)
        return await service.data_start(scope)

    async def today(self, identity: Identity) -> date:
        service, _ = await self._bind(identity)
        return service.today()

    async def evidence(self, identity: Identity, query: EvidenceQuery) -> EvidenceRows:
        service, scope = await self._bind(identity)
        return await service.evidence(query, scope)
