"""Errors raised by dispatch-client.

Dispatch reports failures as RFC 9457 ``application/problem+json`` objects
with the ``code``, ``request_id`` and ``errors`` extensions. The client parses
that envelope exactly once, in :func:`error_from_response`, and maps it onto
the hierarchy below; nothing else in the package re-parses an error body.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any, ClassVar

__all__ = [
    "RETRYABLE_STATUSES",
    "AuthenticationError",
    "ConfigurationError",
    "DispatchClientError",
    "IdempotencyInProgressError",
    "NotFoundError",
    "PermissionDeniedError",
    "PluginError",
    "ProtocolError",
    "RateLimitedError",
    "ServerError",
    "TransportError",
    "ValidationFailedError",
    "VersionConflictError",
    "error_from_response",
]

#: Statuses a retry policy may repeat: rate limiting and transient gateway or
#: upstream failures. Everything else (including every 4xx) is deterministic.
RETRYABLE_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})


class DispatchClientError(Exception):
    """Base class for every error raised by dispatch-client.

    Attributes mirror Dispatch's problem envelope plus the HTTP context:
    ``code``, ``message`` (the canonical ``detail`` string), ``status``,
    ``fields`` (a client-side view derived from the canonical ``errors``
    array), ``request_id`` and ``retryable``.
    """

    default_code: ClassVar[str] = "dispatch_client_error"
    default_retryable: ClassVar[bool] = False

    code: str
    message: str
    status: int | None
    fields: Mapping[str, list[str]]
    request_id: str | None
    retryable: bool

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
        fields: Mapping[str, list[str]] | None = None,
        request_id: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = self.default_code if code is None else code
        self.status = status
        self.fields = {key: list(value) for key, value in fields.items()} if fields else {}
        self.request_id = request_id
        self.retryable = self.default_retryable if retryable is None else retryable

    def __str__(self) -> str:
        context = [self.code]
        if self.status is not None:
            context.append(f"HTTP {self.status}")
        if self.request_id:
            context.append(f"request_id={self.request_id}")
        return f"{self.message} ({'; '.join(context)})"


class ConfigurationError(DispatchClientError):
    """Invalid base URL, timeout, retry policy or plugin configuration."""

    default_code = "configuration_error"


class TransportError(DispatchClientError):
    """The request never produced an HTTP response (connect, timeout, TLS, DNS)."""

    default_code = "transport_error"
    default_retryable = True


class AuthenticationError(DispatchClientError):
    """HTTP 401: the bearer token is missing, invalid or revoked."""

    default_code = "authentication_failed"


class PermissionDeniedError(DispatchClientError):
    """HTTP 403: the token is valid but lacks the required scope or role."""

    default_code = "permission_denied"


class NotFoundError(DispatchClientError):
    """HTTP 404: the project, task or other addressed object does not exist."""

    default_code = "not_found"


class VersionConflictError(DispatchClientError):
    """HTTP 409 ``version_conflict``: the object changed since it was read."""

    default_code = "version_conflict"


class IdempotencyInProgressError(DispatchClientError):
    """HTTP 409 ``idempotency_in_progress``: an identical create is still running."""

    default_code = "idempotency_in_progress"


class ValidationFailedError(DispatchClientError):
    """HTTP 400/422: the request body or parameters were rejected; see ``fields``."""

    default_code = "validation_failed"


class RateLimitedError(DispatchClientError):
    """HTTP 429: back off; ``retry_after`` carries the server hint in seconds."""

    default_code = "rate_limited"

    retry_after: float | None

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        retryable: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(message, retryable=retryable, **kwargs)
        self.retry_after = retry_after


class ServerError(DispatchClientError):
    """HTTP 5xx: the server failed; 502/503/504 are marked retryable."""

    default_code = "server_error"


class ProtocolError(DispatchClientError):
    """The response was not the JSON envelope the Dispatch API promises."""

    default_code = "protocol_error"


class PluginError(DispatchClientError):
    """A plugin aborted the call before it was sent."""

    default_code = "plugin_error"

    plugin_id: str | None

    def __init__(self, message: str, *, plugin_id: str | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.plugin_id = plugin_id


def error_from_response(
    *,
    status: int,
    content: bytes = b"",
    headers: Mapping[str, str] | None = None,
    request_id: str | None = None,
) -> DispatchClientError:
    """Map one Dispatch HTTP error response onto the typed hierarchy.

    The canonical ``{code, detail, title?, errors?}`` problem envelope is
    parsed once here: ``message`` is ``detail`` (falling back to ``title`` and
    then ``HTTP <status>``) and ``fields`` is the client-side view derived
    from the ``errors`` array. The legacy ``message``/``fields`` members are
    ignored. A body that is not an envelope (non-JSON, a bare list, missing
    ``code``) becomes a :class:`ProtocolError` that still carries the request id
    and the status.
    """
    response_headers = headers or {}
    retryable = status in RETRYABLE_STATUSES
    envelope = _parse_envelope(content, status)
    if envelope is None:
        return ProtocolError(
            f"Dispatch returned a non-JSON or malformed error response (HTTP {status}).",
            status=status,
            request_id=request_id,
            retryable=retryable,
        )
    code, message, fields = envelope
    common: dict[str, Any] = {
        "code": code,
        "status": status,
        "fields": fields,
        "request_id": request_id,
    }
    if status == 401:
        return AuthenticationError(message, **common)
    if status == 403:
        return PermissionDeniedError(message, **common)
    if status == 404:
        return NotFoundError(message, **common)
    if status == 409:
        if code == "version_conflict":
            return VersionConflictError(message, **common)
        if code == "idempotency_in_progress":
            return IdempotencyInProgressError(message, **common)
        return DispatchClientError(message, retryable=False, **common)
    if status in (400, 422):
        return ValidationFailedError(message, **common)
    if status == 429:
        return RateLimitedError(message, retry_after=_retry_after(response_headers), **common)
    if 500 <= status <= 599:
        return ServerError(message, retryable=retryable, **common)
    return DispatchClientError(message, retryable=retryable, **common)


def _parse_envelope(content: bytes, status: int) -> tuple[str, str, dict[str, list[str]]] | None:
    """Parse the canonical problem envelope into (code, message, fields).

    ``code`` is required; ``detail`` (then ``title``, then ``HTTP <status>``)
    supplies the message. Malformed ``errors`` entries are skipped rather than
    failing the whole response, and the legacy ``message``/``fields`` members
    are never read.
    """
    if not content:
        return None
    try:
        payload = json.loads(content)
    except UnicodeDecodeError, ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    code = payload.get("code")
    if not isinstance(code, str) or not code:
        return None
    return code, _message(payload, status), _fields(payload.get("errors"))


def _message(payload: Mapping[str, Any], status: int) -> str:
    for key in ("detail", "title"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return f"HTTP {status}"


def _fields(raw_errors: Any) -> dict[str, list[str]]:
    """Group the canonical ``errors`` array into the ``fields`` view."""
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


def _retry_after(headers: Mapping[str, str]) -> float | None:
    value = _header(headers, "retry-after")
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds


def _header(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None
