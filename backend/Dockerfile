FROM python:3.13-slim

WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock .python-version ./
COPY backend ./backend
COPY simulator ./simulator
RUN uv sync --frozen --no-dev
ENV PYTHONPATH=/app/backend
ENV PATROL_ON_STARTUP=true
ENV PATH="/app/.venv/bin:$PATH"
RUN chmod +x /app/backend/prod_start.sh
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
