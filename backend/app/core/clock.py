"""时钟接口。"""

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    """统一时钟，相对日期换算依赖它。"""

    def now(self) -> datetime:
        """返回带时区的当前时间。"""
        ...
