"""Every status/envelope pair maps to the exact error class and attributes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest

from dispatch_client.errors import (
    AuthenticationError,
    ConfigurationError,
    DispatchClientError,
    IdempotencyInProgressError,
    NotFoundError,
    PermissionDeniedError,
    PluginError,
    ProtocolError,
    RateLimitedError,
    ServerError,
    TransportError,
    ValidationFailedError,
    VersionConflictError,
    error_from_response,
)

REQUEST_ID = "req-1234"


def _body(payload: Any) -> bytes:
    return json.dumps(payload).encode("utf-8")


def _envelope(
    code: str,
    message: str = "boom",
    fields: dict[str, list[str]] | None = None,
) -> bytes:
    payload: dict[str, Any] = {"code": code, "message": message}
    if fields is not None:
        payload["fields"] = fields
    return _body(payload)


@pytest.mark.parametrize(
    (
        "status",
        "content",
        "headers",
        "expected_type",
        "expected_code",
        "expected_fields",
        "retryable",
    ),
    [
        (
            401,
            _envelope("unauthorized", "bad token"),
            {},
            AuthenticationError,
            "unauthorized",
            {},
            False,
        ),
        (
            403,
            _envelope("forbidden", "no access"),
            {},
            PermissionDeniedError,
            "forbidden",
            {},
            False,
        ),
        (404, _envelope("not_found", "gone"), {}, NotFoundError, "not_found", {}, False),
        (
            409,
            _envelope("version_conflict", "stale"),
            {},
            VersionConflictError,
            "version_conflict",
            {},
            False,
        ),
        (
            409,
            _envelope("idempotency_in_progress", "wait"),
            {},
            IdempotencyInProgressError,
            "idempotency_in_progress",
            {},
            False,
        ),
        (409, _envelope("conflict", "other"), {}, DispatchClientError, "conflict", {}, False),
        (
            400,
            _envelope("invalid_request", "bad body", {"title": ["Field required"]}),
            {},
            ValidationFailedError,
            "invalid_request",
            {"title": ["Field required"]},
            False,
        ),
        (
            422,
            _envelope("validation_error", "bad body", {"limit": ["must be positive"]}),
            {},
            ValidationFailedError,
            "validation_error",
            {"limit": ["must be positive"]},
            False,
        ),
        (
            429,
            _envelope("rate_limited", "slow down"),
            {},
            RateLimitedError,
            "rate_limited",
            {},
            True,
        ),
        (500, _envelope("internal_error", "oops"), {}, ServerError, "internal_error", {}, False),
        (502, _envelope("bad_gateway", "oops"), {}, ServerError, "bad_gateway", {}, True),
        (503, _envelope("unavailable", "oops"), {}, ServerError, "unavailable", {}, True),
        (504, _envelope("gateway_timeout", "oops"), {}, ServerError, "gateway_timeout", {}, True),
        (418, _envelope("teapot", "short and stout"), {}, DispatchClientError, "teapot", {}, False),
    ],
)
def test_status_envelope_mapping(
    status: int,
    content: bytes,
    headers: Mapping[str, str],
    expected_type: type[DispatchClientError],
    expected_code: str,
    expected_fields: dict[str, list[str]],
    retryable: bool,
) -> None:
    error = error_from_response(
        status=status, content=content, headers=headers, request_id=REQUEST_ID
    )

    assert type(error) is expected_type
    assert error.status == status
    assert error.code == expected_code
    assert error.fields == expected_fields
    assert error.request_id == REQUEST_ID
    assert error.retryable is retryable


def test_other_409_is_not_a_known_conflict_subclass() -> None:
    error = error_from_response(status=409, content=_envelope("conflict"), request_id=REQUEST_ID)

    assert type(error) is DispatchClientError
    assert not isinstance(error, (VersionConflictError, IdempotencyInProgressError))


@pytest.mark.parametrize(
    ("status", "content"),
    [
        (500, b"<html>oops</html>"),
        (503, b"<html>oops</html>"),
        (401, b"not json"),
        (404, b""),
        (400, b"[1, 2, 3]"),
        (400, _body({"detail": "nope"})),
        (422, _body({"code": 1, "message": "x"})),
        (422, _body({"code": "", "message": "x"})),
        (422, _body({"code": "x", "message": None})),
        (422, _body({"code": "x", "message": "y", "fields": {"a": "b"}})),
        (422, _body({"code": "x", "message": "y", "fields": {"a": [1]}})),
        (422, _body({"code": "x", "message": "y", "fields": []})),
    ],
)
def test_unparseable_envelope_is_a_protocol_error(status: int, content: bytes) -> None:
    error = error_from_response(status=status, content=content, request_id=REQUEST_ID)

    assert type(error) is ProtocolError
    assert error.code == "protocol_error"
    assert error.status == status
    assert error.request_id == REQUEST_ID
    assert error.retryable is (status in {429, 502, 503, 504})


def test_fields_are_copied_not_aliased() -> None:
    source = {"title": ["Field required"]}
    error = DispatchClientError("bad", fields=source)

    source["title"].append("mutated")

    assert error.fields == {"title": ["Field required"]}


def test_message_and_str_context() -> None:
    error = error_from_response(
        status=404, content=_envelope("not_found", "task missing"), request_id="req-9"
    )

    assert error.message == "task missing"
    rendered = str(error)
    assert "task missing" in rendered
    assert "not_found" in rendered
    assert "HTTP 404" in rendered
    assert "req-9" in rendered


def test_rate_limited_retry_after() -> None:
    error = error_from_response(
        status=429,
        content=_envelope("rate_limited"),
        headers={"Retry-After": "12.5"},
        request_id=REQUEST_ID,
    )
    assert isinstance(error, RateLimitedError)
    assert error.retry_after == 12.5

    invalid = error_from_response(
        status=429,
        content=_envelope("rate_limited"),
        headers={"retry-after": "soon"},
    )
    assert isinstance(invalid, RateLimitedError)
    assert invalid.retry_after is None

    missing = error_from_response(status=429, content=_envelope("rate_limited"))
    assert isinstance(missing, RateLimitedError)
    assert missing.retry_after is None


def test_default_codes_and_flags() -> None:
    assert DispatchClientError("x").code == "dispatch_client_error"
    assert DispatchClientError("x").retryable is False
    assert ConfigurationError("x").code == "configuration_error"
    assert TransportError("x").retryable is True
    assert ProtocolError("x").code == "protocol_error"

    plugin = PluginError("aborted", plugin_id="url_guard")
    assert plugin.plugin_id == "url_guard"
    assert plugin.code == "plugin_error"
