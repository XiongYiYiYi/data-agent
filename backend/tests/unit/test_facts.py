"""结论要点的生成与校验，以及澄清候选项。"""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.modules.analysis.clarify import candidates, compatible, executable, fill, pin_time
from app.modules.report.answer import CheckError
from app.modules.report.facts import (
    MAX_FACTS,
    MAX_PICKS,
    Fact,
    build_facts,
    check_fact,
    compose,
    default_picks,
    needs_choice,
    pick,
)
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.compiler import ALL_REGIONS, Scope, plan_query
from app.modules.semantic.query import ScopeError, parse_query
from app.modules.semantic.service import QueryResult, change

CATALOG = load_catalog()
TODAY = date(2026, 12, 30)
WEEK = {"start": "2026-12-21", "end": "2026-12-27"}


def result(
    rows: list[dict[str, Any]],
    metrics: tuple[str, ...] = ("gmv",),
    dims: tuple[str, ...] = ("region",),
    truncated: bool = False,
    **kw: Any,
) -> QueryResult:
    spec = parse_query(
        {"metrics": list(metrics), "dimensions": list(dims), "time_range": WEEK, **kw}
    )
    plan = plan_query(CATALOG, spec, ALL_REGIONS, TODAY)
    return QueryResult(plan, tuple(rows[0]), rows, truncated, "", date(2026, 12, 29))


def regions(*values: Any, **kw: Any) -> QueryResult:
    names = ["华东", "华南", "华北", "西南", "华中", "西北"]
    rows = [
        {"region": n, "gmv": None if v is None else Decimal(v)}
        for n, v in zip(names, values, strict=False)
    ]
    return result(rows, **kw)


def series(*values: Any, metric: str = "gmv", step: int = 1, **kw: Any) -> QueryResult:
    first = date(2026, 12, 21) if step == 1 else date(2026, 12, 7)
    rows = [
        {"time": first + timedelta(days=i * step), metric: Decimal(v)} for i, v in enumerate(values)
    ]
    return result(rows, (metric,), ("time",), **kw)


def compared() -> QueryResult:
    data = [("华东", 300, 200), ("华南", 100, 200), ("华北", 50, 0)]
    rows = [
        {
            "region": n,
            "gmv": Decimal(c),
            "gmv__previous": Decimal(p),
            "gmv__change": change(c, p, "money"),
        }
        for n, c, p in data
    ]
    return result(rows, compare="previous_period")


def facts_of(res: QueryResult, data_start: date | None = None) -> dict[str, Fact]:
    facts = build_facts(CATALOG, res, data_start)
    # 生成的每条要点都必须通过校验。
    compose(CATALOG, res, facts, data_start=data_start)
    return {f.kind: f for f in reversed(facts)}


def test_extremes_and_changes() -> None:
    res = compared()
    facts = facts_of(res)
    assert facts["max"].text == "GMV最高的是 华东，为 300.00元，环比上升 50.00%（上期 200.00元）"
    assert facts["min"].text == "GMV最低的是 华北，为 50.00元（上期 0.00元，无法计算环比）"
    assert facts["rise"].subject == "华东" and facts["drop"].subject == "华南"
    text = compose(CATALOG, res, [facts["drop"]], caution=True)
    assert text.startswith("2026-12-21 至 2026-12-27，全部区域：GMV环比降幅最大的是 华南")
    assert text.endswith("请谨慎看待。")


@pytest.mark.parametrize(
    ("values", "kind"),
    [
        ((1, 2, 3, 4), "up"),
        ((4, 3, 2, 1), "down"),
        ((2, 5, 2), "flat"),
        ((5, 100, 1, 6), "mixed"),
        ((100, 1, 1, 101), "mixed"),
        ((1, 100, 100, 2), "mixed"),
        ((100, 100, 101, 101), "mixed"),
    ],
)
def test_trend(values: tuple[int, ...], kind: str) -> None:
    res = series(*values)
    found = set(facts_of(res)) & {"up", "down", "flat", "mixed"}
    assert found == {kind}
    # 行的顺序不影响趋势判断。
    res.rows.reverse()
    assert set(facts_of(res)) & {"up", "down", "flat", "mixed"} == found


