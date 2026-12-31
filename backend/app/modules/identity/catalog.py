"""账号和数据范围。"""

from dataclasses import dataclass

SESSION_COOKIE = "data_agent_session"
ADMIN_ID = "admin"
ALL_SCOPE = "all"
# 应用账号读不到 biz.regions，区域名称在这里固定。
REGIONS = {"east": "华东", "south": "华南", "north": "华北", "southwest": "西南"}


@dataclass(frozen=True)
class Identity:
    """已登录的账号。"""

    id: str
    display_name: str
    role: str
    region_id: str | None = None

    @property
    def scope(self) -> str:
        """数据范围：all 或某个区域编号。"""

        if self.role == "region":
            if self.region_id not in REGIONS:
                raise ValueError(f"账号 {self.id} 的区域无效")
            return self.region_id
        if self.role in ("headquarters", "admin") and self.region_id is None:
            return ALL_SCOPE
        raise ValueError(f"账号 {self.id} 的角色无效")

    @property
    def regions(self) -> list[str]:
        """可见的区域编号。"""

        return list(REGIONS) if self.scope == ALL_SCOPE else [self.scope]

    @property
    def region_name(self) -> str | None:
        return REGIONS.get(self.scope)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def demo_account(self) -> str | None:
        """登录页上的演示账号编号。隔离后的访客账号带有模板前缀。"""

        if self.role == "admin":
            return None
        if self.id in {"hq", *REGIONS}:
            return self.id
        prefix, sep, rest = self.id.partition(".")
        if sep and rest and prefix in {"hq", *REGIONS}:
            return prefix
        return None
