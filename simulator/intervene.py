"""干预事件的隐藏效果。真实效果只由种子和对象决定，后端看不到。"""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from simulator.generate import CATALOG, CHANNELS, Anomaly, Effects

ACTION_FOR = {
    "stockout": "restock",
    "ad_cut": "adjust_budget",
    "quality_issue": "investigate_quality",
}
OUTCOMES = ("effective", "delayed", "ineffective", "rebound")
PRODUCTS = {name: i for i, (name, _, _) in enumerate(CATALOG, 1)}
# 自然回升给计数类指标带来的增量，按正常水平的比例计。
REBOUND_LIFT = {"stockout": 0.6, "ad_cut": 0.4}


@dataclass(frozen=True)
class Intervention:
    event_id: str
    region: str
    object_type: str
    # 渠道编号或商品名称。
    object_id: str
    action: str
    params: dict[str, Any]
    day: date

    @property
    def target(self) -> str:
        if self.object_type == "product":
            return str(PRODUCTS.get(self.object_id, ""))
        return self.object_id


@dataclass(frozen=True)
class Hidden:
    outcome: str
    delay: int = 0
    # 自然回升是否同时作用于同区域的同类对象。
    shared: bool = False


def check_overrides(overrides: Any) -> None:
    """overrides 形如 {"stockout": {"outcome": "delayed", "delay": 4}}，供调试和评测指定效果。"""

    if not isinstance(overrides, dict):
        raise ValueError("overrides 必须是对象")
    for kind, forced in overrides.items():
        if kind not in ACTION_FOR or not isinstance(forced, dict):
            raise ValueError(f"overrides 不支持 {kind}")
        if forced.get("outcome") not in OUTCOMES:
            raise ValueError(f"未知的效果 {forced.get('outcome')}")
        delay = forced.get("delay", 3)
        if (
            set(forced) - {"outcome", "delay", "shared"}
            or type(delay) is not int
            or not 1 <= delay <= 60
            or not isinstance(forced.get("shared", False), bool)
        ):
            raise ValueError(f"{kind} 的配置不合法：delay 为 1–60，shared 为布尔值")


def hidden_for(seed: int, a: Anomaly, overrides: dict[str, Any] | None = None) -> Hidden:
    """60% 立即有效，20% 延迟 3–5 天，10% 无效，10% 无效但自然回升。"""

    rng = random.Random(f"{seed}:outcome:{a.kind}:{a.region}:{a.object_id}")
    roll = rng.random()
    delay = rng.randint(3, 5)
    # 退款率的对照对象本来就低，没有同步回落的空间。
    shared = rng.random() < 0.75 and a.kind in REBOUND_LIFT
    outcome = OUTCOMES[0 if roll < 0.6 else 1 if roll < 0.8 else 2 if roll < 0.9 else 3]
    forced = (overrides or {}).get(a.kind)
    if forced:
        outcome = forced["outcome"]
        delay = forced.get("delay", delay)
        shared = forced.get("shared", shared) and a.kind in REBOUND_LIFT
    return Hidden(
        outcome,
        delay if outcome == "delayed" else 0,
        shared if outcome == "rebound" else False,
    )


def _cents(value: Any) -> int:
    return round(float(value) * 100)


def plan_effects(
    seed: int,
    anomalies: list[Anomaly],
    events: list[Intervention],
    overrides: dict[str, Any] | None = None,
) -> Effects:
    check_overrides({} if overrides is None else overrides)
    fx = Effects()
    hidden = {}
    seen: set[tuple[str, str, str]] = set()
    for i, a in enumerate(anomalies, 1):
        if a.kind not in ACTION_FOR:
            continue
        h = hidden[a.kind, a.region, a.object_id] = (i, hidden_for(seed, a, overrides))
        if h[1].outcome == "rebound":
            _rebound(fx, a, h[1].shared)

    kinds = {v: k for k, v in ACTION_FOR.items()}
    for e in sorted(events, key=lambda e: (e.day, e.event_id)):
        key = (kinds[e.action], e.region, e.target)
        if e.action == "adjust_budget" and e.target in CHANNELS and "budgetTarget" in e.params:
            changes = fx.budgets.setdefault((e.region, e.target), [])
            if not changes or changes[-1][0] < e.day:
                changes.append((e.day, _cents(e.params["budgetTarget"])))
        number, h = hidden.get(key, (None, Hidden("ineffective")))
        repeat = key in seen
        seen.add(key)
        since = None
        if key in fx.recovered:
            # 更早的干预已经治好这个异常，这一次不再起作用。
            h = Hidden("ineffective")
        elif h.outcome in ("effective", "delayed"):
            since = fx.recovered[key] = e.day + timedelta(days=h.delay)
            if e.action == "restock" and e.params.get("quantity"):
                fx.restock[e.region, int(e.target), since] = int(e.params["quantity"])
        fx.truth.append(
            {
                "event_id": e.event_id,
                "anomaly_id": number,
                "outcome": h.outcome,
                "delay_days": h.delay,
                "recovered_on": since,
                "params": {"shared": h.shared, "matched": number is not None, "repeat": repeat},
            }
        )
    return fx


def _rebound(fx: Effects, a: Anomaly, shared: bool) -> None:
    if a.kind == "quality_issue":
        fx.eased.add((a.region, int(a.object_id)))
        return
    lift = REBOUND_LIFT[a.kind]
    if a.kind == "ad_cut":
        for channel in CHANNELS if shared else (a.object_id,):
            fx.traffic[a.region, channel] = lift
        return
    target = int(a.object_id)
    group = CATALOG[target - 1][1]
    for i, (_, category, _) in enumerate(CATALOG, 1):
        if i == target or (shared and category == group):
            fx.demand[a.region, i] = lift
