"""演示账号一键登录、管理员密码登录和服务端会话。"""

import asyncio
import hashlib
import hmac
import secrets
from collections import deque
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock
from app.modules.identity.catalog import ADMIN_ID, REGIONS, Identity
from app.modules.identity.models import AuthSessionRecord, UserRecord

SESSION_TTL = timedelta(hours=12)
MIN_PASSWORD_LENGTH = 12
MAX_FAILURES = 10
FAILURE_WINDOW = timedelta(minutes=5)
DEMO_ORDER = ["hq", *REGIONS]


class LoginError(Exception):
    """账号或密码不正确。"""


class TooManyAttemptsError(Exception):
    """密码尝试次数过多。"""


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${_scrypt(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    scheme, salt, digest = stored.split("$")
    return scheme == "scrypt" and hmac.compare_digest(
        _scrypt(password, bytes.fromhex(salt)).hex(), digest
    )


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _identity(user: UserRecord) -> Identity:
    return Identity(user.id, user.display_name, user.role, user.region_id)


class AuthService:
    """clock 必须是真实时间，不能用业务时钟。"""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        isolate_sessions: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self._admin_enabled = False
        self._isolate_sessions = isolate_sessions
        # 管理员登录失败次数按来源统计，避免互相锁死。
        self._attempts: dict[str, deque[datetime]] = {}

    async def configure_admin(self, password: str | None) -> None:
        """按配置创建或更新管理员。未配置时停用管理员登录。"""

        if password is not None and len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"管理员密码至少 {MIN_PASSWORD_LENGTH} 个字符")
        async with self._session_factory() as session:
            user = await session.get(UserRecord, ADMIN_ID)
            stored = user.password_hash if user else None
            same = bool(
                password and stored and await asyncio.to_thread(verify_password, password, stored)
            )
            if not same:
                await session.execute(
                    update(AuthSessionRecord)
                    .where(
                        AuthSessionRecord.user_id == ADMIN_ID,
                        AuthSessionRecord.revoked_at.is_(None),
                    )
                    .values(revoked_at=self._clock.now())
                )
                if password:
                    digest = await asyncio.to_thread(hash_password, password)
                    await session.execute(
                        insert(UserRecord)
                        .values(
                            id=ADMIN_ID,
                            display_name="管理员",
                            role="admin",
                            password_hash=digest,
                            is_demo=False,
                        )
                        .on_conflict_do_update(
                            index_elements=[UserRecord.id], set_={"password_hash": digest}
                        )
                    )
            await session.commit()
        self._admin_enabled = password is not None

    async def demo_accounts(self) -> list[Identity]:
        async with self._session_factory() as session:
            users = (
                await session.scalars(
                    select(UserRecord).where(UserRecord.is_demo, UserRecord.id.in_(DEMO_ORDER))
                )
            ).all()
        order = {key: i for i, key in enumerate(DEMO_ORDER)}
        return sorted((_identity(u) for u in users), key=lambda i: order.get(i.id, len(order)))

    async def login_demo(self, user_id: str) -> tuple[Identity, str]:
        async with self._session_factory() as session:
            user = await session.get(UserRecord, user_id)
            if (
                user is None
                or not user.is_demo
                or user.role == "admin"
                or user.id not in DEMO_ORDER
            ):
                raise LoginError("没有这个演示账号")
            if self._isolate_sessions:
                guest = UserRecord(
                    id=f"{user.id}.{secrets.token_hex(8)}",
                    display_name=user.display_name,
                    role=user.role,
                    region_id=user.region_id,
                    is_demo=True,
                )
                session.add(guest)
                await session.flush()
                user = guest
            return await self._open(session, user)

    async def login_admin(self, password: str, source: str = "unknown") -> tuple[Identity, str]:
        now = self._clock.now()
        attempts = self._attempts.setdefault(source, deque())
        while attempts and now - attempts[0] > FAILURE_WINDOW:
            attempts.popleft()
        if len(attempts) >= MAX_FAILURES:
            raise TooManyAttemptsError("尝试次数过多，请稍后再试")
        # 先记一次尝试，避免并发请求绕过上限。
        attempts.append(now)
        async with self._session_factory() as session:
            user = await session.get(UserRecord, ADMIN_ID) if self._admin_enabled else None
            if (
                user is None
                or user.password_hash is None
                or not await asyncio.to_thread(verify_password, password, user.password_hash)
            ):
                raise LoginError("密码不正确，或未启用管理员登录")
            if now in attempts:
                attempts.remove(now)
            return await self._open(session, user)

    async def _open(self, session: AsyncSession, user: UserRecord) -> tuple[Identity, str]:
        now = self._clock.now()
        token = secrets.token_urlsafe(32)
        await session.execute(delete(AuthSessionRecord).where(AuthSessionRecord.expires_at <= now))
        session.add(
            AuthSessionRecord(
                token_hash=_token_hash(token), user_id=user.id, expires_at=now + SESSION_TTL
            )
        )
        await session.commit()
        return _identity(user), token

    async def resolve(self, token: str | None) -> Identity | None:
        if not token:
            return None
        async with self._session_factory() as session:
            user = await session.scalar(
                select(UserRecord)
                .join(AuthSessionRecord, AuthSessionRecord.user_id == UserRecord.id)
                .where(
                    AuthSessionRecord.token_hash == _token_hash(token),
                    AuthSessionRecord.revoked_at.is_(None),
                    AuthSessionRecord.expires_at > self._clock.now(),
                )
            )
        if user is None or (user.role == "admin" and not self._admin_enabled):
            return None
        return _identity(user)

    async def logout(self, token: str | None) -> None:
        if not token:
            return
        async with self._session_factory() as session:
            await session.execute(
                update(AuthSessionRecord)
                .where(
                    AuthSessionRecord.token_hash == _token_hash(token),
                    AuthSessionRecord.revoked_at.is_(None),
                )
                .values(revoked_at=self._clock.now())
            )
            await session.commit()
