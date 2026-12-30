"""运行配置。密钥只从环境变量读取。"""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# 仅供本地开发和 CI 使用的占位值。
DEV_DB_ROLE_SECRET = "local-dev-only"


class Settings(BaseSettings):
    """应用配置。"""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 迁移账号，只用于迁移和灌数。运行时连接由它换上各自的角色。
    database_url: str = "postgresql+psycopg://data_agent:data_agent@127.0.0.1:5432/data_agent"
    checkpoint_database_url: str = "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent"
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
    db_role_secret: SecretStr = SecretStr(DEV_DB_ROLE_SECRET)
    admin_password: SecretStr | None = None
    cookie_secure: bool = False
    code_version: str = ""
