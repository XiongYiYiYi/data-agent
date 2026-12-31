"""把生成的数据写入 PostgreSQL。"""

from datetime import datetime, time
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from simulator.extend import Origin, save_origin
from simulator.generate import CN_TZ, COLUMNS, Dataset


def is_empty(conn: psycopg.Connection[Any]) -> bool:
    row = conn.execute("SELECT NOT EXISTS (SELECT 1 FROM biz.regions)").fetchone()
    return bool(row and row[0])


def load(conn: psycopg.Connection[Any], data: Dataset) -> None:
    """在调用方的事务里清空并重写模拟数据，同时重置业务时钟。"""

    # 旧数据上的检测结果作废。先锁时钟行，与巡检写入互斥。
    # 与追加数据互斥，加锁顺序保持一致。
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('simulator-load'))")
    conn.execute("SELECT 1 FROM app.clock FOR UPDATE")
    conn.execute("DELETE FROM app.clock_advances")
    conn.execute("DELETE FROM app.task_requests")
    conn.execute("DELETE FROM app.intervention_events")
    conn.execute("DELETE FROM app.effect_checks")
    conn.execute("DELETE FROM eval.intervention_truth")
    conn.execute(
        "INSERT INTO app.data_loads (id, loaded_at) VALUES (1, clock_timestamp())"
        " ON CONFLICT (id) DO UPDATE SET loaded_at = EXCLUDED.loaded_at"
    )
    conn.execute("DELETE FROM app.tasks")
    conn.execute("DELETE FROM app.anomalies")
    names = [sql.Identifier(*name.split(".")) for name in COLUMNS]
    conn.execute(sql.SQL("TRUNCATE {}").format(sql.SQL(", ").join(names)))
    with conn.cursor() as cur:
        for (name, columns), ident in zip(COLUMNS.items(), names, strict=True):
            statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
                ident, sql.SQL(", ").join(map(sql.Identifier, columns))
            )
            with cur.copy(statement) as copy:
                for row in data.tables[name]:
                    copy.write_row([Jsonb(v) if isinstance(v, dict) else v for v in row])
    save_origin(conn, Origin(data.seed, data.today, data.days, data.scale, data.scenario))
    conn.execute(
        """
        INSERT INTO app.clock (id, current_date_cn, version, last_advance_key, updated_at)
        VALUES (1, %s, 1, NULL, %s)
        ON CONFLICT (id) DO UPDATE SET current_date_cn = EXCLUDED.current_date_cn,
            version = app.clock.version + 1, last_advance_key = NULL,
            updated_at = EXCLUDED.updated_at
        """,
        (data.today, datetime.combine(data.today, time(), CN_TZ)),
    )
