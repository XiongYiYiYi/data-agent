"""数据库引擎和会话。"""

import hashlib
import hmac
from collections.abc import AsyncIterator

from sqlalchemy import Connection, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.infra.settings import DEV_DB_ROLE_SECRET, Settings

APP_ROLE = "app_rw"
# 数据范围到只读角色的唯一映射。
READ_ROLES = {
    "all": "ro_hq",
    "east": "ro_east",
    "south": "ro_south",
    "north": "ro_north",
    "southwest": "ro_southwest",
}
DB_ROLES = (APP_ROLE, *READ_ROLES.values(), "biz_writer", "eval_rw")
DEV_ACCOUNT = ("data_agent", "data_agent")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def role_password(settings: Settings, role: str) -> str:
    """由同一个密钥为每个角色派生不同的口令。"""

    secret = settings.db_role_secret.get_secret_value()
    if secret == DEV_DB_ROLE_SECRET:
        # 占位密钥只配合本机开发库的默认账号使用。
        for raw in (settings.database_url, settings.checkpoint_database_url):
            url = make_url(raw)
            if url.host not in LOCAL_HOSTS or (url.username, url.password) != DEV_ACCOUNT:
                raise RuntimeError("使用非默认的数据库连接时必须配置 DB_ROLE_SECRET")
    elif len(secret) < 16:
        raise RuntimeError("DB_ROLE_SECRET 至少 16 个字符")
    return hmac.new(secret.encode(), role.encode(), hashlib.sha256).hexdigest()


def role_url(settings: Settings, role: str, base: str | None = None) -> URL:
    """沿用主机和库名，换成指定的运行时角色。"""

    return make_url(base or settings.database_url).set(
        username=role, password=role_password(settings, role)
    )


def apply_role_passwords(conn: Connection, settings: Settings) -> None:
    """用迁移账号设置各角色口令。口令是十六进制串，可直接拼入。"""

    for role in DB_ROLES:
        conn.execute(text(f"ALTER ROLE {role} PASSWORD '{role_password(settings, role)}'"))


def create_engine(settings: Settings) -> AsyncEngine:
    """创建应用数据使用的异步引擎。"""

    return create_async_engine(
        role_url(settings, APP_ROLE), pool_pre_ping=True, hide_parameters=True
    )


def create_read_engines(settings: Settings) -> dict[str, AsyncEngine]:
    """每个数据范围一个只读引擎，连接按需建立。"""

    return {
        scope: create_async_engine(
            role_url(settings, role), pool_pre_ping=True, pool_size=2, max_overflow=3
        )
        for scope, role in READ_ROLES.items()
    }


async def ensure_restricted(engine: AsyncEngine) -> None:
    """拒绝用能绕过行级安全的账号运行。"""

    async with engine.connect() as conn:
        privileged = await conn.scalar(
            text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
        )
    if privileged is not False:
        raise RuntimeError("运行时数据库账号不能是超级用户或绕过行级安全")


def create_lock_engine(settings: Settings, size: int) -> AsyncEngine:
    """创建只用于持有会话锁的引擎，容量等于并发运行上限。"""

    return create_async_engine(
        role_url(settings, APP_ROLE), pool_pre_ping=True, pool_size=size, max_overflow=0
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
