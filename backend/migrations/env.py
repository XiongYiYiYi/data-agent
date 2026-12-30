"""Alembic 环境。检查点表由 LangGraph 创建，这里忽略。"""

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.infra.schema_models import BizBase, EvalBase
from app.modules.identity.models import Base as IdentityBase
from app.modules.runtime.models import Base as RuntimeBase

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

database_url = os.environ.get("DATABASE_URL")
if database_url:
    config.set_main_option("sqlalchemy.url", database_url)

target_metadata = [
    IdentityBase.metadata,
    RuntimeBase.metadata,
    BizBase.metadata,
    EvalBase.metadata,
]

CHECKPOINT_TABLES = {
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
}


def include_object(object_, name, type_, reflected, compare_to):  # noqa: ARG001
    """忽略 LangGraph 自己维护的检查点表。"""

    if type_ == "table" and name in CHECKPOINT_TABLES:
        return False
    parent = getattr(object_, "table", None)
    if parent is not None and getattr(parent, "name", None) in CHECKPOINT_TABLES:
        return False
    schema = getattr(object_, "schema", None)
    if schema == "checkpoint":
        return False
    return True


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        include_object=include_object,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
