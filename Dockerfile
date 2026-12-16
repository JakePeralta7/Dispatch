# syntax=docker/dockerfile:1

# ---- Stage 1: build the frontend (web/dist) ----
# Node/pnpm pins copied from mcp-gateway; the pnpm version matches
# `packageManager` in web/package.json. The build needs the Icons submodule
# populated in the build context; ui-components comes from the public npm
# registry (no install auth).
FROM node:26.13.0-slim@sha256:5adad64f9a1fca2d51972caa65983634c8a774eb300d72b20f7f2a0f60368072 AS frontend

RUN npm install -g pnpm@12.21.0

WORKDIR /build/web

COPY web/package.json web/pnpm-lock.yaml ./
COPY web/pnpm-workspace.yaml ./
# Public registry, frozen lockfile: the exact locked dependency set.
RUN pnpm install --frozen-lockfile

COPY web/tsconfig.json web/vite.config.ts web/index.html web/biome.json ./
COPY web/public ./public
COPY web/src ./src
COPY web/icons ./icons
RUN pnpm build

# ---- Stage 2: resolve the locked dependency set into a venv ----
# The uv image pin is copied from mcp-gateway (verified against its
# Dockerfile); `uv.lock` is the source of truth, so the image installs
# exactly the locked versions.
FROM python:3.15.2-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /build

# Dependencies first, so application-only changes do not bust this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
RUN uv sync --frozen --no-dev

# ---- Stage 3: runtime ----
# Same Python pin as the builder (mcp-gateway's current 3.15.2-slim digest).
FROM python:3.15.2-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    DISPATCH_BIND_HOST=0.0.0.0 \
    DISPATCH_ATTACHMENT_DIR=/data/attachments

RUN groupadd --system dispatch \
    && useradd --system --gid dispatch --home-dir /app --shell /usr/sbin/nologin dispatch \
    && mkdir -p /data/attachments \
    && chown -R dispatch:dispatch /data

# PostgreSQL 18 client tools (pg_dump/pg_restore) for the live backup
# producer (`python -m app.cli backup`), installed from the PostgreSQL
# apt repository at major 18 to match the server major pinned in
# compose.yaml -- Debian's own postgresql-client lags the server major,
# and pg_dump refuses to dump a newer server. The series name (trixie)
# must match this base image's Debian release.
RUN DEBIAN_FRONTEND=noninteractive apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-18 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /build/.venv /app/.venv
COPY --from=builder /build/app ./app
# Migrations run at startup (app.db.init_db), so the Alembic config and
# revision files must ship with the runtime image.
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic
# Static SPA bundle; the backend serves it from /app/web/dist (Task 8).
COPY --from=frontend /build/web/dist ./web/dist

USER dispatch

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/healthz', timeout=2).read()"]

CMD ["python", "-m", "app"]
