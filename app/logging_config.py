"""Structured JSON logging for the Dispatch app (shared fleet vocabulary).

Every emitted line is one JSON object with the shared field set:
timestamp (RFC 3339, UTC), level, logger, service, version, message, plus
request_id when one is bound to the current request, any caller extra=
fields, and exception / stack when present. Caller extras can never
overwrite the core vocabulary keys.

This module owns the JSON formatter, the request-id carrier/filter and the
handler/uvicorn installation. The redaction policy (credential-shape rules,
the recursive value redactor, the record filter and the one scoped
setup-token exemption) lives in the pure-stdlib app/log_redaction.py and is
re-exported here; it is kept aligned with the fleet reference in Dossier
(app/core/log_redaction.py) and mcp-gateway (logging_redaction.py).

Redaction runs at the source (handler filter plus formatter) so
credential-shaped values in messages, extras, and exception text never
reach an emitted line. The one scoped exemption is the first-run bootstrap
emission itself (setup_token=%s on logger dispatch.auth.setup,
app/auth/setup.py): the operator retrieves the setup token by grepping the
logs (docs/deployment.md), and the token rotates per boot and is destroyed once setup
completes. The exemption matches that exact logger+template pair only (see
_is_bootstrap_emission in app/log_redaction.py); every other *_token= shape
is redacted. Tests pin both directions.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from app import __version__
from app.log_redaction import (
    RESERVED,
    RedactionFilter,
    _is_bootstrap_emission,
    redact_text,
    redact_value,
)

SERVICE = "dispatch"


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


class RequestIdFilter(logging.Filter):
    """Stamp the bound request id onto each record it sees.

    Unconditional: any caller-supplied ``request_id`` extra is overwritten
    with the actually-bound value (``None`` outside a request), so the
    field can neither be spoofed nor leak in unbound.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line, shared fleet field set.

    service and version are constructor parameters so the formatter stays
    reusable outside Dispatch; they default to this app's identity.
    """

    def __init__(
        self,
        *args: Any,
        service: str = SERVICE,
        version: str | None = None,
        **kwargs: Any,
    ) -> None:
        # Uvicorn's Config.configure_logging injects use_colors into
        # formatter dicts named default/access when a colour setting is
        # explicit; JSON lines never carry colour, so accept and drop it.
        kwargs.pop("use_colors", None)
        super().__init__(*args, **kwargs)
        self._service = service
        self._version = __version__ if version is None else version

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
            "service": self._service,
            "version": self._version,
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

# Loggers uvicorn configures itself. Their handlers are non-propagating, so
# the root handler alone would never see their records; they follow the app
# level and uvicorn_log_config() routes them through the JSON formatter.
MANAGED_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def configure_logging(
    level: str,
    *,
    noisy_loggers: Mapping[str, str | int] | None = None,
) -> None:
    """Install the JSON handler on the root logger exactly once (stderr).

    There is no console/plain-text opt-out setting: DISPATCH_LOG_LEVEL only
    chooses the level. Re-calling only re-applies the level, so the caplog
    handler and any other root handlers survive app re-creation.

    noisy_loggers maps third-party logger names to the level they should be
    held at (a level name or a numeric level) for deployments that want to
    quiet a chatty dependency; uvicorn's own loggers always follow level so
    startup and request lines share the app vocabulary.
    """
    global _installed_handler
    root = logging.getLogger()
    if _installed_handler is None or _installed_handler not in root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        handler.addFilter(RequestIdFilter())
        handler.addFilter(RedactionFilter())
        root.addHandler(handler)
        _installed_handler = handler
    root.setLevel(level.upper())
    for name in MANAGED_LOGGERS:
        logging.getLogger(name).setLevel(level.upper())
    for name, noisy_level in (noisy_loggers or {}).items():
        logging.getLogger(name).setLevel(noisy_level)


def uvicorn_log_config(level: str | None = None) -> dict[str, Any]:
    """dictConfig mirroring uvicorn's defaults, with JSON handlers.

    Passed to uvicorn.run by the app entrypoint (python -m app) so startup
    and error lines use the same JSON vocabulary as the app. The config
    only declares the uvicorn loggers: with disable_existing_loggers False
    the root handler installed by configure_logging (and pytest's caplog
    handler in tests) survives untouched.
    """
    log_level = (level or "INFO").upper()
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {"()": "app.logging_config.JsonFormatter"},
            "access": {"()": "app.logging_config.JsonFormatter"},
        },
        "filters": {
            "request_id": {"()": "app.logging_config.RequestIdFilter"},
            "redact": {"()": "app.logging_config.RedactionFilter"},
        },
        "handlers": {
            "default": {
                "formatter": "default",
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stderr",
                "filters": ["request_id", "redact"],
            },
            "access": {
                "formatter": "access",
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "filters": ["request_id", "redact"],
            },
        },
        "loggers": {
            "uvicorn": {"handlers": ["default"], "level": log_level, "propagate": False},
            "uvicorn.error": {"level": log_level},
            "uvicorn.access": {
                "handlers": ["access"],
                "level": log_level,
                "propagate": False,
            },
        },
    }
