# syntax=docker/dockerfile:1
# Build from the Dispatch repo root:
#   docker build -f mcp/dispatch-mcp/Dockerfile -t dispatch-mcp:dev .
# The context must include clients/python: dispatch-mcp pins the shared
# dispatch-client as a path dependency (../../clients/python).

FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS builder
# Mirror the monorepo layout: the path dependency is ../../clients/python
# relative to mcp/dispatch-mcp, and uv refuses a relative path that climbs
# above the filesystem root.
WORKDIR /repo/mcp/dispatch-mcp

# Install build dependencies for Rust extensions (pydantic-core, cryptography, etc.)
RUN apt-get update && apt-get install -y --no-install-recommends build-essential && rm -rf /var/lib/apt/lists/*

# Install uv (pinned by SHA256 for reproducibility)
COPY --from=ghcr.io/astral-sh/uv@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c /uv /uvx /bin/

COPY clients/python/pyproject.toml clients/python/README.md clients/python/LICENSE /repo/clients/python/
COPY clients/python/src /repo/clients/python/src

# Dependencies layer (cached independently of app source).
COPY mcp/dispatch-mcp/pyproject.toml mcp/dispatch-mcp/uv.lock mcp/dispatch-mcp/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --no-emit-project -o requirements.txt && \
    uv pip install --target=/install -r requirements.txt

# App layer.
COPY mcp/dispatch-mcp/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --no-deps --target=/install .


FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
LABEL org.opencontainers.image.title="dispatch-mcp" \
      org.opencontainers.image.description="MCP server (stdio) for the Dispatch REST API." \
      org.opencontainers.image.licenses="MIT"
RUN groupadd --system app && useradd --system --gid app --home-dir /nonexistent app
COPY --from=builder /install/ /opt/deps/
ENV PYTHONPATH=/opt/deps
RUN python -c "import dispatch_mcp.server"
ENV PYTHONUNBUFFERED=1
USER app
ENTRYPOINT ["python", "-m", "dispatch_mcp"]
