"""更换 DB_ROLE_SECRET 后，用迁移账号重设各数据库角色的口令。"""

from sqlalchemy import create_engine

from app.infra.db import apply_role_passwords
from app.infra.settings import Settings


def main() -> None:
    settings = Settings()
    engine = create_engine(settings.database_url)
    with engine.begin() as conn:
        apply_role_passwords(conn, settings)
    engine.dispose()
    print("已更新数据库角色口令。")


if __name__ == "__main__":
    main()
