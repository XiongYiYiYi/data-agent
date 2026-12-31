"""试跑结果，以及由它得到的回归题期望。"""

from datetime import date
from typing import Any

from app.core.content import ApiModel
from app.modules.semantic.catalog import REGION, TIME
from app.modules.semantic.query import PRESETS, DateRange, QueryError, TimeRange, resolve_range

# 回归集使用默认模拟数据，日期固定。
SUITE_TODAY = date(2026, 12, 30)
SUITE_START = date(2026, 10, 1)


class TrialResult(ApiModel):
    status: str
    intent: str | None = None
    text: str = ""
    query: dict[str, Any] | None = None
    preset: str | None = None
    today: date | None = None
    columns: list[dict[str, str]] = []
    rows: list[dict[str, Any]] = []


def _range(preset: str, today: date) -> DateRange | None:
    try:
        return resolve_range(TimeRange.model_validate({"preset": preset}), today)
    except QueryError:
        return None


def expectation(result: TrialResult, scope: str) -> dict[str, Any]:
    """把试跑的查询转成回归题的期望。无法表达时抛出 ValueError。"""

    spec = result.query
    if result.status != "succeeded" or not spec:
        raise ValueError(f"试跑没有得到结果：{result.text or result.status}")
    span = DateRange.model_validate(spec["time_range"])
    preset = result.preset
    if preset is None and result.today and result.today != SUITE_TODAY:
        preset = next((p for p in PRESETS if _range(p, result.today) == span), None)
    if preset:
        moved = _range(preset, SUITE_TODAY)
        if moved is None:
            raise ValueError("回归集的日期下这个时间段没有数据")
        span = moved
    if span.end >= SUITE_TODAY:
        raise ValueError("回归集的数据只到 2026-12-29，请把提问改写成相对时间")

    where = {f["dimension"]: list(f["value"]) for f in spec.get("filters") or []}
    dims = list(spec.get("dimensions") or [])
    if scope != "all":
        where.pop(REGION, None)
        dims = [d for d in dims if d != REGION]
    expect: dict[str, Any] = {"metrics": list(spec["metrics"])}
    if dims:
        expect["dims"] = dims
    if where:
        expect["where"] = where
    expect |= {"start": span.start.isoformat(), "end": span.end.isoformat()}
    if TIME in dims and spec.get("time_grain", "day") != "day":
        expect["grain"] = spec["time_grain"]
    if spec.get("compare"):
        expect["compare"] = True
    limit = spec.get("limit", 100)
    orders = spec.get("order_by") or []
    if limit < 100 and dims:
        if orders:
            by, order = orders[0]["field"], orders[0].get("direction", "desc")
        else:
            by, order = ("time", "asc") if TIME in dims else (spec["metrics"][0], "desc")
        if by not in spec["metrics"]:
            raise ValueError("回归题只支持按指标排序取前几名")
        expect["rank"] = {"by": by, "order": order, "top": limit}
    return expect


def suite_user(scope: str) -> str:
    return "hq" if scope == "all" else scope


def needs_notice(expect: dict[str, Any]) -> bool:
    span = DateRange.model_validate({"start": expect["start"], "end": expect["end"]})
    first = span.previous().start if expect.get("compare") else span.start
    return first < SUITE_START
