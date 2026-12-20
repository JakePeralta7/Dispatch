"""Shared runtime state for dispatch-mcp.

This module is the leaf dependency for tool helpers: it owns the single MCP
server instance, the injected HTTP client, the per-call correlation ID, the
tool annotations, the read-only gate, and error mapping. Keeping it separate
from server.py avoids the import cycle between the entrypoint and the
helper modules.
"""

from __future__ import annotations

import inspect
import logging
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from functools import wraps
from typing import TYPE_CHECKING, Any

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from dispatch_mcp._version import __version__

if TYPE_CHECKING:
    from dispatch_mcp.client import DispatchClient

_NAME = "dispatch-mcp"
DEFAULT_MAX_ROWS = 100

logger = logging.getLogger(__name__)

mcp = MCPServer(
    _NAME,
    title="Dispatch",
    description=(
        "Dispatch REST access over MCP: workspaces, projects, boards, statuses, "
        "tasks, comments, tags, search, inbox and saved filters."
    ),
    instructions=(
        "Dispatch MCP. Use the list_* and get_* tools to discover workspaces, "
        "projects and tasks before acting. List tools are paginated and return "
        "items, total_count, returned_count, has_more and next_page. Write tools "
        "are only registered when DISPATCH_READ_ONLY=false; destructive tools "
        "additionally require confirm=true. Never invent IDs or keys: query "
        "them first."
    ),
    version=__version__,
)

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)
WRITE_SAFE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
WRITE_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=True,
)

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)

# Set in server.main from settings; also consulted by client.request as
# defense in depth if a write helper is reached directly. Defaults to
# read-only (secure-by-default, D20) until settings say otherwise.
READ_ONLY_MODE = True
MAX_ROWS = DEFAULT_MAX_ROWS

_client: DispatchClient | None = None

_STATUS_CODES = {
    400: "INVALID_INPUT",
    401: "AUTH_FAILED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "INVALID_INPUT",
    429: "RATE_LIMITED",
}

_SENSITIVE_KEY = re.compile(
    r"(?:^|_)(token|secret|password|passwd|pwd|credential|authorization|api_key|"
    r"content|body|data)(?:$|_)",
    re.IGNORECASE,
)
_SENSITIVE_VALUE = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|credential|api_key|access_token)"
    r"\s*[:=]\s*([^\s,;&]+)"
)
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+):([^@\s/]+)@")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_QUOTED = re.compile(r"'([^'\\]|\\.)*'|\"([^\"\\]|\\.)*\"")
_QUOTED_SECRET = re.compile(r"(?i)(token|secret|password|passwd|pwd|credential|api_key|bearer)")


def _redact_quoted(match: re.Match[str]) -> str:
    """Redact secret-looking or long literals but keep short identifiers."""
    token = match.group(0)
    inner = token[1:-1]
    if _QUOTED_SECRET.search(inner) or len(inner) > 64:
        return "[REDACTED]"
    return token


class DispatchMcpError(ToolError):
    """An anticipated tool failure with a machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def set_client(client: DispatchClient | None) -> None:
    """Inject the HTTP client. Production wiring does this in main()."""
    global _client
    _client = client


def get_client() -> DispatchClient:
    """Return the injected client, failing closed if none was wired."""
    if _client is None:
        raise DispatchMcpError("CONFIG_ERROR", "Dispatch client is not configured")
    return _client


def set_read_only(value: bool) -> None:
    """Record whether the process is running read-only."""
    global READ_ONLY_MODE
    READ_ONLY_MODE = value


def ensure_writes_allowed() -> None:
    """Fail closed when a write reaches a read-only process."""
    if READ_ONLY_MODE:
        raise DispatchMcpError(
            "READ_ONLY",
            "write operations are disabled; set DISPATCH_READ_ONLY=false to enable them",
        )


def set_max_rows(value: int) -> None:
    """Set the hard cap on rows returned by a paginated list tool."""
    global MAX_ROWS
    MAX_ROWS = value


def get_max_rows() -> int:
    """Return the configured row cap for paginated list tools."""
    return MAX_ROWS


def require_confirm(confirm: bool, action: str) -> None:
    """Require an explicit confirmation for a destructive operation."""
    if not confirm:
        raise DispatchMcpError(
            "CONFIRMATION_REQUIRED",
            f"{action}: pass confirm=true to proceed",
        )


def new_correlation_id() -> str:
    """Generate a short ID used in logs and result envelopes."""
    return uuid.uuid4().hex[:12]


def get_correlation_id() -> str | None:
    """Return the correlation ID for the current tool call, if any."""
    return correlation_id.get()


def current_query_id() -> str:
    """Return the current correlation ID for result envelopes."""
    return get_correlation_id() or ""


class _CorrelationFilter(logging.Filter):
    """Give records from third-party libraries a correlation ID."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "correlation_id"):
            record.correlation_id = get_correlation_id() or "init"
        return True


