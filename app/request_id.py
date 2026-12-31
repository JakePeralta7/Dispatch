"""Request-id normalization wrapped around the shared ``quoin-web`` helpers.

Validation, trimming and generation come from the exact-pinned ``quoin-web``
package (ADR 0030). Dispatch keeps its historical 32-character lowercase hex
server id and a bounded ASCII token contract (up to 64 characters from
``[A-Za-z0-9][A-Za-z0-9._:-]*``, matching the ``security_event.request_id``
column); a missing or malformed inbound header is replaced with a fresh
server id. The HTTP middleware in ``app.main`` still owns context binding,
response-header stamping, access logging and audit binding.
"""

from __future__ import annotations

import uuid

from quoin_web import bounded_request_id as _bounded_request_id
from quoin_web import normalize_request_id as _normalize_request_id
from quoin_web import valid_request_id as _valid_request_id

#: Matches ``app.models.identity.SecurityEvent.request_id`` (VARCHAR(64)).
MAX_REQUEST_ID_LENGTH = 64


def _server_request_id() -> str:
    """Fresh server id in Dispatch's historical 32-character hex form."""
    return uuid.uuid4().hex


def valid_request_id(value: object) -> bool:
    """Whether *value* fits the bounded, header-safe request-id contract."""
    return _valid_request_id(value, max_length=MAX_REQUEST_ID_LENGTH)


def normalize_request_id(raw: str | None) -> str:
    """Return a safe request id: the valid client value, else a server id."""
    return _normalize_request_id(
        raw,
        max_length=MAX_REQUEST_ID_LENGTH,
        generator=_server_request_id,
    )


def bounded_request_id(raw: object) -> str | None:
    """Defensive audit copy: the value only when it fits the contract."""
    return _bounded_request_id(raw, max_length=MAX_REQUEST_ID_LENGTH)
