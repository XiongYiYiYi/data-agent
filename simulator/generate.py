"""用固定随机种子生成电商业务数据和预埋异常的真值。

金额在内部一律以“分”为整数计算，输出时换成元。
"""

import random
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

CN_TZ = timezone(timedelta(hours=8))
DEFAULT_SEED = 20261230
DEFAULT_TODAY = date(2026, 12, 30)
DEFAULT_DAYS = 90
MIN_DAYS = 42
SCENARIOS = ("default", "campaign", "clean")

REGIONS = {
    "east": ("华东", 1.5),
    "south": ("华南", 1.2),
    "north": ("华北", 1.0),
    "southwest": ("西南", 0.7),
}
CHANNELS = {"app": (1.5, 0.040), "mini_program": (1.0, 0.035), "web": (0.5, 0.025)}
CATALOG = [
    ("空气炸锅", "家电", 399),
    ("电热水壶", "家电", 129),
    ("扫地机器人", "家电", 1299),
    ("羊毛大衣", "服饰", 699),
    ("纯棉T恤", "服饰", 99),
    ("运动鞋", "服饰", 359),
    ("保湿精华", "美妆", 259),
    ("防晒霜", "美妆", 119),
    ("口红", "美妆", 189),
    ("坚果礼盒", "食品", 109),
    ("挂耳咖啡", "食品", 69),
    ("有机牛奶", "食品", 79),
    ("降噪耳机", "数码", 599),
    ("充电宝", "数码", 149),
    ("机械键盘", "数码", 329),
]
BASE_VISITORS = 1500
BASE_REFUND = 0.05
BASE_FEEDBACK = 0.01
# 自然回落后的退款概率。
EASED_REFUND = 0.1
COMMON_ISSUES = [("damaged", "收到时包装破损"), ("mismatch", "与描述不符")]
# 各品类特有的质量问题，预埋的质量异常固定使用它。
DEFECTS = {
    "家电": ("malfunction", "使用中出现故障"),
    "数码": ("malfunction", "使用中出现故障"),
    "服饰": ("defect", "做工粗糙，有开线"),
    "美妆": ("defect", "使用后皮肤不适"),
    "食品": ("defect", "口感异常，疑似变质"),
}

COLUMNS: dict[str, tuple[str, ...]] = {
    "biz.regions": ("region_id", "name"),
    "biz.products": ("product_id", "name", "category", "list_price", "unit_cost"),
    "biz.orders": (
        "order_id",
        "region_id",
        "channel",
        "status",
        "paid_at",
        "paid_date",
        "paid_amount",
    ),
    "biz.order_items": (
        "order_item_id",
        "order_id",
        "region_id",
        "product_id",
        "channel",
        "paid_date",
        "quantity",
        "gross_amount",
        "paid_amount",
    ),
    "biz.refunds": (
        "refund_id",
        "order_item_id",
        "region_id",
        "product_id",
        "channel",
        "status",
        "completed_at",
        "completed_date",
        "refund_amount",
    ),
    "biz.traffic_daily": ("stat_date", "region_id", "channel", "visitors"),
    "biz.ad_spend_daily": ("stat_date", "region_id", "channel", "spend_amount"),
    "biz.ad_budgets": ("region_id", "channel", "effective_from", "daily_budget"),
    "biz.inventory_daily": ("stat_date", "region_id", "product_id", "on_hand_qty", "inbound_qty"),
    "biz.campaigns": (
        "campaign_id",
        "campaign_group",
        "region_id",
        "name",
        "kind",
        "start_date",
        "end_date",
        "channel",
        "category",
        "product_id",
    ),
    "biz.quality_feedback": (
        "feedback_id",
        "region_id",
        "product_id",
        "order_item_id",
        "feedback_date",
        "issue_type",
        "rating",
        "content",
    ),
    "eval.ground_truth": (
        "anomaly_id",
        "seed",
        "anomaly_type",
        "region_id",
        "object_type",
        "object_id",
        "start_date",
        "end_date",
        "params",
    ),
}


@dataclass(frozen=True)
class Anomaly:
    kind: str
    region: str
    object_type: str
    object_id: str
    start: date
    end: date
    params: dict[str, Any]

    def hits(self, region: str, day: date, target: str | int) -> bool:
        return (
            self.region == region
            and self.start <= day <= self.end
            and self.object_id == str(target)
        )


@dataclass
class Dataset:
    seed: int
    today: date
    anomalies: list[Anomaly]
    tables: dict[str, list[tuple[Any, ...]]] = field(
        default_factory=lambda: {name: [] for name in COLUMNS}
    )
    days: int = DEFAULT_DAYS
    scale: float = 1.0
    scenario: str = "default"


