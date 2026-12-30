"""身份相关表，位于 app schema。"""

from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """应用数据基类。"""


class UserRecord(Base):
    """测试用户。"""

    __tablename__ = "users"
    __table_args__ = {"schema": "app"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
