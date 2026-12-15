"""Structured JSON logging for the Dispatch app (shared fleet vocabulary).

Every emitted line is one JSON object with the shared field set:
``timestamp`` (RFC 3339, UTC), ``level``, ``logger``, ``service``,
``version``, ``message``, plus ``request_id`` when one is bound to the
current request, any caller ``extra=`` fields, and ``exception`` /
``stack`` when present. Caller extras can never overwrite the core
vocabulary keys.

Redaction runs at the source (handler filter plus formatter, adapted
from the dispatch-mcp ``runtime.safe_message`` patterns) so credential-
shaped values in messages, extras, and exception text never reach an
emitted line. The one scoped exemption is the first-run bootstrap
emission itself (``setup_token=%s`` on logger ``dispatch.auth.setup``,
``app/auth/setup.py``): the operator retrieves the setup token by
grepping the logs (README), and the token rotates per boot and is
destroyed once setup completes. The exemption matches that exact
logger+template pair only (see ``_is_bootstrap_emission``); every
other ``*_token=``/session/cookie shape is redacted. Tests pin both
directions.
"""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from app import __version__

SERVICE = "dispatch"

RESERVED = {
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "taskName",
    "message",
    "asctime",
}

# Core vocabulary keys an ``extra=`` field may never overwrite.
CORE_KEYS = {
    "timestamp",
    "level",
    "logger",
    "service",
    "version",
    "message",
    "request_id",
    "exception",
    "stack",
}

# The current request's id, bound for the duration of one request by the
# middleware in ``app.main`` so log records emitted while handling it can
# carry the same value. ``None`` outside a request; the JSON formatter
# then omits the field entirely.
request_id_var: ContextVar[str | None] = ContextVar("dispatch_request_id", default=None)

# --- Secret redaction (adapted from dispatch-mcp runtime.safe_message) ---

_SENSITIVE_KEY = re.compile(
    r"(?:^|_)(token|secret|password|passwd|pwd|credential|authorization|api_key|"
    r"access_token|cookie)(?:$|_)",
    re.IGNORECASE,
)
_SENSITIVE_VALUE = re.compile(
    r"(?i)([A-Za-z0-9_-]*?(?:token|secret|password|passwd|pwd|credential|"
    r"api_key|access_token|authorization|cookie|session|csrf))\s*[:=]\s*\S+"
)
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+):([^@\s/]+)@")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_QUOTED = re.compile(r"'([^'\\]|\\.)*'|\"([^\"\\]|\\.)*\"")
_QUOTED_SECRET = re.compile(r"(?i)(token|secret|password|passwd|pwd|credential|api_key|bearer)")


def _redact_quoted(match: re.Match[str]) -> str:
    """Redact secret-looking or long quoted literals, keep short identifiers."""
    token = match.group(0)
    inner = token[1:-1]
    if _QUOTED_SECRET.search(inner) or len(inner) > 64:
        return "[REDACTED]"
    return token


def redact_text(text: str) -> str:
    """Strip credential-shaped values from one string of log text."""
    text = _URL_USERINFO.sub(r"\1:[REDACTED]@", text)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    text = _SENSITIVE_VALUE.sub(r"\1=[REDACTED]", text)
    text = _QUOTED.sub(_redact_quoted, text)
    return text


def redact_value(value: Any, key: str | None = None) -> Any:
    """Redact one extra/arg value; a secret-shaped key redacts it wholesale."""
    if key is not None and _SENSITIVE_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, set):
        return {redact_value(item) for item in value}
    return value


# The ONE scoped redaction exemption: the first-run bootstrap emission in
# app/auth/setup.py ("setup_token=%s" on the dispatch.auth.setup logger).
# Matching is exact on logger name AND message template, so no other
# ``*_token=`` shape rides through.
_BOOTSTRAP_LOGGER = "dispatch.auth.setup"
_BOOTSTRAP_TEMPLATE = "setup_token=%s"


def _is_bootstrap_emission(record: logging.LogRecord) -> bool:
    return record.name == _BOOTSTRAP_LOGGER and record.msg == _BOOTSTRAP_TEMPLATE


class RequestIdFilter(logging.Filter):
    """Stamp the bound request id onto each record it sees.

    Unconditional: any caller-supplied ``request_id`` extra is overwritten
    with the actually-bound value (``None`` outside a request), so the
    field can neither be spoofed nor leak in unbound.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class RedactionFilter(logging.Filter):
    """Redact secret-shaped content from the record at the source.

    Covers the record's args plus every caller extra. The message itself
    is redacted by the formatter on the rendered text: redacting the
    template here could consume ``%s`` placeholders and break rendering
    for records that carry args. Exception/stack text is likewise
    redacted at format time.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if _is_bootstrap_emission(record):
            return True
        if isinstance(record.args, tuple):
            record.args = tuple(redact_value(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {str(k): redact_value(v, str(k)) for k, v in record.args.items()}
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        for key, value in list(record.__dict__.items()):
            if key == "request_id" or key in RESERVED or key.startswith("_"):
                continue
            record.__dict__[key] = redact_value(value, key)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        timestamp = (
            datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        payload: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "logger": record.name,
            "service": SERVICE,
            "version": __version__,
            "message": (
                record.getMessage()
                if _is_bootstrap_emission(record)
                else redact_text(record.getMessage())
            ),
        }
        for key, value in record.__dict__.items():
            if key == "request_id" or key in CORE_KEYS:
                continue
            if key not in RESERVED and not key.startswith("_"):
                payload[key] = redact_value(value, key)
        request_id = getattr(record, "request_id", None) or request_id_var.get()
        if request_id:
            payload["request_id"] = request_id
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        if record.stack_info:
            payload["stack"] = redact_text(self.formatStack(record.stack_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


# The single handler this module has installed, if any. Re-creating the app
# (every test does) must never clear root handlers: doing so removed
# pytest's caplog handler and silently swallowed log records in tests.
_installed_handler: logging.Handler | None = None


def configure_logging(level: str) -> None:
    """Install the JSON handler on the root logger exactly once (stderr).

    There is no console/plain-text opt-out setting: ``DISPATCH_LOG_LEVEL``
    only chooses the level. Re-calling only re-applies the level, so the
    caplog handler and any other root handlers survive app re-creation.
    """
    global _installed_handler
    root = logging.getLogger()
    if _installed_handler is not None and _installed_handler in root.handlers:
        root.setLevel(level.upper())
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestIdFilter())
    handler.addFilter(RedactionFilter())
    root.addHandler(handler)
    _installed_handler = handler
    root.setLevel(level.upper())