@dataclass
class Effects:
    """追加期间每天生效的干预和回升。"""

    # (异常类型, 区域, 对象) → 当天起恢复正常。
    recovered: dict[tuple[str, str, str], date] = field(default_factory=dict)
    # 恢复供货当天入库的件数。
    restock: dict[tuple[str, int, date], int] = field(default_factory=dict)
    # (区域, 渠道) → 按日期排列的新日预算（分）。
    budgets: dict[tuple[str, str], list[tuple[date, int]]] = field(default_factory=dict)
    # 需求或访客的增量，按正常水平的比例计。
    demand: dict[tuple[str, int], float] = field(default_factory=dict)
    traffic: dict[tuple[str, str], float] = field(default_factory=dict)
    eased: set[tuple[str, int]] = field(default_factory=set)
    truth: list[dict[str, Any]] = field(default_factory=list)

    def cured(self, a: Anomaly, day: date) -> bool:
        since = self.recovered.get((a.kind, a.region, a.object_id))
        return since is not None and day >= since

    def budget(self, region: str, channel: str, day: date) -> int | None:
        found = None
        for since, cents in self.budgets.get((region, channel), ()):
            if since <= day:
                found = cents
        return found


@dataclass
class Extension:
    """在初始数据之后继续生成 extra 天，并记下每天新增的行。"""

    extra: int
    effects: Effects | None = None
    # 日期 → 表名 → 当天新增的行。
    added: dict[date, dict[str, list[tuple[Any, ...]]]] = field(default_factory=dict)
    # 尚未到期的退款和质量反馈，按到期日归集。
    refunds: dict[date, list[tuple[Any, ...]]] = field(default_factory=lambda: defaultdict(list))
    feedback: dict[date, list[tuple[Any, ...]]] = field(default_factory=lambda: defaultdict(list))


