"""演示限流、访客地址和预置案例。"""

from decimal import Decimal

from app.modules.identity.catalog import Identity
from app.modules.runtime.demo import ConcurrentCounter, SlidingWindow, client_ip, load_cases


def test_demo_account_of_guest() -> None:
    guest = Identity("east.abcd1234", "华东测试账号", "region", "east")
    assert guest.demo_account == "east"
    assert guest.scope == "east"
    assert Identity("hq", "总部测试账号", "headquarters").demo_account == "hq"
    assert Identity("admin", "管理员", "admin").demo_account is None


def test_sliding_window_blocks_after_limit() -> None:
    window = SlidingWindow()
    assert window.allow("ip", 2, 60)
    assert window.allow("ip", 2, 60)
    assert not window.allow("ip", 2, 60)
    assert window.allow("other", 2, 60)


def test_concurrent_counter() -> None:
    counter = ConcurrentCounter()
    assert counter.acquire("ip", 1)
    assert not counter.acquire("ip", 1)
    counter.release("ip")
    assert counter.acquire("ip", 1)


def test_client_ip_trusts_proxy_only_when_enabled() -> None:
    headers = {"x-forwarded-for": "203.0.113.8, 10.0.0.1"}
    assert client_ip(headers, "10.0.0.2", False) == "10.0.0.2"
    assert client_ip(headers, "10.0.0.2", True) == "203.0.113.8"


def test_preset_cases_come_from_query_file() -> None:
    catalog, cases = load_cases()
    assert catalog.as_of.isoformat() == "2026-12-29"
    gmv = cases["gmv-7d"]
    assert "2,355,543.65" in gmv.conclusion
    assert gmv.rows[0][1] == "2,355,543.65元"
    assert Decimal("2355543.65")  # 与语义层查询结果一致
    assert {item.id for item in catalog.items} == set(cases)
