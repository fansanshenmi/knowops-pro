FROM ghcr.io/astral-sh/uv:0.11.3 AS uv
FROM python:3.13-slim-bookworm AS base

COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache \
    && groupadd --system app \
    && useradd --system --gid app --home-dir /app app

COPY --chown=app:app backend ./backend
COPY --chown=app:app scripts ./scripts
RUN mkdir -p /app/knowledge_files /app/embedding_cache && chown app:app /app/knowledge_files /app/embedding_cache
USER app
EXPOSE 8000

FROM base AS test
USER root
RUN uv sync --locked --no-install-project --no-cache
ENV PYTEST_ADDOPTS="-o cache_dir=/tmp/pytest-cache"
USER app
CMD ["python", "scripts/test_postgres.py", "--from-environment"]

FROM base AS runtime
CMD ["uvicorn", "--app-dir", "backend", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