def test_truncated_ranking() -> None:
    facts = facts_of(regions(30, 20, 10, truncated=True, limit=3))
    assert facts["max"].text.startswith("GMV最高的是 华东") and "min" not in facts
    asc = [{"field": "gmv", "direction": "asc"}]
    facts = facts_of(regions(10, truncated=True, limit=1, order_by=asc))
    assert facts["min"].text == "GMV最低的是 华东，为 10.00元"
    by_name = [{"field": "region", "direction": "asc"}]
    facts = facts_of(regions(10, 20, truncated=True, order_by=by_name))
    assert facts["max"].text.startswith("在返回的结果中，")
    cut = series(30, 20, truncated=True, order_by=[{"field": "gmv", "direction": "desc"}])
    assert "down" not in facts_of(cut)


def test_ties_nulls_and_single_row() -> None:
    assert facts_of(regions(30, 30, 10))["max"].text == (
        "GMV并列最高的有 华东 等 2 项，其中 华东 为 30.00元"
    )
    assert set(facts_of(regions(10, 10))) == {"value"}
    assert set(facts_of(regions(10))) == {"value"}
    rows = [{"region": "华东", "aov": None}, {"region": "华南", "aov": Decimal(5)}]
    res = result(rows, ("aov",))
    assert [f.text for f in build_facts(CATALOG, res)] == [
        "华东 的客单价无法计算",
        "华南 的客单价为 5.00元",
    ]
    facts_of(res)


def test_incomplete_periods_excluded() -> None:
    span = {"start": "2026-12-09", "end": "2026-12-29"}
    res = series(1, 50, 60, 2, step=7, time_range=span, time_grain="week")
    facts = facts_of(res)
    assert facts["up"].text == (
        "仅看完整周期，GMV整体上升，从 2026-12-14当周 的 50.00元 到 2026-12-21当周 的 60.00元"
    )
    assert facts["value"].text.endswith("（该周期数据不完整）")
    facts = facts_of(series(0, 0, 30, 20), date(2026, 12, 23))
    assert "down" in facts and facts["min"].subject == "2026-12-24"
    months = [{"time": date(2026, m, 1), "gmv": Decimal(m)} for m in (10, 11, 12)]
    res = result(
        months,
        dims=("time",),
        time_grain="month",
        time_range={"start": "2026-10-01", "end": "2026-12-20"},
    )
    assert facts_of(res)["up"].subject == "2026-11-01当月"


def test_odd_names_pass() -> None:
    rows = [
        {"product": "最高级(环比) T恤+", "gmv": Decimal(9)},
        {"product": "GMV 为 1元", "gmv": Decimal(3)},
        {"product": "整体上升", "gmv": Decimal(5)},
    ]
    facts_of(result(rows, dims=("product",)))


def test_selection() -> None:
    res = regions(60, 50, 40, 30, 20)
    facts = build_facts(CATALOG, res)
    assert needs_choice(facts, res) and len(default_picks(facts, res)) == 4
    assert pick(facts, ["f3", "f1", "f3"]) == [facts[2], facts[0]]
    assert len(pick(facts, [f.id for f in facts]) or []) <= MAX_PICKS
    small = regions(2, 1)
    assert not needs_choice(build_facts(CATALOG, small), small)

    metrics = tuple(CATALOG.metrics)
    rows: list[dict[str, Any]] = []
    for i in range(6):
        row: dict[str, Any] = {"region": f"区{i}"}
        for m in metrics:
            cur, prev = Decimal(i + 2), Decimal(4)
            row |= {m: cur, f"{m}__previous": prev, f"{m}__change": change(cur, prev, "money")}
        rows.append(row)
    wide = result(rows, metrics, compare="previous_period")
    facts = build_facts(CATALOG, wide)
    assert len(facts) == MAX_FACTS
    assert [f.metric for f in default_picks(facts, wide)] == list(metrics)
    compose(CATALOG, wide, facts)


def _rejects(res: QueryResult, fact: Fact) -> None:
    with pytest.raises(CheckError):
        check_fact(CATALOG, res, fact)