def yuan(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def allocate(total: int, weights: list[tuple[int, int]]) -> list[int]:
    """按权重分摊金额（分）。weights 为 (商品编号, 原价)，余数相同时编号小的优先。"""

    whole = sum(w for _, w in weights)
    if whole <= 0:
        raise ValueError("原价合计必须大于 0")
    shares = [total * w // whole for _, w in weights]
    order = sorted(
        range(len(weights)), key=lambda i: (-(total * weights[i][1] % whole), weights[i][0])
    )
    for i in order[: total - sum(shares)]:
        shares[i] += 1
    return shares


def _moment(rng: random.Random, day: date) -> datetime:
    return datetime.combine(day, time(), CN_TZ) + timedelta(seconds=rng.randrange(86400))


def plan_anomalies(seed: int, today: date) -> list[Anomaly]:
    """每个区域预埋一个异常：三类已知原因和一个原因不可见的场景。"""

    rng = random.Random(f"{seed}:anomalies")
    regions = rng.sample(list(REGIONS), 4)
    end = today - timedelta(days=1)

    def window(length: int) -> date:
        return end - timedelta(days=length - 1)

    # 只挑热销商品，保证影响足够明显。
    hot = [1, 4, 7, 10, 13]
    stock_item, bad_item = rng.sample(hot, 2)
    channel = rng.choice(["app", "mini_program"])
    return [
        Anomaly(
            "stockout",
            regions[0],
            "product",
            str(stock_item),
            window(7),
            end,
            {"demand_factor": 0.0, "conversion_factor": 0.88},
        ),
        Anomaly(
            "ad_cut",
            regions[1],
            "channel",
            channel,
            window(7),
            end,
            {"budget_factor": 0.3, "traffic_factor": 0.6},
        ),
        Anomaly(
            "quality_issue",
            regions[2],
            "product",
            str(bad_item),
            window(14),
            end,
            {"demand_factor": 0.5, "refund_rate": 0.4, "feedback_rate": 0.3},
        ),
        Anomaly(
            "unknown", regions[3], "region", regions[3], window(7), end, {"conversion_factor": 0.7}
        ),
    ]


def plan_campaign(seed: int, today: date) -> list[Anomaly]:
    """一个区域内某渠道的促销在基期最后 14 天进行，结束后近 7 天回落。"""

    rng = random.Random(f"{seed}:campaign")
    region = rng.choice(list(REGIONS))
    channel = rng.choice(["app", "mini_program"])
    end = today - timedelta(days=1)
    start = end - timedelta(days=6)
    return [
        Anomaly(
            "campaign_change",
            region,
            "channel",
            channel,
            start,
            end,
            {
                "campaign_group": "promo-2",
                "campaign_start": (start - timedelta(days=14)).isoformat(),
                "campaign_end": (start - timedelta(days=1)).isoformat(),
                "traffic_factor": 1.4,
                "conversion_factor": 1.6,
                "discount": 0.1,
            },
        )
    ]


def generate(
    seed: int = DEFAULT_SEED,
    today: date = DEFAULT_TODAY,
    days: int = DEFAULT_DAYS,
    scale: float = 1.0,
    with_anomalies: bool = True,
    scenario: str = "default",
    extension: Extension | None = None,
) -> Dataset:
    """生成截至 today 前一天的 days 天数据。

    scenario 为 campaign 时只预埋活动变化，为 clean 时不预埋异常。
    """

    if days < MIN_DAYS:
        raise ValueError(f"至少需要生成 {MIN_DAYS} 天")
    if scale <= 0:
        raise ValueError("scale 必须大于 0")
    start, end = today - timedelta(days=days), today - timedelta(days=1)
    if scenario not in SCENARIOS:
        raise ValueError(f"未知场景 {scenario}，可选：{'、'.join(SCENARIOS)}")
    if scenario == "campaign" and not with_anomalies:
        raise ValueError("campaign 场景不能关闭异常")
    anomalies: list[Anomaly] = []
    if with_anomalies and scenario == "default":
        anomalies = plan_anomalies(seed, today)
    elif with_anomalies and scenario == "campaign":
        anomalies = plan_campaign(seed, today)
    data = Dataset(seed, today, anomalies, days=days, scale=scale)
    data.scenario = scenario if with_anomalies else "clean"
    t = data.tables
    ext = extension or Extension(0)
    last = end + timedelta(days=ext.extra)
    # 除活动变化外，预埋异常在追加的数据里持续存在。
    active = [
        replace(a, end=last) if ext.extra and a.kind != "campaign_change" else a for a in anomalies
    ]
    setup = random.Random(f"{seed}:setup")

    t["biz.regions"] = [(r, name) for r, (name, _) in REGIONS.items()]
    prices = {i: price * 100 for i, (_, _, price) in enumerate(CATALOG, 1)}
    category = {i: c for i, (_, c, _) in enumerate(CATALOG, 1)}
    # 每个品类的第一个商品是热销款。
    popularity = {i: 4.0 if (i - 1) % 3 == 0 else setup.uniform(1.0, 2.0) for i in prices}
    t["biz.products"] = [
        (i, name, c, yuan(prices[i]), yuan(round(prices[i] * setup.uniform(0.4, 0.7))))
        for i, (name, c, _) in enumerate(CATALOG, 1)
    ]

    fx = ext.effects or Effects()

    def find(kind: str, region: str, day: date, target: str | int) -> Anomaly | None:
        return next(
            (
                a
                for a in active
                if a.kind == kind and a.hits(region, day, target) and not fx.cured(a, day)
            ),
            None,
        )

    # 活动放在异常窗口之前，避免和异常混在一起。
    promo_start = start + timedelta(days=7)
    promo_end = promo_start + timedelta(days=6)
    promo_category = setup.choice(["家电", "服饰", "美妆", "食品", "数码"])
    for i, region in enumerate(REGIONS, 1):
        t["biz.campaigns"].append(
            (
                i,
                "promo-1",
                region,
                f"{promo_category}品类周",
                "discount",
                promo_start,
                promo_end,
                None,
                promo_category,
                None,
            )
        )

    # (区域, 渠道) → (活动开始, 活动结束, 参数)
    boosts: dict[tuple[str, str], tuple[date, date, dict[str, Any]]] = {}
    for a in data.anomalies:
        if a.kind == "campaign_change":
            first = date.fromisoformat(a.params["campaign_start"])
            last = date.fromisoformat(a.params["campaign_end"])
            boosts[a.region, a.object_id] = (first, last, a.params)
            label = {"app": "App", "mini_program": "小程序", "web": "网页"}[a.object_id]
            t["biz.campaigns"].append(
                (
                    len(t["biz.campaigns"]) + 1,
                    a.params["campaign_group"],
                    a.region,
                    f"{label}限时特惠",
                    "discount",
                    first,
                    last,
                    a.object_id,
                    None,
                    None,
                )
            )

    budgets: dict[tuple[str, str], int] = {}
    for region, (_, rw) in REGIONS.items():
        for channel, (cw, _) in CHANNELS.items():
            budget = round(BASE_VISITORS * rw * cw * scale * 250)
            budgets[region, channel] = budget
            t["biz.ad_budgets"].append((region, channel, start, yuan(budget)))
    for a in data.anomalies:
        if a.kind == "ad_cut":
            cut = round(budgets[a.region, a.object_id] * a.params["budget_factor"])
            t["biz.ad_budgets"].append((a.region, a.object_id, a.start, yuan(cut)))

    target_stock = {
        (r, p): max(10, round(popularity[p] * 60 * rw * scale))
        for r, (_, rw) in REGIONS.items()
        for p in prices
    }
    stock = dict(target_stock)
    ids = list(prices)

    for offset in range(days + ext.extra):
        day = start + timedelta(days=offset)
        marks = {name: len(rows) for name, rows in t.items()} if day > end else {}
        later = day > end
        if later:
            for (r, c), changes in fx.budgets.items():
                t["biz.ad_budgets"] += [(r, c, d, yuan(v)) for d, v in changes if d == day]
        weekend = 1.2 if day.weekday() >= 5 else 1.0
        in_promo = promo_start <= day <= promo_end
        for region, (_, rw) in REGIONS.items():
            # 每天每个区域独立取种子，便于以后按天推进。
            rng = random.Random(f"{seed}:{day.isoformat()}:{region}")
            # 活动期间需求翻倍，提前补货以免意外断货。
            refill = (
                0.8
                if any(r == region and b[0] <= day <= b[1] for (r, _), b in boosts.items())
                else 0.4
            )
            for p in ids:
                key = (region, p)
                inbound = 0
                if later and (region, p, day) in fx.restock:
                    inbound = fx.restock[region, p, day]
                    stock[key] += inbound
                elif find("stockout", region, day, p) and not (later and key in fx.demand):
                    stock[key] = 0
                elif stock[key] < target_stock[key] * refill:
                    inbound = target_stock[key] - stock[key]
                    stock[key] += inbound
                t["biz.inventory_daily"].append((day, region, p, stock[key], inbound))
            first_stock_row = len(t["biz.inventory_daily"]) - len(ids)

            weights = []
            # 自然回升增加的需求要体现为更多订单，而不只是挤占其他商品。
            plain_total = lifted_total = 0.0
            for p in ids:
                w = popularity[p]
                if later and fx.demand:
                    lift = fx.demand.get((region, p), 0.0)
                    out = find("stockout", region, day, p) is not None
                    plain_total += 0.0 if out else w
                    w = w * lift if out and lift else w * (1 + lift)
                    lifted_total += w
                if in_promo and category[p] == promo_category:
                    w *= 1.8
                if bad := find("quality_issue", region, day, p):
                    w *= bad.params["demand_factor"]
                weights.append(w if stock[region, p] > 0 else 0.0)

            unknown = find("unknown", region, day, region)
            for channel, (cw, cvr) in CHANNELS.items():
                visitors = BASE_VISITORS * rw * cw * scale * weekend * rng.gauss(1, 0.06)
                budget = budgets[region, channel]
                cut = find("ad_cut", region, day, channel)
                if cut:
                    visitors *= cut.params["traffic_factor"]
                    budget = round(budget * cut.params["budget_factor"])
                if later:
                    if lift_t := fx.traffic.get((region, channel)):
                        factor = cut.params["traffic_factor"] if cut else 1.0
                        visitors *= (factor + lift_t) / factor
                    if (restored := fx.budget(region, channel, day)) is not None:
                        budget = restored
                boost = boosts.get((region, channel))
                lift = boost[2] if boost and boost[0] <= day <= boost[1] else None
                if lift:
                    visitors *= lift["traffic_factor"]
                visitors = max(0, round(visitors))
                rate = cvr * rng.gauss(1, 0.05) * (1.1 if in_promo else 1.0)
                if lift:
                    rate *= lift["conversion_factor"]
                if lifted_total > plain_total > 0:
                    rate *= lifted_total / plain_total
                for a in active:
                    if (
                        a.kind == "stockout"
                        and a.hits(region, day, a.object_id)
                        and not fx.cured(a, day)
                    ):
                        # 部分顾客因缺货直接离开。
                        rate *= a.params["conversion_factor"]
                if unknown:
                    rate *= unknown.params["conversion_factor"]
                t["biz.traffic_daily"].append((day, region, channel, visitors))
                t["biz.ad_spend_daily"].append(
                    (day, region, channel, yuan(round(budget * rng.uniform(0.85, 1.0))))
                )

                for _ in range(round(visitors * rate)):
                    wanted = rng.choices((1, 2, 3), (70, 25, 5))[0]
                    basket: dict[int, int] = {}
                    for p in rng.choices(ids, weights, k=wanted + 2):
                        if len(basket) == wanted:
                            break
                        qty = min(rng.choices((1, 2, 3), (80, 15, 5))[0], stock[region, p])
                        if p not in basket and qty > 0:
                            basket[p] = qty
                    if not basket:
                        continue
                    paid = rng.random() > 0.06
                    gross = [(p, prices[p] * q) for p, q in basket.items()]
                    total = sum(g for _, g in gross)
                    # 促销优惠只按活动品类的金额计算。
                    promo = sum(g for p, g in gross if in_promo and category[p] == promo_category)
                    if lift:
                        amount = total - round(total * lift["discount"])
                    elif promo:
                        amount = total - round(promo * 0.15)
                    else:
                        amount = round(total * rng.choice((1.0, 1.0, 0.95, 0.9)))
                    order_id = len(t["biz.orders"]) + 1
                    paid_at = _moment(rng, day) if paid else None
                    paid_date = day if paid else None
                    t["biz.orders"].append(
                        (
                            order_id,
                            region,
                            channel,
                            "paid" if paid else "unpaid",
                            paid_at,
                            paid_date,
                            yuan(amount),
                        )
                    )
                    for (p, g), share in zip(gross, allocate(amount, gross), strict=True):
                        item_id = len(t["biz.order_items"]) + 1
                        t["biz.order_items"].append(
                            (
                                item_id,
                                order_id,
                                region,
                                p,
                                channel,
                                paid_date,
                                basket[p],
                                yuan(g),
                                yuan(share),
                            )
                        )
                        if not paid:
                            continue
                        stock[region, p] -= basket[p]
                        bad = find("quality_issue", region, day, p)
                        refund_rate = bad.params["refund_rate"] if bad else BASE_REFUND
                        if bad and later and (region, p) in fx.eased:
                            refund_rate = EASED_REFUND
                        feedback_rate = bad.params["feedback_rate"] if bad else BASE_FEEDBACK
                        if rng.random() < refund_rate:
                            done = day + timedelta(days=rng.randint(1, 5))
                            value = yuan(share if rng.random() < 0.8 else max(1, share // 2))
                            head = (len(t["biz.refunds"]) + 1, item_id, region, p, channel)
                            if day > end:
                                ext.refunds[done].append((*head[1:], done, value))
                            elif done <= end:
                                t["biz.refunds"].append(
                                    (*head, "completed", _moment(rng, done), done, value)
                                )
                            else:
                                t["biz.refunds"].append((*head, "pending", None, None, value))
                                if ext.extra:
                                    ext.refunds[done].append((*head[1:], done, value))
                        if rng.random() < feedback_rate:
                            seen = day + timedelta(days=rng.randint(0, 3))
                            defect = DEFECTS[category[p]]
                            issue, text = defect if bad else rng.choice([*COMMON_ISSUES, defect])
                            rating = rng.randint(1, 2)
                            if seen <= end:
                                t["biz.quality_feedback"].append(
                                    (
                                        len(t["biz.quality_feedback"]) + 1,
                                        region,
                                        p,
                                        item_id,
                                        seen,
                                        issue,
                                        rating,
                                        text,
                                    )
                                )
                            elif ext.extra:
                                ext.feedback[seen].append(
                                    (region, p, item_id, seen, issue, rating, text)
                                )

            # 记录日终库存。
            for i, p in enumerate(ids):
                row = t["biz.inventory_daily"][first_stock_row + i]
                t["biz.inventory_daily"][first_stock_row + i] = (*row[:3], stock[region, p], row[4])

        if marks:
            # 到期的退款和反馈在当天统一编号，结果与分几次追加无关。
            for item_id, region, p, channel, done, value in ext.refunds.pop(day, []):
                moment = _moment(random.Random(f"{seed}:refund:{item_id}"), done)
                t["biz.refunds"].append(
                    (len(t["biz.refunds"]) + 1, item_id, region, p, channel)
                    + ("completed", moment, done, value)
                )
            for row in ext.feedback.pop(day, []):
                t["biz.quality_feedback"].append((len(t["biz.quality_feedback"]) + 1, *row))
            ext.added[day] = {name: t[name][n:] for name, n in marks.items() if len(t[name]) > n}

    t["eval.ground_truth"] = [
        (i, seed, a.kind, a.region, a.object_type, a.object_id, a.start, a.end, a.params)
        for i, a in enumerate(data.anomalies, 1)
    ]
    return data
