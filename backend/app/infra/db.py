"""数据库引擎和会话。"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.infra.settings import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """创建异步引擎。"""

    return create_async_engine(settings.database_url, pool_pre_ping=True)


def create_lock_engine(settings: Settings, size: int) -> AsyncEngine:
    """创建只用于持有会话锁的引擎，容量等于并发运行上限。"""

    return create_async_engine(
        settings.database_url, pool_pre_ping=True, pool_size=size, max_overflow=0
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """创建会话工厂。"""

    return async_sessionmaker(engine, expire_on_commit=False)


async def session_scope(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """提供一次请求内的会话。"""

    async with factory() as session:
        yield session
