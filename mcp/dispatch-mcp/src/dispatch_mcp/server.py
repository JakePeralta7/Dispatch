"""dispatch-mcp entrypoint: settings, wiring, logging and stdio startup.

Configuration comes exclusively from environment variables; a single HTTP
client serves the process. Read tools register at import; write tools register
only after settings are loaded and only when the process is not read-only.
"""

from __future__ import annotations

import logging
import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dispatch_mcp import runtime, toolsets
from dispatch_mcp._version import __version__
from dispatch_mcp.client import DispatchClient, create_transport

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

_DEFAULT_TIMEOUT = 30.0
_DEFAULT_MAX_ROWS = runtime.DEFAULT_MAX_ROWS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Settings:
    """Validated process configuration."""

    url: str
    api_token: str = field(repr=False)
    timeout: float = _DEFAULT_TIMEOUT
    read_only: bool = True
    max_rows: int = _DEFAULT_MAX_ROWS
    toolsets: tuple[str, ...] | None = None
    tools: tuple[str, ...] | None = None
    ca_bundle: str | None = None


def env_bool(name: str, env: Mapping[str, str], default: bool) -> bool:
    """Parse a boolean environment variable, failing closed on bad input."""
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise RuntimeError(f"Invalid boolean for {name}: {raw!r} (use true/false/1/0/yes/no/off)")


def _env_int(name: str, raw: str, *, minimum: int) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"Invalid {name}: {raw!r}") from None
    if value < minimum:
        raise RuntimeError(f"{name} must be >= {minimum}: {value!r}")
    return value


def _resolve_ca_bundle(env: Mapping[str, str]) -> str | None:
    """Resolve an explicit CA bundle path from the environment.

    Precedence: ``DISPATCH_CA_BUNDLE`` (explicit override) then
    ``SSL_CERT_FILE`` (standard gateway injection). Blank/unset means no
    custom CA bundle. When configured, the path must exist and be a file;
    fail closed with a clear error naming the env var.
    """
    for name in ("DISPATCH_CA_BUNDLE", "SSL_CERT_FILE"):
        raw = env.get(name)
        if raw is None or not raw.strip():
            continue
        path = raw.strip()
        candidate = Path(path)
        if not candidate.is_file():
            raise RuntimeError(
                f"{name} is set to {path!r} but the path does not exist or is not a file"
            )
        return path
    return None


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Load and validate settings from a mapping (defaults to os.environ)."""
    env = os.environ if env is None else env

    url = env.get("DISPATCH_URL", "").strip()
    api_token = env.get("DISPATCH_API_TOKEN", "").strip()
    if not url:
        raise RuntimeError("DISPATCH_URL is required")
    if not api_token:
        raise RuntimeError("DISPATCH_API_TOKEN is required")

    timeout_raw = env.get("DISPATCH_TIMEOUT", "").strip()
    try:
        timeout = float(timeout_raw) if timeout_raw else _DEFAULT_TIMEOUT
    except ValueError:
        raise RuntimeError(f"Invalid DISPATCH_TIMEOUT: {timeout_raw!r}") from None
    if not math.isfinite(timeout):
        raise RuntimeError(f"DISPATCH_TIMEOUT must be finite: {timeout!r}")
    if timeout <= 0:
        raise RuntimeError(f"DISPATCH_TIMEOUT must be positive: {timeout!r}")

    max_rows_raw = env.get("DISPATCH_MAX_ROWS", "").strip()
    max_rows = (
        _env_int("DISPATCH_MAX_ROWS", max_rows_raw, minimum=1)
        if max_rows_raw
        else _DEFAULT_MAX_ROWS
    )

    toolset_filter = toolsets.parse_toolset_filter(env.get("DISPATCH_TOOLSETS"))
    tool_filter = toolsets.parse_tool_filter(env.get("DISPATCH_TOOLS"))
    ca_bundle = _resolve_ca_bundle(env)

    return Settings(
        url=url.rstrip("/"),
        api_token=api_token,
        timeout=timeout,
        # Secure-by-default (D20): unset DISPATCH_READ_ONLY means read-only;
        # writes require an explicit DISPATCH_READ_ONLY=false.
        read_only=env_bool("DISPATCH_READ_ONLY", env, True),
        max_rows=max_rows,
        toolsets=toolset_filter,
        tools=tool_filter,
        ca_bundle=ca_bundle,
    )


def create_client(settings: Settings) -> DispatchClient:
    """Build the production HTTP client from validated settings."""
    return DispatchClient(
        base_url=f"{settings.url}/api/v1",
        api_token=settings.api_token,
        timeout=settings.timeout,
        transport=create_transport(verify=True, ca_bundle=settings.ca_bundle),
    )


def register_helpers(
    read_only: bool,
    *,
    toolset_filter: tuple[str, ...] | None = None,
    tool_filter: tuple[str, ...] | None = None,
) -> None:
    """Apply runtime flags and register write tools unless read-only.

    Read tools register when dispatch_mcp.helpers is imported. This function
    is deliberately separate from module import so DISPATCH_READ_ONLY takes
    effect before any write tool reaches the MCP registry. Toolset/tool
    filters hide out-of-scope tools from tools/list and tools/call.
    """
    runtime.configure_tool_scope(toolset_filter, tool_filter)
    runtime.set_read_only(read_only)
    if not read_only:
        from dispatch_mcp import helpers

        helpers.register_writes()


def _configure_logging() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(runtime._CorrelationFilter())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s [%(correlation_id)s] %(message)s",
        handlers=[handler],
    )


def main() -> None:
    """Wire the client and run the stdio MCP server."""
    settings = load_settings()
    runtime.set_read_only(settings.read_only)
    runtime.set_max_rows(settings.max_rows)
    _configure_logging()

    runtime.set_client(create_client(settings))
    register_helpers(
        settings.read_only,
        toolset_filter=settings.toolsets,
        tool_filter=settings.tools,
    )

    logger.info(
        "server_start",
        extra={
            "correlation_id": "init",
            "version": __version__,
            "read_only": settings.read_only,
            "max_rows": settings.max_rows,
            "toolsets": list(settings.toolsets) if settings.toolsets else ["all"],
            "tools": list(settings.tools) if settings.tools else ["all"],
        },
    )
    runtime.mcp.run(transport="stdio")


# Importing the helper package registers every read tool (and defines the
# write-tool registration functions). It imports runtime, not this module,
# so there is no import cycle.
from dispatch_mcp import helpers  # noqa: E402,F401

# Backwards-compatible re-exports for tests and integrations written against
# the original single-module layout.
from dispatch_mcp.runtime import (  # noqa: E402,F401
    READ_ONLY,
    WRITE_DESTRUCTIVE,
    WRITE_SAFE,
    DispatchMcpError,
    dispatch_errors,
    get_client,
    mcp,
    set_client,
)

if __name__ == "__main__":
    main()
