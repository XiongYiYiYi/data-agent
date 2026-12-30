"""业务数据和评测数据的占位表，用于确认 schema 已分开。"""

from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class BizBase(DeclarativeBase):
    """业务数据。"""


class EvalBase(DeclarativeBase):
    """评测数据。"""


class BizSchemaMarker(BizBase):
    """业务 schema 占位。"""

    __tablename__ = "schema_marker"
    __table_args__ = {"schema": "biz"}

    id: Mapped[int] = mapped_column(primary_key=True)
    note: Mapped[str] = mapped_column(String(64))


class EvalSchemaMarker(EvalBase):
    """评测 schema 占位。"""

    __tablename__ = "schema_marker"
    __table_args__ = {"schema": "eval"}

    id: Mapped[int] = mapped_column(primary_key=True)
    note: Mapped[str] = mapped_column(String(64))
