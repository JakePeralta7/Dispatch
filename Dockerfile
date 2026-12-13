# syntax=docker/dockerfile:1

# ---- Stage 1: resolve the locked dependency set into a venv ----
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

# ---- Stage 2: runtime ----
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

WORKDIR /app

COPY --from=builder /build/.venv /app/.venv
COPY --from=builder /build/app ./app

USER dispatch

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/healthz', timeout=2).read()"]

CMD ["python", "-m", "app"]
