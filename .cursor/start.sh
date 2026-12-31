#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="/opt/node24/bin:/usr/local/bin:$HOME/.local/bin:/exec-daemon:$PATH"

if ! sudo docker info >/dev/null 2>&1; then
  sudo dockerd >/tmp/dockerd.log 2>&1 &
  for _ in $(seq 1 40); do
    if sudo docker info >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi
sudo chmod 666 /var/run/docker.sock || true

docker compose up -d --wait
export PYTHONPATH="$ROOT/backend"
export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://data_agent:data_agent@127.0.0.1:5432/data_agent}"
uv run alembic -c backend/alembic.ini upgrade head
uv run python -m simulator --if-empty

TMUX_BIN=(tmux)
if [ -f /exec-daemon/tmux.portal.conf ]; then
  TMUX_BIN=(tmux -f /exec-daemon/tmux.portal.conf)
fi

# 只给这个开发后端启用真实模型，不导出到全局，测试和端到端测试仍用默认的假模型。
provider=fake
if [ -n "${DEEPSEEK_API_KEY:-}" ]; then
  provider=openai
fi

if ! "${TMUX_BIN[@]}" has-session -t backend 2>/dev/null; then
  "${TMUX_BIN[@]}" new-session -d -s backend -c "$ROOT" -- bash -lc "export PATH=/usr/local/bin:\$HOME/.local/bin:\$PATH; export PYTHONPATH=$ROOT/backend; PATROL_ON_STARTUP=true RELEASE_CHANNEL=${RELEASE_CHANNEL:-local} MODEL_PROVIDER=$provider uv run uvicorn app.main:app --host 0.0.0.0 --port 8000"
fi
if ! "${TMUX_BIN[@]}" has-session -t frontend 2>/dev/null; then
  "${TMUX_BIN[@]}" new-session -d -s frontend -c "$ROOT/frontend" -- bash -lc 'export PATH="/opt/node24/bin:$PATH"; pnpm dev'
fi
