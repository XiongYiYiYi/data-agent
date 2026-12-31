"""拆解和归因条件校验，使用归因规格的手算例子。"""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.modules.analysis.attribution import UnsupportedError, parse_request
from app.modules.analysis.decompose import (
    RATIO_PARTS,
    Pair,
    decompose,
    is_small,
    lmdi,
    metric_values,
    midpoint,
    ratio_group,
    split_dims,
    total_of,
)
from app.modules.identity.catalog import Identity
from app.modules.semantic.catalog import load_catalog
from app.modules.semantic.query import QueryError, ScopeError
from tests.attribution_examples import EXAMPLES

TODAY = date(2026, 12, 30)
HQ = Identity("hq", "总部", "headquarters")
EAST = Identity("east", "华东", "region", "east")


def cases(name: str) -> Any:
    return pytest.mark.parametrize("case", EXAMPLES[name], ids=lambda c: c["id"])


def D(v: Any) -> Decimal:
    return Decimal(str(v))


def totals(factors: list[str], xs: list[Any]) -> dict[str, Decimal]:
    if factors[0] == "units_sold":
        units, price = D(xs[0]), D(xs[1] or 0)
        return {"units_sold": units, "gmv": units * price}
    visitors, cvr, aov = (D(x or 0) for x in xs)
    orders = visitors * cvr
    return {"visitors": visitors, "paid_orders": orders, "gmv": orders * aov}


def group(metric: str, g: list[Any]) -> Pair:
    num, den = RATIO_PARTS[metric]
    return Pair({num: D(g[0]), den: D(g[1])}, {num: D(g[2]), den: D(g[3])})


def gmv(a: Any, b: Any) -> Pair:
    return Pair({"gmv": D(a)}, {"gmv": D(b)})


@cases("lmdi")
def test_lmdi(case: dict[str, Any]) -> None:
    expect = case["expect"]
    parts, zero = lmdi(case["base"], case["current"])
    assert zero == expect["zero"]
    assert parts == pytest.approx(expect["parts"], abs=0.005)

    pair = Pair(totals(case["factors"], case["base"]), totals(case["factors"], case["current"]))
    result = decompose("gmv", pair, {}, by_units=case["factors"][0] == "units_sold")
    assert [f.key for f in result.factors] == case["factors"]
    assert result.zero == expect["zero"]
    assert result.change == pytest.approx(expect["total"])
    assert [f.value for f in result.factors] == pytest.approx(expect["parts"], abs=0.005)


def test_lmdi_zero_cases() -> None:
    assert lmdi([0, None], [0, None], (0, 0)) == ([0, 0], True)
    # 访客为零却有订单，总变化记在访客数上。
    pair = Pair(
        {"visitors": D(100), "paid_orders": D(10), "gmv": D(500)},
        {"visitors": D(0), "paid_orders": D(4), "gmv": D(200)},
    )
    result = decompose("gmv", pair, {})
    assert result.zero and [f.value for f in result.factors] == [-300, 0, 0]


def test_additive_contribution() -> None:
    groups = {"channel": {"App": gmv(100, 90), "网页": gmv(50, 120)}}
    result = decompose("gmv", total_of(groups["channel"]), groups)
    (split,) = result.dimensions
    assert [(r.name, r.before, r.after, r.value) for r in split.rows] == [
        ("网页", 50, 120, 70),
        ("App", 100, 90, -10),
    ]


@cases("midpoint")
def test_midpoint(case: dict[str, Any]) -> None:
    expect = case["expect"]
    groups = {k: group("refund_rate", g) for k, g in case["groups"].items()}
    splits, rest = midpoint([ratio_group("refund_rate", p) for p in groups.values()])
    for name, s in zip(groups, splits, strict=True):
        assert s.mix == pytest.approx(expect["groups"][name]["mix"], abs=1e-9)
        assert s.rate == pytest.approx(expect["groups"][name]["rate"], abs=1e-9)
    assert rest == pytest.approx(expect.get("unallocated", 0), abs=1e-9)

    result = decompose("refund_rate", total_of(groups), {"product": groups})
    assert (result.before, result.after) == pytest.approx((expect["base"], expect["current"]))
    keys = [f.key for f in result.factors]
    assert keys == ["mix", "rate", *(["unallocated"] if "unallocated" in expect else [])]
    assert sum(f.value for f in result.factors) == pytest.approx(result.change)


