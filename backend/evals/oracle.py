"""用独立 SQL 计算标准答案。

不引用语义层的定义和编译器：把各类事实拼成一条明细流，再一次聚合。
不涉及商品时，成交额和订单数取自订单表，与语义层使用的明细表互相印证。
"""

import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import psycopg

from app.infra.db import READ_ROLES, role_url
from app.infra.settings import Settings
from evals.suite import CHANNELS, METRICS, Expect

# 基础量 -> (来源, 聚合式)
BASES = {
    "gmv": ("sale", "sum(amount)"),
    "paid_orders": ("sale", "count(DISTINCT order_id)"),
    "units_sold": ("item", "sum(qty)"),
    "visitors": ("visit", "sum(qty)"),
    "refund_amount": ("refund", "sum(amount)"),
    "ad_spend": ("ad", "sum(amount)"),
}
RATIOS = {
    "aov": ("gmv", "paid_orders"),
    "conversion_rate": ("paid_orders", "visitors"),
    "refund_rate": ("refund_amount", "gmv"),
    "ad_roi": ("gmv", "ad_spend"),
}
_CHANNEL = "CASE channel " + " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in CHANNELS.items())


@dataclass(frozen=True)
class Query:
    metrics: tuple[str, ...]
    dims: tuple[str, ...]
    start: date
    end: date
    where: Mapping[str, Sequence[str]] = field(default_factory=dict)
    grain: str = "day"
    compare: bool = False

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def previous(self) -> tuple[date, date]:
        shift = timedelta(days=self.days)
        return self.start - shift, self.end - shift

    @classmethod
    def of(cls, e: Expect) -> "Query":
        return cls(tuple(e.metrics), tuple(e.dims), e.start, e.end, e.where, e.grain, e.compare)


def _sources(q: Query) -> list[str]:
    by_product = bool({*q.dims, *q.where} & {"category", "product"})
    needed: list[str] = []
    for m in q.metrics:
        for b in RATIOS.get(m, (m,)):
            kind = BASES[b][0]
            if kind == "sale" and by_product:
                kind = "item"
            if kind not in needed:
                needed.append(kind)
    return needed


_STREAMS = {
    "sale": "SELECT 'sale' AS kind, paid_date AS d, region_id, channel, NULL::int AS product_id,"
    " order_id, paid_amount AS amount, 0 AS qty FROM biz.orders WHERE status = 'paid'",
    "item": "SELECT 'item' AS kind, paid_date AS d, region_id, channel, product_id,"
    " order_id, paid_amount AS amount, quantity AS qty FROM biz.order_items"
    " WHERE paid_date IS NOT NULL",
    "refund": "SELECT 'refund' AS kind, completed_date AS d, region_id, channel, product_id,"
    " NULL::bigint AS order_id, refund_amount AS amount, 0 AS qty FROM biz.refunds"
    " WHERE status = 'completed'",
    "visit": "SELECT 'visit' AS kind, stat_date AS d, region_id, channel, NULL::int AS product_id,"
    " NULL::bigint AS order_id, 0::numeric AS amount, visitors AS qty FROM biz.traffic_daily",
    "ad": "SELECT 'ad' AS kind, stat_date AS d, region_id, channel, NULL::int AS product_id,"
    " NULL::bigint AS order_id, spend_amount AS amount, 0 AS qty FROM biz.ad_spend_daily",
}
_COLUMNS = {
    "region": "g.name",
    "channel": "s.channel",
    "category": "p.category",
    "product": "p.name",
}


def _bucket(expr: str, grain: str) -> str:
    match grain:
        case "week":
            return f"({expr} - (extract(isodow FROM {expr})::int - 1))"
        case "month":
            return f"({expr} - (extract(day FROM {expr})::int - 1))"
    return expr


