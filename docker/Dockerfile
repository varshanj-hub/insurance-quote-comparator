# One image for the API, the UI and the CLI (different start commands).
FROM python:3.12-slim AS base

# Parallel installs + bytecode compilation of ~100 packages peak at several GB. On a small Docker Desktop VM that
# crashed the VM mid-build, so parallelism is capped (override with --build-arg UV_CONCURRENT_INSTALLS=8).
ARG UV_CONCURRENT_INSTALLS=2
# Precompiling .pyc speeds up container start; set to 0 on machines with little free memory.
ARG UV_COMPILE_BYTECODE=1
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=${UV_COMPILE_BYTECODE} \
    UV_CONCURRENT_INSTALLS=${UV_CONCURRENT_INSTALLS} \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

# Pinned so rebuilds are reproducible; bump deliberately together with uv.lock.
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv
WORKDIR /app

# dependency layer (cached until pyproject/uv.lock change)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra postgres --extra ui --no-install-project

# application
COPY src/ src/
COPY ui/ ui/
COPY migrations/ migrations/
COPY alembic.ini ./
RUN uv sync --frozen --no-dev --extra postgres --extra ui

RUN useradd --create-home --uid 10001 appuser && mkdir -p /data && chown appuser /data
USER appuser
ENV PATH="/app/.venv/bin:$PATH" DATA_DIR=/data

EXPOSE 8000 8501
CMD ["uvicorn", "quote_comparator.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