def test_midpoint_edges() -> None:
    splits, rest = midpoint(
        [
            ratio_group("refund_rate", group("refund_rate", g))
            for g in ([1, 10, 2, 10], [3, 0, 5, 0])
        ]
    )
    assert (splits[1].mix, splits[1].rate) == (0, 0)
    assert rest == pytest.approx(0.2)
    assert metric_values("conversion_rate", group("conversion_rate", [0, 0, 1, 10])) is None


def test_main_dimension() -> None:
    m = "conversion_rate"
    mixed = {"a": group(m, [300, 6000, 160, 4000]), "b": group(m, [80, 4000, 60, 6000])}
    total = total_of(mixed)
    flat = {"x": total}
    result = decompose(m, total, {"region": flat, "channel": mixed})
    assert result.main == "channel" and result.dimensions[0].dimension == "channel"
    assert decompose(m, total, {"channel": mixed, "region": mixed}).main == "region"
    alone = decompose(m, total, {})
    assert [(f.key, f.value) for f in alone.factors] == [("rate", pytest.approx(-0.016))]


def test_missing_rate_is_blank() -> None:
    groups = {
        "a": group("refund_rate", [400, 8000, 500, 10000]),
        "b": group("refund_rate", [200, 2000, 300, 0]),
    }
    result = decompose("refund_rate", total_of(groups), {"product": groups})
    row = next(r for r in result.dimensions[0].rows if r.name == "b")
    assert (row.before, row.after) == (0.1, None)


def test_split_dims() -> None:
    assert split_dims("gmv", set()) == ["region", "channel", "product"]
    assert split_dims("conversion_rate", {"region"}) == ["channel"]
    assert split_dims("refund_rate", {"product", "category"}) == ["region", "channel"]


@cases("small_change")
def test_small_change(case: dict[str, Any]) -> None:
    assert is_small(case["metric"], D(case["base"]), D(case["current"])) == case["small"]


def parse(who: Identity = HQ, **raw: Any) -> Any:
    return parse_request(load_catalog(), {"metrics": ["gmv"], **raw}, who, TODAY)


def test_parse_request() -> None:
    r = parse(filters=[{"dimension": "channel", "value": "app"}], dimensions=["region"])
    assert (r.period.start, r.period.end) == (date(2026, 12, 23), date(2026, 12, 29))
    assert r.filters == {"channel": "App"}
    assert parse(**r.as_query()) == r
    assert parse(EAST, filters=[{"dimension": "region", "value": "华东"}]).filters == {}


@pytest.mark.parametrize(
    "raw",
    [
        {"metrics": ["aov"]},
        {"metrics": ["profit"]},
        {"time_range": {"start": "2024-01-01", "end": "2026-01-01"}},
        {"metrics": ["gmv", "refund_rate"]},
        {"time_range": {"preset": "last_30_days"}},
        {"filters": [{"dimension": "region", "op": "in", "value": ["华东", "华南"]}]},
        {
            "metrics": ["conversion_rate"],
            "filters": [{"dimension": "product", "value": "空气炸锅"}],
        },
    ],
)
def test_unsupported(raw: dict[str, Any]) -> None:
    with pytest.raises(UnsupportedError, match="归因"):
        parse(**raw)


def test_invalid_and_forbidden() -> None:
    with pytest.raises(QueryError):
        parse(filter=[])
    with pytest.raises(ScopeError):
        parse(EAST, dimensions=["region"])
    with pytest.raises(ScopeError):
        parse(EAST, metrics=["aov"], filters=[{"dimension": "region", "value": "华南"}])