def build_sql(q: Query) -> tuple[str, dict[str, Any]]:
    """返回查询语句和参数。结果列出全部分组，不截断。"""

    kinds = _sources(q)
    first = q.previous[0] if q.compare else q.start
    params: dict[str, Any] = {"first": first, "start": q.start, "end": q.end, "n": q.days}
    aligned = "(CASE WHEN s.d < %(start)s THEN s.d + %(n)s::int ELSE s.d END)"
    cols = {d: _bucket(aligned, q.grain) if d == "time" else _COLUMNS[d] for d in q.dims}
    shown = {d: f"k.{d}" for d in q.dims}
    if "channel" in shown:
        shown["channel"] = _CHANNEL.replace("channel", "k.channel") + " END"

    stream = " UNION ALL ".join(_STREAMS[k] for k in kinds)
    joins = " JOIN biz.regions g ON g.region_id = s.region_id"
    if {*q.dims, *q.where} & {"category", "product"}:
        joins += " JOIN biz.v_products p ON p.product_id = s.product_id"
    where = ["s.d >= %(first)s", "s.d <= %(end)s"]
    for d, values in q.where.items():
        where.append(f"{_COLUMNS[d]} = ANY(%(w_{d})s)")
        params[f"w_{d}"] = list(values)

    bases = list(dict.fromkeys(b for m in q.metrics for b in RATIOS.get(m, (m,))))
    periods = [("", "s.d >= %(start)s")]
    if q.compare:
        periods.append(("__previous", "s.d < %(start)s"))
    aggs = []
    for suffix, cond in periods:
        for b in bases:
            kind, agg = BASES[b]
            if kind == "sale" and "item" in kinds:
                kind = "item"
            only = f"FILTER (WHERE s.kind = '{kind}' AND {cond})"
            aggs.append(f"coalesce({agg} {only}, 0) AS {b}{suffix}")

    keys = [f"{c} AS {d}" for d, c in cols.items()]
    inner = f"SELECT {', '.join([*keys, *aggs])} FROM ({stream}) s{joins}"
    inner += " WHERE " + " AND ".join(where)
    if q.dims:
        inner += " GROUP BY " + ", ".join(cols.values())
    source = f"({inner}) k"
    if q.dims == ("time",):
        step = {"day": "1 day", "week": "7 days", "month": "1 month"}[q.grain]
        series = (
            f"SELECT x::date AS time FROM generate_series("
            f"({_bucket('%(start)s::date', q.grain)})::timestamp,"
            f" %(end)s::timestamp, interval '{step}') x"
        )
        filled = ", ".join(f"coalesce(a.{b}{s}, 0) AS {b}{s}" for s, _ in periods for b in bases)
        source = f"(SELECT t.time, {filled} FROM ({series}) t LEFT JOIN ({inner}) a USING (time)) k"

    out = [f'{shown[d]} AS "{d}"' for d in q.dims]
    for suffix, _ in periods:
        for m in q.metrics:
            if m in RATIOS:
                num, den = RATIOS[m]
                expr = f"k.{num}{suffix}::numeric / nullif(k.{den}{suffix}, 0)"
            else:
                expr = f"k.{m}{suffix}"
            out.append(f'{expr} AS "{m}{suffix}"')
    return f"SELECT {', '.join(out)} FROM {source}", params


def delta(metric: str, now: Any, before: Any) -> Decimal | None:
    if now is None or before is None:
        return None
    now, before = Decimal(now), Decimal(before)
    if METRICS[metric][1] == "ratio":
        return now - before
    return now / before - 1 if before else None


class Oracle:
    """按数据范围持有只读连接，范围由数据库行级安全限定。"""

    def __init__(self, settings: Settings, stack: ExitStack) -> None:
        self._settings = settings
        self._stack = stack
        self._conns: dict[str, psycopg.Connection[Any]] = {}
        self._cache: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def fetch(self, scope: str, sql: str, params: dict[str, Any] | None = None) -> list[dict]:
        conn = self._conns.get(scope)
        if conn is None:
            base = self._settings.database_url.replace("+psycopg", "")
            url = role_url(self._settings, READ_ROLES[scope], base)
            conn = self._stack.enter_context(
                psycopg.connect(url.render_as_string(hide_password=False), autocommit=True)
            )
            conn.execute("SET default_transaction_read_only = on")
            conn.execute("SET statement_timeout = '30s'")
            self._conns[scope] = conn
        cur = conn.execute(sql.encode(), params)
        names = [c.name for c in cur.description or []]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]

    def answer(self, scope: str, q: Query) -> list[dict[str, Any]]:
        with self._lock:
            return self._answer(scope, q)

    def _answer(self, scope: str, q: Query) -> list[dict[str, Any]]:
        sql, params = build_sql(q)
        key = repr((scope, sql, params))
        if key not in self._cache:
            rows = self.fetch(scope, sql, params)
            for row in rows:
                if "time" in row:
                    row["time"] = row["time"].isoformat()
                if q.compare:
                    for m in q.metrics:
                        row[f"{m}__change"] = delta(m, row[m], row[f"{m}__previous"])
            self._cache[key] = rows
        return self._cache[key]


@contextmanager
def open_oracle(settings: Settings) -> Iterator[Oracle]:
    with ExitStack() as stack:
        yield Oracle(settings, stack)
