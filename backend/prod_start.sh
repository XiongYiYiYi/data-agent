#!/bin/sh
# 生产启动：迁移、按需灌数、同步角色口令，再拉起后端。
set -eu
alembic -c /app/backend/alembic.ini upgrade head
python -m app.infra.rotate_db_passwords
python -m simulator --if-empty
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
