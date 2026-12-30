"""结构化查询描述和相对日期换算。"""

from datetime import date, timedelta, timezone
from typing import Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.clock import Clock

CN_TZ = timezone(timedelta(hours=8))
MAX_DAYS = 366
MAX_LIMIT = 500

Preset = Literal[
    "yesterday", "last_7_days", "last_30_days", "this_week", "last_week", "this_month", "last_month"
]
PRESETS: tuple[str, ...] = get_args(Preset)


class QueryError(Exception):
    """查询描述有误，信息可直接交给模型修正。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ScopeError(QueryError):
    """查询超出数据权限，应直接拒答。"""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DateRange(_Model):
    start: date
    end: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def previous(self) -> "DateRange":
        """紧邻本期之前的等长区间。"""

        shift = timedelta(days=self.days)
        return DateRange(start=self.start - shift, end=self.end - shift)


class TimeRange(_Model):
    start: date | None = None
    end: date | None = None
    preset: Preset | None = None

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        explicit = self.start is not None and self.end is not None
        partial = (self.start is None) != (self.end is None)
        if partial or explicit == (self.preset is not None):
            raise ValueError("time_range 需同时给出 start 和 end，或只给出 preset")
        return self


class Filter(_Model):
    dimension: str
    op: Literal["eq", "in"] = "eq"
    value: str | list[str]

    @model_validator(mode="after")
    def _shape(self) -> Self:
        values = self.values
        if (self.op == "eq") != isinstance(self.value, str):
            raise ValueError("eq 需要单个值，in 需要值列表")
        if (
            not values
            or len(values) > 50
            or any(not v or len(v) > 128 or "\x00" in v for v in values)
        ):
            raise ValueError("筛选值数量或长度不合法")
        return self

    @property
    def values(self) -> list[str]:
        return [self.value] if isinstance(self.value, str) else list(self.value)


class OrderBy(_Model):
    field: str
    direction: Literal["asc", "desc"] = "desc"


class QuerySpec(_Model):
    metrics: list[str] = Field(min_length=1, max_length=10)
    dimensions: list[str] = Field(default=[], max_length=3)
    filters: list[Filter] = Field(default=[], max_length=10)
    time_range: TimeRange
    time_grain: Literal["day", "week", "month"] = "day"
    compare: Literal["previous_period"] | None = None
    order_by: list[OrderBy] = Field(default=[], max_length=3)
    limit: int = Field(default=100, ge=1, le=MAX_LIMIT)


def parse_query(raw: object) -> QuerySpec:
    try:
        return QuerySpec.model_validate(raw)
    except ValidationError as exc:
        details = "；".join(
            f"{'.'.join(map(str, e['loc'])) or '查询'}：{e['msg']}" for e in exc.errors()[:5]
        )
        raise QueryError("invalid_query", f"查询描述不合法：{details}") from exc


def today_of(clock: Clock) -> date:
    return clock.now().astimezone(CN_TZ).date()


def resolve_range(spec: TimeRange, today: date) -> DateRange:
    """相对日期都截止到昨天，因为当天数据不完整。"""

    yesterday = today - timedelta(days=1)
    monday = today - timedelta(days=today.weekday())
    first = today.replace(day=1)
    match spec.preset:
        case None:
            assert spec.start and spec.end
            start, end = spec.start, spec.end
        case "yesterday":
            start = end = yesterday
        case "last_7_days":
            start, end = today - timedelta(days=7), yesterday
        case "last_30_days":
            start, end = today - timedelta(days=30), yesterday
        case "this_week":
            start, end = monday, yesterday
        case "last_week":
            start, end = monday - timedelta(days=7), monday - timedelta(days=1)
        case "this_month":
            start, end = first, yesterday
        case "last_month":
            end = first - timedelta(days=1)
            start = end.replace(day=1)
    if start > end:
        if spec.preset:
            raise QueryError("empty_range", "该时间段还没有完整一天的数据，请换一个时间范围")
        raise QueryError("invalid_range", f"开始日期 {start} 晚于结束日期 {end}")
    result = DateRange(start=start, end=end)
    if result.days > MAX_DAYS:
        raise QueryError("invalid_range", f"时间范围最长 {MAX_DAYS} 天，当前为 {result.days} 天")
    if end >= today:
        raise QueryError("invalid_range", f"数据只到 {yesterday}，结束日期 {end} 超出范围")
    if start.year < 2000:
        raise QueryError("invalid_range", f"开始日期 {start} 过早")
    return result
