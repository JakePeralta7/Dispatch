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


def _problem(
    code: str = "boom",
    detail: str | None = "boom",
    *,
    title: str | None = None,
    errors: Any = None,
    **extra: Any,
) -> bytes:
    """A canonical RFC 9457 problem envelope with Dispatch extensions."""
    payload: dict[str, Any] = {"code": code}
    if detail is not None:
        payload["detail"] = detail
    if title is not None:
        payload["title"] = title
    if errors is not None:
        payload["errors"] = errors
    payload.update(extra)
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
            _problem("unauthorized", "bad token", title="Unauthorized"),
            {},
            AuthenticationError,
            "unauthorized",
            {},
            False,
        ),
        (
            403,
            _problem("forbidden", "no access", title="Forbidden"),
            {},
            PermissionDeniedError,
            "forbidden",
            {},
            False,
        ),
        (
            404,
            _problem("not_found", "gone", title="Not Found"),
            {},
            NotFoundError,
            "not_found",
            {},
            False,
        ),
        (
            409,
            _problem("version_conflict", "stale", title="Conflict"),
            {},
            VersionConflictError,
            "version_conflict",
            {},
            False,
        ),
        (
            409,
            _problem("idempotency_in_progress", "wait", title="Conflict"),
            {},
            IdempotencyInProgressError,
            "idempotency_in_progress",
            {},
            False,
        ),
        (
            409,
            _problem("conflict", "other", title="Conflict"),
            {},
            DispatchClientError,
            "conflict",
            {},
            False,
        ),
        (
            400,
            _problem(
                "invalid_request",
                "bad body",
                title="Bad Request",
                errors=[{"field": "title", "code": "missing", "detail": "Field required"}],
            ),
            {},
            ValidationFailedError,
            "invalid_request",
            {"title": ["Field required"]},
            False,
        ),
        (
            422,
            _problem(
                "validation_error",
                "bad body",
                title="Unprocessable Content",
                errors=[{"field": "limit", "code": "invalid", "detail": "must be positive"}],
            ),
            {},
            ValidationFailedError,
            "validation_error",
            {"limit": ["must be positive"]},
            False,
        ),
        (
            429,
            _problem("rate_limited", "slow down", title="Too Many Requests"),
            {},
            RateLimitedError,
            "rate_limited",
            {},
            True,
        ),
        (
            500,
            _problem("internal_error", "oops", title="Internal Server Error"),
            {},
            ServerError,
            "internal_error",
            {},
            False,
        ),
        (
            502,
            _problem("bad_gateway", "oops", title="Bad Gateway"),
            {},
            ServerError,
            "bad_gateway",
            {},
            True,
        ),
        (
            503,
            _problem("unavailable", "oops", title="Service Unavailable"),
            {},
            ServerError,
            "unavailable",
            {},
            True,
        ),
        (
            504,
            _problem("gateway_timeout", "oops", title="Gateway Timeout"),
            {},
            ServerError,
            "gateway_timeout",
            {},
            True,
        ),
        (
            418,
            _problem("teapot", "short and stout", title="I'm a Teapot"),
            {},
            DispatchClientError,
            "teapot",
            {},
            False,
        ),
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
    error = error_from_response(status=409, content=_problem("conflict"), request_id=REQUEST_ID)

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
        (400, _body({"detail": "no code"})),
        (422, _body({"code": 1, "detail": "x"})),
        (422, _body({"code": "", "detail": "x"})),
        (422, _body({"code": None, "detail": "x"})),
    ],
)
def test_unparseable_envelope_is_a_protocol_error(status: int, content: bytes) -> None:
    error = error_from_response(status=status, content=content, request_id=REQUEST_ID)

    assert type(error) is ProtocolError
    assert error.code == "protocol_error"
    assert error.status == status
    assert error.request_id == REQUEST_ID
    assert error.retryable is (status in {429, 502, 503, 504})


