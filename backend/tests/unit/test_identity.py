"""账号范围、密码摘要和数据库角色口令。"""

import pytest

from app.infra.db import DB_ROLES, READ_ROLES, role_password, role_url
from app.infra.settings import Settings
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.identity.service import hash_password, verify_password
from tests.simulator_support import gen


def test_scope_of_identity() -> None:
    assert Identity("a", "a", "admin").scope == "all"
    east = Identity("e", "e", "region", "east")
    assert (east.scope, east.region_name) == ("east", "华东")
    for bad in (Identity("x", "x", "region"), Identity("x", "x", "guest")):
        with pytest.raises(ValueError):
            _ = bad.scope


def test_regions_match_simulator_and_roles() -> None:
    assert {k: v[0] for k, v in gen.REGIONS.items()} == REGIONS
    assert set(READ_ROLES) == {"all", *REGIONS}


def test_password_hash() -> None:
    stored = hash_password("correct horse battery")
    assert "correct" not in stored
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong", stored)


def test_role_credentials() -> None:
    settings = Settings(database_url="postgresql+psycopg://data_agent:data_agent@127.0.0.1/db")
    assert len({role_password(settings, r) for r in DB_ROLES}) == len(DB_ROLES)
    url = role_url(settings, "ro_east")
    assert (url.username, url.database) == ("ro_east", "db") and url.password != "data_agent"
    for base in (
        "postgresql://data_agent:data_agent@db.example.com/db",
        "postgresql://root:pw@127.0.0.1/db",
    ):
        with pytest.raises(RuntimeError, match="DB_ROLE_SECRET"):
            role_password(Settings(database_url=base), "app_rw")
        with pytest.raises(RuntimeError, match="DB_ROLE_SECRET"):
            role_password(Settings(checkpoint_database_url=base), "app_rw")
