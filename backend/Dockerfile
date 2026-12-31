FROM python:3.13-slim

WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock .python-version ./
COPY backend ./backend
COPY simulator ./simulator
# 国内服务器可传入软件源；CI 不传时仍走官方 PyPI。
ARG UV_DEFAULT_INDEX=
RUN if [ -n "$UV_DEFAULT_INDEX" ]; then UV_DEFAULT_INDEX="$UV_DEFAULT_INDEX" uv sync --frozen --no-dev; else uv sync --frozen --no-dev; fi
ENV PYTHONPATH=/app/backend
ENV PATROL_ON_STARTUP=true
ENV PATH="/app/.venv/bin:$PATH"
RUN chmod +x /app/backend/prod_start.sh
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
