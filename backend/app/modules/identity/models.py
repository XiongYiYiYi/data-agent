"""身份相关表，位于 app schema。"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """应用数据基类。"""


class UserRecord(Base):
    """账号。"""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "(role = 'region' AND region_id IN ('east', 'south', 'north', 'southwest')"
            " AND region_id IS NOT NULL)"
            " OR (role IN ('headquarters', 'admin') AND region_id IS NULL)",
            name="ck_users_role",
        ),
        CheckConstraint(
            "(role = 'admin' AND password_hash IS NOT NULL AND NOT is_demo)"
            " OR (role <> 'admin' AND password_hash IS NULL)",
            name="ck_users_login",
        ),
        {"schema": "app"},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
    region_id: Mapped[str | None] = mapped_column(String(32))
    password_hash: Mapped[str | None] = mapped_column(String(256))
    is_demo: Mapped[bool] = mapped_column(server_default=false())


class AuthSessionRecord(Base):
    """一次登录，只保存令牌的摘要。"""

    __tablename__ = "auth_sessions"
    __table_args__ = {"schema": "app"}

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("app.users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