def test_detail_is_the_message() -> None:
    error = error_from_response(
        status=404,
        content=_problem("not_found", "task missing", title="Not Found"),
        request_id="req-9",
    )

    assert error.message == "task missing"
    rendered = str(error)
    assert "task missing" in rendered
    assert "not_found" in rendered
    assert "HTTP 404" in rendered
    assert "req-9" in rendered


def test_title_is_the_fallback_when_detail_is_missing() -> None:
    error = error_from_response(status=404, content=_problem("not_found", None, title="Not Found"))

    assert error.message == "Not Found"


def test_http_status_is_the_fallback_when_detail_and_title_are_missing() -> None:
    error = error_from_response(status=422, content=_problem("validation_error", None))

    assert error.message == "HTTP 422"


@pytest.mark.parametrize("detail", ["", 1, ["x"], {"x": 1}, None])
def test_invalid_detail_is_treated_as_absent(detail: Any) -> None:
    error = error_from_response(
        status=400, content=_problem("invalid_request", detail, title="Bad Request")
    )

    assert error.message == "Bad Request"


def test_missing_errors_is_an_empty_fields_view() -> None:
    error = error_from_response(status=422, content=_problem("validation_error", "bad"))

    assert error.fields == {}


@pytest.mark.parametrize(
    "errors",
    [
        {},
        "not a list",
        [1, "junk", None],
        [{"field": 1, "detail": "x"}],
        [{"field": "", "detail": "x"}],
        [{"field": "title"}],
        [{"field": "title", "detail": 2}],
    ],
)
def test_invalid_errors_entries_are_ignored(errors: Any) -> None:
    error = error_from_response(
        status=422, content=_problem("validation_error", "bad", errors=errors)
    )

    assert error.fields == {}


def test_errors_are_grouped_per_field_and_deduplicated() -> None:
    errors = [
        {"field": "title", "code": "missing", "detail": "Field required"},
        {"field": "title", "code": "missing", "detail": "Field required"},
        {"field": "title", "code": "invalid", "detail": "Too long"},
        {"field": "limit", "code": "invalid", "detail": "must be positive"},
        {"field": "", "code": "invalid", "detail": "ignored"},
        "junk",
    ]
    error = error_from_response(
        status=422, content=_problem("validation_error", "bad", errors=errors)
    )

    assert error.fields == {
        "title": ["Field required", "Too long"],
        "limit": ["must be positive"],
    }


def test_legacy_message_and_fields_are_ignored() -> None:
    content = _body(
        {
            "code": "validation_error",
            "detail": "canonical detail",
            "message": "legacy detail",
            "fields": {"legacy": ["ignored"]},
            "errors": [{"field": "title", "code": "missing", "detail": "Field required"}],
        }
    )
    error = error_from_response(status=422, content=content)

    assert error.message == "canonical detail"
    assert error.fields == {"title": ["Field required"]}


def test_legacy_message_and_fields_are_not_required() -> None:
    content = _body({"code": "legacy", "message": "legacy detail", "fields": {"a": ["b"]}})
    error = error_from_response(status=400, content=content)

    assert type(error) is ValidationFailedError
    assert error.message == "HTTP 400"
    assert error.fields == {}


def test_fields_are_copied_not_aliased() -> None:
    source = {"title": ["Field required"]}
    error = DispatchClientError("bad", fields=source)

    source["title"].append("mutated")

    assert error.fields == {"title": ["Field required"]}


def test_rate_limited_retry_after() -> None:
    error = error_from_response(
        status=429,
        content=_problem("rate_limited"),
        headers={"Retry-After": "12.5"},
        request_id=REQUEST_ID,
    )
    assert isinstance(error, RateLimitedError)
    assert error.retry_after == 12.5

    invalid = error_from_response(
        status=429,
        content=_problem("rate_limited"),
        headers={"retry-after": "soon"},
    )
    assert isinstance(invalid, RateLimitedError)
    assert invalid.retry_after is None

    missing = error_from_response(status=429, content=_problem("rate_limited"))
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
