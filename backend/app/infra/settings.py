"""运行配置。密钥只从环境变量读取。"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置。"""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://data_agent:data_agent@127.0.0.1:5432/data_agent"
    checkpoint_database_url: str = "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent"
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
