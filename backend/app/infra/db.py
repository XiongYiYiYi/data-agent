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

    # 每个运行会占用一个连接持有会话锁。
    return create_async_engine(
        settings.database_url, pool_pre_ping=True, pool_size=10, max_overflow=20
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
