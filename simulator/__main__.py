"""命令行入口：uv run python -m simulator"""

import argparse
import os
from datetime import date

import psycopg

from simulator.generate import DEFAULT_DAYS, DEFAULT_SEED, DEFAULT_TODAY, SCENARIOS, generate
from simulator.load import is_empty, load

DEFAULT_URL = "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent"


def main() -> None:
    parser = argparse.ArgumentParser(description="生成模拟数据并写入数据库")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--today", type=date.fromisoformat, default=DEFAULT_TODAY)
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument(
        "--scenario",
        choices=SCENARIOS,
        default="default",
        help="default 为默认的四个异常，campaign 只有活动变化，clean 没有异常",
    )
    parser.add_argument("--if-empty", action="store_true", help="已有数据时跳过")
    args = parser.parse_args()

    url = os.environ.get("DATABASE_URL", DEFAULT_URL).replace(
        "postgresql+psycopg://", "postgresql://"
    )
    with psycopg.connect(url) as conn:
        # 多个进程同时灌数时排队，后到的能看到先写入的数据。
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('simulator-load'))")
        if args.if_empty and not is_empty(conn):
            print("已有模拟数据，跳过生成。")
            return
        data = generate(args.seed, args.today, args.days, args.scale, scenario=args.scenario)
        load(conn, data)
    for name, rows in data.tables.items():
        print(f"{name}: {len(rows)} 行")


if __name__ == "__main__":
    main()