def test_check_correspondence() -> None:
    res = result(
        [
            {"region": "华东", "gmv": Decimal(30), "paid_orders": 3},
            {"region": "华南", "gmv": Decimal(20), "paid_orders": 2},
            {"region": "华北", "gmv": Decimal(10), "paid_orders": 1},
        ],
        ("gmv", "paid_orders"),
    )
    fact = facts_of(res)["value"]
    assert fact.text == "华南 的GMV为 20.00元"
    _rejects(res, replace(fact, text="华东 的GMV为 20.00元"))
    _rejects(res, replace(fact, text="华南 的GMV为 30.00元"))
    _rejects(res, replace(fact, text="华南 的支付订单数为 20.00元"))
    _rejects(res, replace(fact, text=fact.text + "，表现最高"))
    _rejects(res, replace(fact, metric="paid_orders"))
    _rejects(res, replace(fact, metric="aov"))
    _rejects(res, replace(fact, row=0, subject="华东"))
    _rejects(res, replace(fact, row=9))


def test_check_claims() -> None:
    res = compared()
    facts = facts_of(res)
    high, low = facts["max"], facts["min"]
    _rejects(res, replace(high, text=high.text.replace("最高", "最低")))
    _rejects(res, replace(high, kind="min", text=high.text.replace("最高", "最低")))
    _rejects(res, replace(low, kind="max", text=low.text.replace("最低", "最高")))
    _rejects(res, replace(high, text=high.text.replace("上升", "下降")))
    rise = facts["rise"]
    _rejects(res, replace(rise, kind="drop", text=rise.text.replace("增幅", "降幅")))

    line = series(1, 2, 3, 4)
    up = facts_of(line)["up"]
    _rejects(line, replace(up, text=up.text.replace("上升", "下降")))
    _rejects(line, replace(up, kind="down", text=up.text.replace("上升", "下降")))
    _rejects(line, replace(up, start=1))
    _rejects(line, replace(up, text=up.text.replace("1.00元", "9.00元")))

    cut = regions(30, 20, truncated=True)
    fake = Fact("f9", "min", "gmv", 1, "华南", "GMV最低的是 华南，为 20.00元")
    _rejects(cut, fake)


def test_candidates() -> None:
    assert candidates(CATALOG, {}, ["aov", "gmv", "aov", "bogus"], []) == ["aov", "gmv"]
    filled = candidates(CATALOG, {}, ["bogus"], ["refund_rate"])
    assert filled[0] == "refund_rate" and len(filled) == 4
    by_product = candidates(CATALOG, {"dimensions": ["product"]}, ["visitors", "gmv"], [])
    assert by_product[0] == "gmv" and "conversion_rate" not in by_product
    assert not compatible(CATALOG, {"filters": [{"dimension": "category"}]}, "ad_spend")
    assert len(candidates(CATALOG, {}, list(CATALOG.metrics), [])) == 5


def test_fill_and_executable() -> None:
    draft = {"dimensions": ["region"], "order_by": [{"field": "gmv"}]}
    # 缺时间时不擅自补默认值。
    assert not executable(CATALOG, fill(CATALOG, draft, "aov"), ALL_REGIONS, TODAY)
    draft = pin_time({**draft, "time_range": {"preset": "last_week"}}, TODAY)
    query = fill(CATALOG, draft, "aov")
    assert query == {
        "metrics": ["aov"],
        "dimensions": ["region"],
        "order_by": [{"field": "aov"}],
        "time_range": WEEK,
    }
    assert pin_time({"time_range": "上周"}, TODAY) == {"time_range": "上周"}
    assert executable(CATALOG, query, ALL_REGIONS, TODAY)
    assert not executable(CATALOG, {**query, "limit": 0}, ALL_REGIONS, TODAY)
    with pytest.raises(ScopeError):
        executable(CATALOG, query, Scope("华东"), TODAY)


def test_hidden_tie_and_early_previous() -> None:
    tied = replace(regions(30, truncated=True, limit=1), tied_at_cut=True)
    assert set(facts_of(tied)) == {"value"}
    _rejects(tied, Fact("f9", "max", "gmv", 0, "华东", "GMV最高的是 华东，为 30.00元"))

    rows = [
        {
            "time": date(2026, 12, 21 + i),
            "gmv": Decimal(20),
            "gmv__previous": Decimal(p),
            "gmv__change": change(20, p, "money"),
        }
        for i, p in enumerate((2, 10, 16))
    ]
    res = result(rows, dims=("time",), compare="previous_period")
    assert facts_of(res)["rise"].subject == "2026-12-21"
    # 对比期从 12-14 开始，12-14 早于数据起点。
    assert facts_of(res, date(2026, 12, 15))["rise"].subject == "2026-12-22"
