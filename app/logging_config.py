"""Structured JSON logging for the Dispatch app (shared fleet vocabulary).

Every emitted line is one JSON object with the shared field set:
timestamp (RFC 3339, UTC), level, logger, service, version, message, plus
request_id when one is bound to the current request, any caller extra=
fields, and exception / stack when present. Caller extras can never
overwrite the core vocabulary keys.

The formatter, request-id filter/context, handler installation and uvicorn
dictConfig come from the exact-pinned ``quoin-web`` package (ADR 0030); this
module keeps Dispatch's service/version defaults, host redaction policy
(``app.log_redaction``) and public wrapper names. Redaction runs at the source
(handler filter plus formatter) so credential-shaped values in messages,
extras, exception and stack text never reach an emitted line. The one scoped
exemption is the first-run bootstrap emission itself (``setup_token=%s`` on
logger ``dispatch.auth.setup``, app/auth/setup.py); see app/log_redaction.py.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from quoin_web import CORE_KEYS as CORE_KEYS
from quoin_web import MANAGED_LOGGERS as MANAGED_LOGGERS
from quoin_web import JsonFormatter as _QuoinJsonFormatter
from quoin_web import RedactionPolicy
from quoin_web import RequestIdFilter as RequestIdFilter
from quoin_web import configure_logging as _quoin_configure_logging
from quoin_web import request_id_var as request_id_var
from quoin_web import uvicorn_log_config as _quoin_uvicorn_log_config

from app import __version__
from app.log_redaction import POLICY
from app.log_redaction import RESERVED as RESERVED
from app.log_redaction import RedactionFilter as RedactionFilter
from app.log_redaction import redact_text as redact_text
from app.log_redaction import redact_value as redact_value

SERVICE = "dispatch"


class JsonFormatter(_QuoinJsonFormatter):
    """One JSON object per line, shared fleet field set.

    service and version are constructor parameters so the formatter stays
    reusable outside Dispatch; they default to this app's identity. Dispatch's
    scoped redaction policy is the default.
    """

    def __init__(
        self,
        *args: Any,
        service: str = SERVICE,
        version: str | None = None,
        policy: RedactionPolicy = POLICY,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            *args,
            service=service,
            version=__version__ if version is None else version,
            policy=policy,
            **kwargs,
        )


def configure_logging(
    level: str,
    *,
    noisy_loggers: Mapping[str, str | int] | None = None,
) -> None:
    """Install the shared JSON handler on the root logger exactly once (stderr).

    There is no console/plain-text opt-out setting: DISPATCH_LOG_LEVEL only
    chooses the level. Re-calling reuses the installed handler and only
    re-applies levels, so the caplog handler and any other root handlers
    survive app re-creation. noisy_loggers maps third-party logger names to
    the level they should be held at; uvicorn's own loggers follow level.
    """
    _quoin_configure_logging(
        level,
        service=SERVICE,
        version=__version__,
        policy=POLICY,
        noisy_loggers=noisy_loggers,
    )


def uvicorn_log_config(level: str | None = None) -> dict[str, Any]:
    """dictConfig mirroring uvicorn's defaults, with JSON handlers.

    Passed to uvicorn.run by the app entrypoint (python -m app) so startup
    and error lines use the same JSON vocabulary as the app. The shared helper
    keeps ``disable_existing_loggers`` False so the root handler installed by
    configure_logging (and pytest's caplog handler in tests) survives.
    """
    return _quoin_uvicorn_log_config(
        level,
        service=SERVICE,
        version=__version__,
        policy=POLICY,
    )
