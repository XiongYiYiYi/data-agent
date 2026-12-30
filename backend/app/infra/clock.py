"""时钟的假实现和系统实现。"""

from datetime import UTC, datetime


class FakeClock:
    """测试和骨架验证使用的固定时钟。"""

    def __init__(self, instant: datetime | None = None) -> None:
        self._instant = instant or datetime(2026, 12, 30, 8, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._instant


class SystemClock:
    """读取系统时间。"""

    def now(self) -> datetime:
        return datetime.now(UTC)
