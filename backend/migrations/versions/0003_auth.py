"""登录与权限：用户字段、登录会话、会话范围、数据库角色和行级安全

Revision ID: 0003_auth
Revises: 0002_sim_data
Create Date: 2026-12-30

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.infra.db import DB_ROLES, READ_ROLES, apply_role_passwords
from app.infra.settings import Settings

revision: str = "0003_auth"
down_revision: str | Sequence[str] | None = "0002_sim_data"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REGION_TABLES = (
    "quality_feedback",
    "regions",
    "orders",
    "order_items",
    "refunds",
    "traffic_daily",
    "ad_spend_daily",
    "ad_budgets",
    "inventory_daily",
    "campaigns",
)
BIZ_TABLES = (*REGION_TABLES, "products")
READERS = ", ".join(READ_ROLES.values())
REGION_READERS = ", ".join(r for s, r in READ_ROLES.items() if s != "all")
PRODUCT_COLUMNS = "product_id, name, category, list_price"
LO_WRITERS = (
    "lo_create(oid)",
    "lo_creat(integer)",
    "lo_from_bytea(oid, bytea)",
    "lo_put(oid, bigint, bytea)",
    "lowrite(integer, bytea)",
    "lo_unlink(oid)",
)
SCOPES = "'all', 'east', 'south', 'north', 'southwest'"


def _users() -> None:
    op.add_column("users", sa.Column("region_id", sa.String(32)), schema="app")
    op.add_column("users", sa.Column("password_hash", sa.String(256)), schema="app")
    op.add_column(
        "users",
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema="app",
    )
    # 回滚后再次升级时，已有会话的账号可能还在，这里统一补齐。
    op.execute(
        "INSERT INTO app.users (id, display_name, role, region_id, is_demo) VALUES "
        "('hq', '总部测试账号', 'headquarters', NULL, true), "
        "('east', '华东测试账号', 'region', 'east', true), "
        "('south', '华南测试账号', 'region', 'south', true), "
        "('north', '华北测试账号', 'region', 'north', true), "
        "('southwest', '西南测试账号', 'region', 'southwest', true) "
        "ON CONFLICT (id) DO UPDATE SET region_id = EXCLUDED.region_id, is_demo = true"
    )
    # 残留的管理员先写入无法通过校验的摘要，启动时再按配置重设。
    op.execute("UPDATE app.users SET password_hash = 'disabled$$' WHERE role = 'admin'")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "(role = 'region' AND region_id IN ('east', 'south', 'north', 'southwest')"
        " AND region_id IS NOT NULL) OR (role IN ('headquarters', 'admin') AND region_id IS NULL)",
        schema="app",
    )
    op.create_check_constraint(
        "ck_users_login",
        "users",
        "(role = 'admin' AND password_hash IS NOT NULL AND NOT is_demo)"
        " OR (role <> 'admin' AND password_hash IS NULL)",
        schema="app",
    )
    op.create_table(
        "auth_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("app.users.id"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        schema="app",
    )
    op.create_index("ix_app_auth_sessions_user_id", "auth_sessions", ["user_id"], schema="app")


def _threads() -> None:
    op.add_column("threads", sa.Column("scope", sa.String(32)), schema="app")
    op.execute(
        "UPDATE app.threads t SET scope = COALESCE(u.region_id, 'all')"
        " FROM app.users u WHERE u.id = t.owner_id"
    )
    op.alter_column("threads", "scope", nullable=False, schema="app")
    op.create_check_constraint("ck_threads_scope", "threads", f"scope IN ({SCOPES})", schema="app")


def _roles() -> None:
    # 角色属于整个实例，多个库共用，已存在时复用。
    for role in DB_ROLES:
        op.execute(
            f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}')"
            f" THEN CREATE ROLE {role}; END IF; END $$"
        )
        op.execute(
            f"ALTER ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
            " NOREPLICATION NOINHERIT"
        )
    apply_role_passwords(op.get_bind(), Settings())
    for role in READ_ROLES.values():
        op.execute(f"ALTER ROLE {role} SET default_transaction_read_only = on")
        op.execute(f"ALTER ROLE {role} SET statement_timeout = '10s'")
        op.execute(f"ALTER ROLE {role} SET idle_in_transaction_session_timeout = '30s'")

    op.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA public TO app_rw")
    op.execute(
        "DO $$ BEGIN EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC',"
        " current_database()); END $$"
    )

    for fn in LO_WRITERS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION {fn} FROM PUBLIC")

    op.execute("GRANT USAGE ON SCHEMA app TO app_rw, biz_writer")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO app_rw")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA app TO app_rw")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT SELECT, INSERT, UPDATE, DELETE"
        " ON TABLES TO app_rw"
    )
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT USAGE, SELECT ON SEQUENCES TO app_rw")
    op.execute("GRANT SELECT ON app.clock TO biz_writer")

    op.execute(
        "DO $$ DECLARE t text; BEGIN FOR t IN SELECT tablename FROM pg_tables"
        " WHERE schemaname = 'checkpoint' LOOP"
        " EXECUTE format('ALTER TABLE checkpoint.%I OWNER TO app_rw', t); END LOOP; END $$"
    )
    op.execute("ALTER SCHEMA checkpoint OWNER TO app_rw")

    op.execute("GRANT USAGE ON SCHEMA eval TO eval_rw")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON eval.ground_truth TO eval_rw")


def _biz() -> None:
    tables = ", ".join(f"biz.{t}" for t in BIZ_TABLES)
    op.execute(f"GRANT USAGE ON SCHEMA biz TO {READERS}, biz_writer")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tables} TO biz_writer")
    op.execute(f"GRANT SELECT ON {tables} TO ro_hq")
    region_tables = ", ".join(f"biz.{t}" for t in REGION_TABLES)
    op.execute(f"GRANT SELECT ON {region_tables} TO {REGION_READERS}")
    op.execute(f"GRANT SELECT ({PRODUCT_COLUMNS}) ON biz.products TO {REGION_READERS}")

    for table in BIZ_TABLES:
        op.execute(f"ALTER TABLE biz.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE biz.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY writer ON biz.{table} TO biz_writer USING (true) WITH CHECK (true)"
        )
        for scope, role in READ_ROLES.items():
            cond = "true" if scope == "all" or table == "products" else f"region_id = '{scope}'"
            op.execute(f"CREATE POLICY {role} ON biz.{table} FOR SELECT TO {role} USING ({cond})")

    op.execute(
        f"CREATE VIEW biz.v_products WITH (security_invoker = true)"
        f" AS SELECT {PRODUCT_COLUMNS} FROM biz.products"
    )
    op.execute(f"GRANT SELECT ON biz.v_products TO {READERS}")
    op.execute(
        "CREATE VIEW biz.v_product_costs WITH (security_invoker = true)"
        " AS SELECT product_id, unit_cost FROM biz.products"
    )
    op.execute("GRANT SELECT ON biz.v_product_costs TO ro_hq")


def upgrade() -> None:
    _users()
    _threads()
    _roles()
    _biz()


def downgrade() -> None:
    op.execute("DROP VIEW biz.v_product_costs, biz.v_products")
    for table in BIZ_TABLES:
        for policy in ("writer", *READ_ROLES.values()):
            op.execute(f"DROP POLICY {policy} ON biz.{table}")
        op.execute(f"ALTER TABLE biz.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE biz.{table} DISABLE ROW LEVEL SECURITY")
    # 角色可能还被同一实例的其他库使用，这里只收回本库权限。
    op.execute("ALTER SCHEMA checkpoint OWNER TO CURRENT_USER")
    op.execute(
        "DO $$ DECLARE t text; BEGIN FOR t IN SELECT tablename FROM pg_tables"
        " WHERE schemaname = 'checkpoint' LOOP"
        " EXECUTE format('ALTER TABLE checkpoint.%I OWNER TO %I', t, current_user);"
        " END LOOP; END $$"
    )
    op.execute(f"DROP OWNED BY {', '.join(DB_ROLES)}")
    op.execute("GRANT USAGE ON SCHEMA public TO PUBLIC")
    for fn in LO_WRITERS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO PUBLIC")
    op.execute(
        "DO $$ BEGIN EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO PUBLIC',"
        " current_database()); END $$"
    )
    op.drop_column("threads", "scope", schema="app")
    op.drop_table("auth_sessions", schema="app")
    op.execute(
        "DELETE FROM app.users u WHERE id NOT IN ('hq', 'east')"
        " AND NOT EXISTS (SELECT 1 FROM app.threads t WHERE t.owner_id = u.id)"
    )
    for column in ("is_demo", "password_hash", "region_id"):
        op.drop_column("users", column, schema="app")
