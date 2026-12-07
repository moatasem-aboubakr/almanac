# syntax=docker/dockerfile:1
#
# One image for every process type: almanac-api (default), almanac-worker and almanac-migrate.
# Build from the repository root:  docker build -f deploy/Dockerfile -t almanac:local .
#
# Base images are pinned by digest; Dependabot (docker ecosystem) proposes updates.

FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

# --- 1. Single-page application ------------------------------------------------------------------
FROM node:24-alpine@sha256:c20202e30389495313c0525dea9595a486ff2b09dda6bdf40bf95706e2498a54 AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- 2. Python environment -----------------------------------------------------------------------
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS backend
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src/backend
# Dependencies first, so source edits do not invalidate this layer.
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --no-install-project
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# --- 3. Runtime ----------------------------------------------------------------------------------
# Same base image as the builder: the virtual environment links to its interpreter.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

LABEL org.opencontainers.image.title="Almanac" \
      org.opencontainers.image.description="Probabilistic demand forecasting and replenishment planning" \
      org.opencontainers.image.licenses="MIT"

# libgomp1: OpenMP runtime for LightGBM. tini: PID 1 that forwards signals and reaps children.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 tini \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 almanac \
    && useradd --system --uid 10001 --gid almanac --no-create-home --home-dir /nonexistent \
       --shell /usr/sbin/nologin almanac \
    && install -d -o almanac -g almanac -m 0750 /data /data/storage

COPY --from=backend /opt/venv /opt/venv
COPY backend/alembic.ini /app/alembic.ini
COPY backend/migrations /app/migrations
COPY deploy/healthcheck.py /app/healthcheck.py
COPY --from=frontend /src/frontend/dist /app/frontend

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ALMANAC_ALEMBIC_CONFIG=/app/alembic.ini \
    ALMANAC_FRONTEND_DIST=/app/frontend \
    ALMANAC_STORAGE_DIR=/data/storage

WORKDIR /app
USER 10001:10001
# Blob storage is the only path the processes write to (besides /tmp); the root filesystem can be read-only.
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s --retries=3 \
    CMD ["python", "/app/healthcheck.py"]

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["almanac-api"]
