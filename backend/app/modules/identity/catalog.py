"""服务端测试身份目录。客户端不能自行声明身份。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class TestIdentity:
    """一个测试身份。"""

    id: str
    display_name: str
    role: str


TEST_IDENTITIES: dict[str, TestIdentity] = {
    "hq": TestIdentity(id="hq", display_name="总部测试账号", role="headquarters"),
    "east": TestIdentity(id="east", display_name="华东测试账号", role="region"),
}

IDENTITY_COOKIE = "data_agent_test_identity"


def get_test_identity(identity_id: str | None) -> TestIdentity | None:
    """只接受目录里的测试身份。"""

    if identity_id is None:
        return None
    return TEST_IDENTITIES.get(identity_id)
