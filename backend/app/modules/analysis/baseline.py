"""归因基期：本期之前 4 周，按星期几对齐。规则见 docs/attribution-spec.md。"""

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

BASE_DAYS = 28
MIN_SAMPLES = 2
ZERO = Decimal(0)

Series = Mapping[date, Decimal]


def to_decimal(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def days_of(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


@dataclass(frozen=True)
class Baseline:
    start: date
    end: date
    window_start: date
    window_end: date
    # 本期出现的每个星期几（周一为 0）对应的有效日。
    samples: dict[int, tuple[date, ...]]
    excluded: tuple[date, ...]
    covered: bool
    # 整个窗口内的有效日，不限本期出现的星期几。
    valid: tuple[date, ...] = ()

    @property
    def counts(self) -> dict[int, int]:
        return {w: len(days) for w, days in self.samples.items()}

    @property
    def missing(self) -> list[int]:
        return [w for w, days in self.samples.items() if len(days) < MIN_SAMPLES]

    @property
    def sufficient(self) -> bool:
        return self.covered and not self.missing

    def weights(self) -> dict[date, Fraction]:
        """每个有效日在基期合计中的权重。"""

        if not self.sufficient:
            raise ValueError("基期样本不足")
        times = Counter(d.weekday() for d in days_of(self.start, self.end))
        found = {d: Fraction(times[w], len(days)) for w, days in self.samples.items() for d in days}
        return dict(sorted(found.items()))

    def exact(self, series: Series) -> Fraction:
        """不做舍入的基期合计，供阈值比较使用。"""

        return sum(
            (Fraction(series.get(d, ZERO)) * w for d, w in self.weights().items()), Fraction(0)
        )

    def expected(self, series: Series) -> Decimal:
        """可加指标的基期合计。没有数据的有效日按 0 计。"""

        return to_decimal(self.exact(series))

    def actual(self, series: Series) -> Decimal:
        return sum((series.get(d, ZERO) for d in days_of(self.start, self.end)), ZERO)


def build_baseline(
    start: date, end: date, data_start: date | None, excluded: Collection[date] = ()
) -> Baseline:
    window_start, window_end = start - timedelta(days=BASE_DAYS), start - timedelta(days=1)
    window = days_of(window_start, window_end)
    samples: dict[int, list[date]] = {
        w: [] for w in sorted({d.weekday() for d in days_of(start, end)})
    }
    for d in window:
        if d.weekday() in samples and data_start and d >= data_start and d not in excluded:
            samples[d.weekday()].append(d)
    return Baseline(
        start,
        end,
        window_start,
        window_end,
        {w: tuple(days) for w, days in samples.items()},
        tuple(d for d in window if d in excluded),
        data_start is not None and start >= data_start,
        tuple(d for d in window if data_start and d >= data_start and d not in excluded),
    )


def ratio(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    return numerator / denominator if denominator else None


@dataclass(frozen=True)
class KnownAnomaly:
    """一段已知异常。object_type 为 region 时作用于该区域全部对象。"""

    region_id: str
    object_type: str
    object_id: str
    start: date
    end: date
    # 配置登记的日期总是生效；已记录的异常要求在本期开始前结束。
    configured: bool = False


def excluded_days(
    known: Iterable[KnownAnomaly],
    region_id: str,
    start: date,
    object_type: str = "region",
    object_id: str = "",
) -> set[date]:
    found: set[date] = set()
    for k in known:
        if k.region_id != region_id or (not k.configured and k.end >= start):
            continue
        if k.object_type == "region" or (k.object_type, k.object_id) == (object_type, object_id):
            found.update(
                days_of(
                    max(k.start, start - timedelta(days=BASE_DAYS)),
                    min(k.end, start - timedelta(days=1)),
                )
            )
    return found
