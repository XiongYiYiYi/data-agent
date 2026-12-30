"""运行配置。密钥只从环境变量读取。"""

from decimal import Decimal
from typing import Literal

from pydantic import Field, SecretStr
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
    # 评测结果目录，留空时读取 backend/evals/results。
    eval_results_dir: str = ""
    # 启动时自动巡检。默认关闭，测试和评测不受影响；启动脚本和镜像里开启。
    patrol_on_startup: bool = False

    # 只有显式设为 openai 才调用真实模型，避免测试因环境里有密钥而产生费用。
    model_provider: Literal["fake", "openai"] = "fake"
    deepseek_api_key: SecretStr | None = None
    model_api_key: SecretStr | None = None
    model_base_url: str = "https://api.deepseek.com"
    model_name: str = Field(default="deepseek-flash", min_length=1, max_length=128)
    # 每百万 token 的价格，默认取 deepseek-flash 高峰时段的人民币价格。
    model_price_input: Decimal = Field(default=Decimal("2"), ge=0)
    model_price_cached_input: Decimal = Field(default=Decimal("0.04"), ge=0)
    model_price_output: Decimal = Field(default=Decimal("8"), ge=0)
    model_timeout_seconds: float = Field(default=20, gt=0)
    model_max_retries: int = Field(default=2, ge=0, le=5)
    model_max_tokens: int = Field(default=800, gt=0)
    model_reasoning_effort: str | None = None

    ask_max_steps: int = Field(default=12, gt=0)
    ask_timeout_seconds: float = Field(default=45, gt=0)
    ask_max_cost: Decimal = Field(default=Decimal("0.1"), ge=0)

    # 单次归因的取证步数、时间和成本上限。
    attribution_max_steps: int = Field(default=6, gt=0, le=6)
    attribution_timeout_seconds: float = Field(default=60, gt=0)
    attribution_max_cost: Decimal = Field(default=Decimal("0.1"), ge=0)