_MAX_SAFE_ARG_TEXT = 200
_BULK_ARG_TYPES = (Mapping, list, tuple, set, frozenset)


def _safe_arg_text(value: Any) -> str:
    """Bound one argument's log text without rendering a huge payload.

    A whole export archive or user map can be megabytes; stringifying it just
    to keep 200 characters wastes CPU and memory. Mappings, sequences and
    byte strings log as type + length instead, and scalars keep the existing
    200-character cap.
    """
    if isinstance(value, (bytes, bytearray)):
        return f"<{type(value).__name__} len={len(value)}>"
    if isinstance(value, _BULK_ARG_TYPES):
        return f"<{type(value).__name__} len={len(value)}>"
    return str(value)[:_MAX_SAFE_ARG_TEXT]


def _safe_args(
    fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> dict[str, Any]:
    """Build a log-safe argument summary; secrets and file data are hidden."""
    try:
        bound: dict[Any, Any] = inspect.signature(fn).bind_partial(*args, **kwargs).arguments
    except TypeError:
        bound = dict(enumerate(args)) | kwargs

    safe: dict[str, Any] = {}
    for key, value in bound.items():
        if key == "client":
            continue
        if _SENSITIVE_KEY.search(str(key)):
            safe[str(key)] = "[REDACTED]"
        else:
            safe[str(key)] = _safe_arg_text(value)
    return safe


def _redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Replace configured secret values verbatim, longest first."""
    for secret in sorted({secret for secret in secrets if secret}, key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
    return text


def safe_message(exc: BaseException, *, secrets: Iterable[str] = ()) -> str:
    """Redact credentials and long literals from a driver message."""
    text = str(exc).strip() or exc.__class__.__name__
    text = _redact_secrets(text, secrets)
    text = _URL_USERINFO.sub(r"\1:[REDACTED]@", text)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    text = _SENSITIVE_VALUE.sub(r"\1=[REDACTED]", text)
    text = _QUOTED.sub(_redact_quoted, text)
    return text[:300]


def _detail_from_parts(code: Any, message: Any, fields: Any) -> str:
    detail = ""
    if code and message:
        detail = f"{code}: {message}"
    elif message:
        detail = str(message)
    elif code:
        detail = str(code)
    if detail and fields:
        detail = f"{detail} fields={fields!r}"
    elif fields:
        detail = f"fields={fields!r}"
    return detail


def _fields_from_errors(raw_errors: Any) -> dict[str, list[str]]:
    """Group the canonical `errors` array into the fields view.

    Mirrors dispatch-client's parsing: malformed entries are skipped and a
    repeated field collects each distinct detail once.
    """
    fields: dict[str, list[str]] = {}
    if not isinstance(raw_errors, list):
        return fields
    for entry in raw_errors:
        if not isinstance(entry, dict):
            continue
        field = entry.get("field")
        detail = entry.get("detail")
        if not isinstance(field, str) or not field:
            continue
        if not isinstance(detail, str) or not detail:
            continue
        messages = fields.setdefault(field, [])
        if detail not in messages:
            messages.append(detail)
    return fields


def _http_detail(exc: httpx.HTTPStatusError, *, secrets: Iterable[str] = ()) -> str:
    """Read the canonical problem envelope, falling back to raw text.

    The RFC 9457 envelope supplies `code`, `detail` (then `title`, then
    `HTTP <status>`) and `errors`; the legacy `message`/`fields` members are
    never read. A non-JSON (or non-object) body keeps the raw-text fallback.
    """
    status = exc.response.status_code
    try:
        payload = exc.response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        detail = _detail_from_parts(
            payload.get("code"),
            payload.get("detail") or payload.get("title") or f"HTTP {status}",
            _fields_from_errors(payload.get("errors")),
        )
        return safe_message(RuntimeError(detail), secrets=secrets)
    text = exc.response.text.strip()
    return safe_message(RuntimeError(text), secrets=secrets) if text else exc.__class__.__name__


def dispatch_error_from_http(
    exc: httpx.HTTPStatusError, *, secrets: Iterable[str] = ()
) -> DispatchMcpError:
    """Translate an HTTP status error into a coded DispatchMcpError."""
    message = _http_detail(exc, secrets=secrets)
    code = _STATUS_CODES.get(exc.response.status_code, "HTTP_ERROR")
    return DispatchMcpError(code, f"HTTP {exc.response.status_code}: {message}")


def dispatch_error_from_parts(
    *,
    status: int,
    code: Any,
    message: Any,
    fields: Any = None,
    secrets: Iterable[str] = (),
) -> DispatchMcpError:
    """Translate a typed dispatch-client error into a coded DispatchMcpError."""
    detail = _detail_from_parts(code, message, fields)
    rendered = safe_message(RuntimeError(detail), secrets=secrets) if detail else "HTTPError"
    error_code = _STATUS_CODES.get(status, "HTTP_ERROR")
    return DispatchMcpError(error_code, f"HTTP {status}: {rendered}")


def dispatch_errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Map helper failures to ToolError so the model sees a useful message."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        cid = new_correlation_id()
        token = correlation_id.set(cid)
        logger.debug(
            "tool_call_start",
            extra={
                "correlation_id": cid,
                "tool": fn.__name__,
                "safe_args": _safe_args(fn, args, kwargs),
            },
        )
        try:
            result = fn(*args, **kwargs)
        except DispatchMcpError, ToolError:
            logger.error(
                "tool_call_error",
                extra={"correlation_id": cid, "tool": fn.__name__},
            )
            raise
        except httpx.HTTPStatusError as exc:
            logger.error(
                "tool_call_error",
                extra={
                    "correlation_id": cid,
                    "tool": fn.__name__,
                    "error": f"HTTP {exc.response.status_code}: {_http_detail(exc)}",
                },
            )
            raise dispatch_error_from_http(exc) from exc
        except (httpx.TransportError, httpx.HTTPError, OSError) as exc:
            message = safe_message(exc)
            logger.error(
                "tool_call_error",
                extra={"correlation_id": cid, "tool": fn.__name__, "error": message},
            )
            raise DispatchMcpError("UPSTREAM_ERROR", message) from exc
        except ValueError as exc:
            message = safe_message(exc)
            logger.error(
                "tool_call_error",
                extra={"correlation_id": cid, "tool": fn.__name__, "error": message},
            )
            raise DispatchMcpError("INVALID_INPUT", message) from exc
        except Exception as exc:  # unexpected bug: keep details server-side only
            message = safe_message(exc)
            logger.exception(
                "tool_call_crash",
                extra={"correlation_id": cid, "tool": fn.__name__},
            )
            raise DispatchMcpError(
                "INTERNAL_ERROR", f"{exc.__class__.__name__}: {message}"
            ) from exc
        else:
            logger.debug(
                "tool_call_end",
                extra={"correlation_id": cid, "tool": fn.__name__, "success": True},
            )
            return result
        finally:
            correlation_id.reset(token)

    return wrapper


__all__ = [
    "DEFAULT_MAX_ROWS",
    "DispatchMcpError",
    "MAX_ROWS",
    "READ_ONLY",
    "READ_ONLY_MODE",
    "WRITE_DESTRUCTIVE",
    "WRITE_SAFE",
    "_CorrelationFilter",
    "current_query_id",
    "dispatch_error_from_http",
    "dispatch_error_from_parts",
    "dispatch_errors",
    "ensure_writes_allowed",
    "get_client",
    "get_correlation_id",
    "get_max_rows",
    "logger",
    "mcp",
    "new_correlation_id",
    "require_confirm",
    "safe_message",
    "set_client",
    "set_max_rows",
    "set_read_only",
]
