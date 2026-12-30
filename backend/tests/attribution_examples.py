"""读取归因规格的手算例子。"""

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES: dict[str, list[dict[str, Any]]] = yaml.safe_load(
    (Path(__file__).parent / "fixtures" / "attribution_examples.yaml").read_text("utf-8")
)


def days_between(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def daily_values(case: dict[str, Any]) -> dict[str, dict[date, float]]:
    """展开例子里的逐日数据。"""

    fill = case.get("fill")
    if not fill:
        return case.get("daily", {})
    start = case["period"][0]
    window = days_between(start - timedelta(days=28), start - timedelta(days=1))
    return {"gmv": {d: fill["weekday_gmv"].get(d.weekday(), fill["gmv"]) for d in window}}
