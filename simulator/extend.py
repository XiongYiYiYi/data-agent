"""按天追加模拟数据。已有的行不修改、不删除。"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from simulator.generate import (
    BASE_VISITORS,
    CHANNELS,
    COLUMNS,
    DEFAULT_SEED,
    MIN_DAYS,
    REGIONS,
    Extension,
    generate,
    plan_anomalies,
)
from simulator.intervene import Intervention, check_overrides, plan_effects


class ExtendError(Exception):
    """库里的数据无法续写。"""


@dataclass(frozen=True)
class Origin:
    """初始数据的生成参数。"""

    seed: int
    today: date
    days: int
    scale: float
    scenario: str


def extend(
    origin: Origin,
    until: date,
    events: list[Intervention] | None = None,
    overrides: dict[str, Any] | None = None,
) -> Extension:
    """从头重放生成过程，返回初始数据之后、until 之前每天新增的行。"""

    ext = Extension((until - origin.today).days)
    if ext.extra < 0:
        raise ExtendError("目标日期早于初始日期")
    o = origin
    anomalies = plan_anomalies(o.seed, o.today) if o.scenario == "default" else []
    due = [e for e in events or [] if o.today <= e.day < until]
    ext.effects = plan_effects(o.seed, anomalies, due, overrides)
    generate(o.seed, o.today, o.days, o.scale, scenario=o.scenario, extension=ext)
    return ext


def _one(conn: psycopg.Connection[Any], query: str, *args: Any) -> Any:
    row = conn.execute(query.encode(), args).fetchone()
    return row[0] if row else None


def _infer(biz: psycopg.Connection[Any], truth: psycopg.Connection[Any], today: date) -> Origin:
    """没有记录生成参数的旧库，从已有数据反推。"""

    first = _one(biz, "SELECT min(stat_date) FROM biz.traffic_daily")
    budget = _one(
        biz,
        "SELECT daily_budget FROM biz.ad_budgets"
        " WHERE region_id = 'east' AND channel = 'app' AND effective_from = %s",
        first,
    )
    if first is None or budget is None or (today - first).days < MIN_DAYS:
        raise ExtendError("业务数据不是由模拟器生成的")
    full = BASE_VISITORS * REGIONS["east"][1] * CHANNELS["app"][0] * 250
    scale = round(float(budget) * 100 / full, 4)
    row = truth.execute(
        "SELECT seed, anomaly_type FROM eval.ground_truth ORDER BY anomaly_id LIMIT 1"
    ).fetchone()
    seed, scenario = DEFAULT_SEED, "clean"
    if row:
        seed, scenario = row[0], "campaign" if row[1] == "campaign_change" else "default"
    return Origin(seed, today, (today - first).days, scale, scenario)


def read_origin(
    biz: psycopg.Connection[Any], truth: psycopg.Connection[Any], today: date
) -> Origin:
    row = truth.execute(
        "SELECT seed, origin_date, days, scale, scenario FROM eval.sim_runs WHERE id = 1"
    ).fetchone()
    if row:
        return Origin(*row)
    origin = _infer(biz, truth, today)
    o = origin
    # 核对最后一天的访客数，确认反推的参数正确。
    data = generate(o.seed, o.today, o.days, o.scale, scenario=o.scenario)
    last = today - timedelta(days=1)
    stored = biz.execute(
        "SELECT stat_date, region_id, channel, visitors FROM biz.traffic_daily"
        " WHERE stat_date = %s",
        (last,),
    ).fetchall()
    counts = tuple(
        _one(biz, f"SELECT count(*) FROM biz.{t}")
        for t in ("orders", "order_items", "refunds", "quality_feedback")
    )
    expected = tuple(
        len(data.tables[f"biz.{t}"])
        for t in ("orders", "order_items", "refunds", "quality_feedback")
    )
    fresh = sorted(r for r in data.tables["biz.traffic_daily"] if r[0] == last)
    if counts != expected or sorted(stored) != fresh:
        raise ExtendError("无法确定业务数据的生成参数，请重新生成模拟数据")
    save_origin(truth, origin)
    truth.commit()
    return origin


def save_origin(conn: psycopg.Connection[Any], o: Origin) -> None:
    conn.execute("DELETE FROM eval.sim_runs")
    conn.execute(
        "INSERT INTO eval.sim_runs (id, seed, origin_date, days, scale, scenario)"
        " VALUES (1, %s, %s, %s, %s, %s)",
        (o.seed, o.today, o.days, o.scale, o.scenario),
    )


def _insert(conn: psycopg.Connection[Any], name: str, rows: list[tuple[Any, ...]]) -> None:
    columns = COLUMNS[name]
    # COPY 不能写入受行级安全约束的表。
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(*name.split(".")),
        sql.SQL(", ").join(map(sql.Identifier, columns)),
        sql.SQL(", ").join(sql.Placeholder() * len(columns)),
    )
    with conn.cursor() as cur:
        cur.executemany(statement, rows)


def _events(biz: psycopg.Connection[Any], until: date) -> list[Intervention]:
    rows = biz.execute(
        "SELECT event_id, region_id, object_type, object_id, action, params, effective_date"
        " FROM app.intervention_events WHERE effective_date < %s"
        " ORDER BY effective_date, event_id",
        (until,),
    ).fetchall()
    return [Intervention(*r) for r in rows]


def _save_truth(
    truth: psycopg.Connection[Any], rows: list[dict[str, Any]], overrides: dict[str, Any]
) -> None:
    truth.execute(
        "UPDATE eval.sim_runs SET applied_overrides = %s WHERE id = 1", (Jsonb(overrides),)
    )
    for r in rows:
        truth.execute(
            "INSERT INTO eval.intervention_truth"
            " (event_id, anomaly_id, outcome, delay_days, recovered_on, params)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
            (
                r["event_id"],
                r["anomaly_id"],
                r["outcome"],
                r["delay_days"],
                r["recovered_on"],
                Jsonb(r["params"]),
            ),
        )
    truth.commit()


def append(
    biz: psycopg.Connection[Any],
    truth: psycopg.Connection[Any],
    start: date,
    until: date,
    version: int,
) -> int:
    """把数据补到 until 的前一天，返回新增的天数。重复调用不会重复写入。

    biz 使用 biz_writer，truth 使用 eval_rw。start 和 version 是推进前的时钟。
    """

    biz.execute("SELECT pg_advisory_xact_lock(hashtext('simulator-load'))")
    if _one(biz, "SELECT version FROM app.clock") != version:
        biz.rollback()
        raise ExtendError("业务数据已更新")
    origin = read_origin(biz, truth, start)
    latest = _one(biz, "SELECT max(stat_date) FROM biz.traffic_daily")
    if latest is None or latest < start - timedelta(days=1):
        raise ExtendError("业务数据与时钟不一致")
    if latest >= until - timedelta(days=1):
        biz.rollback()
        return 0
    row = truth.execute("SELECT overrides, applied_overrides FROM eval.sim_runs WHERE id = 1")
    overrides, applied = row.fetchone() or ({}, None)
    try:
        check_overrides(overrides)
    except ValueError as exc:
        raise ExtendError(str(exc)) from exc
    if applied is not None and applied != overrides:
        raise ExtendError("overrides 只能在首次推进前修改，请改回原值或重新生成模拟数据")
    ext = extend(origin, until, _events(biz, until), overrides)
    fresh = [d for d in sorted(ext.added) if d > latest]
    for name in COLUMNS:
        rows = [r for d in fresh for r in ext.added[d].get(name, [])]
        if rows:
            _insert(biz, name, rows)
    # 先写真值再提交业务数据，期间一直持有锁，不会与重新灌数交错。
    _save_truth(truth, ext.effects.truth if ext.effects else [], overrides)
    biz.commit()
    return len(fresh)
