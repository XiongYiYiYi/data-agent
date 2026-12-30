"""假时钟和假模型。"""

from datetime import UTC, datetime

import pytest

from app.infra.clock import FakeClock
from app.infra.model import FakeModelClient


def test_fake_clock_returns_fixed_instant() -> None:
    instant = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)
    assert FakeClock(instant).now() == instant


@pytest.mark.asyncio
async def test_fake_model_does_not_call_network() -> None:
    text = await FakeModelClient().complete("本月 GMV")
    assert "假模型已收到" in text
    assert "本月 GMV" in text
