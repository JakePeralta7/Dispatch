from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any

import httpx
import pytest
from fastapi import Header
from pydantic import BaseModel, ConfigDict
from quoin_web.problems import FieldError as SharedFieldError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.errors import AppError, ErrorResponse
from app.main import create_app
from app.models import SetupState, utcnow


class _Widget(BaseModel):
    name: str


class _StrictWidget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    count: int
    labels: dict[str, int] = {}


@pytest.fixture
async def error_client(
    session_factory: async_sessionmaker[AsyncSession], database_url: str
) -> AsyncIterator[httpx.AsyncClient]:
    """App plus deliberately failing routes, to pin the error body shape.

    The fail-closed/CSRF middleware runs on this app too, so the fixture
    wires the test session factory, stamps setup complete, and primes a
    CSRF cookie the request hook echoes on mutating calls.
    """
    app = create_app(Settings(database_url=database_url))
    app.state.session_factory = session_factory
    async with session_factory() as seed:
        seed.add(SetupState(id=1, completed_at=utcnow()))
        await seed.commit()

    @app.get("/api/v1/_test/app-error")
    def raise_app_error() -> None:
        raise AppError("widget_conflict", "The widget is busy.", 409, fields={"name": ["taken"]})

    @app.get("/api/v1/_test/not-found")
    def raise_not_found() -> None:
        raise AppError("not_found", "No such widget.", 404)

    @app.get("/api/v1/_test/bad-request")
    def raise_bad_request() -> None:
        raise AppError("bad_widget", "The widget request is invalid.", 400)

    @app.get("/api/v1/_test/boom")
    def raise_boom() -> None:
        raise RuntimeError("kaboom")

    @app.get("/api/v1/_test/unavailable")
    def raise_unavailable() -> None:
        raise AppError(
            "widget_unavailable",
            "Widget storage is unavailable.",
            503,
            fields={"widget": ["Try again later."]},
        )

    @app.post("/api/v1/_test/widgets")
    def create_widget(widget: _Widget) -> _Widget:
        return widget

    @app.post("/api/v1/_test/strict-widgets")
    def create_strict_widget(widget: _StrictWidget) -> _StrictWidget:
        return widget

    @app.get("/api/v1/_test/header-alias")
    def header_alias(
        idempotency_key: Annotated[int | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, int | None]:
        return {"idempotency_key": idempotency_key}

    holder: dict[str, httpx.AsyncClient] = {}

    async def _add_csrf_header(request: httpx.Request) -> None:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            token = holder["client"].cookies.get("dispatch_csrf")
            if token and "x-csrf-token" not in request.headers:
                request.headers["X-CSRF-Token"] = token

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
        event_hooks={"request": [_add_csrf_header]},
    ) as ac:
        holder["client"] = ac
        await ac.get("/api/v1/auth/csrf")
        yield ac


def assert_problem(
    response: httpx.Response,
    *,
    status: int,
    code: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Assert the canonical problem+json envelope and return its body."""
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["type"] == "about:blank"
    assert body["status"] == status
    assert body["code"] == code
    assert isinstance(body["title"], str) and body["title"]
    assert isinstance(body["detail"], str) and body["detail"]
    # The deprecated legacy aliases are gone from the wire.
    assert "message" not in body
    assert "fields" not in body
    assert body["instance"].startswith("/api/v1/")
    expected_request_id = request_id or response.headers.get("x-request-id")
    assert expected_request_id
    assert body["request_id"] == expected_request_id
    return body


async def test_app_error_shape_with_fields(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/_test/app-error")
    body = assert_problem(response, status=409, code="widget_conflict")
    assert body["detail"] == "The widget is busy."
    assert body["errors"] == [{"field": "name", "code": "widget_conflict", "detail": "taken"}]


async def test_bad_request_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/_test/bad-request")
    body = assert_problem(response, status=400, code="bad_widget")
    assert body["detail"] == "The widget request is invalid."


async def test_unauthorized_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/auth/me")
    body = assert_problem(response, status=401, code="unauthorized")
    assert body["detail"] == "Authentication required."


async def test_csrf_guard_forbidden_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.post(
        "/api/v1/_test/widgets",
        json={"name": "x"},
        headers={"X-CSRF-Token": "wrong"},
    )
    body = assert_problem(response, status=403, code="csrf_invalid")
    assert body["detail"] == "CSRF token missing or invalid."


async def test_app_error_shape_without_fields(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/_test/not-found")
    body = assert_problem(response, status=404, code="not_found")
    assert body["detail"] == "No such widget."
    assert "errors" not in body


async def test_unknown_route_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/nope")
    body = assert_problem(response, status=404, code="not_found")
    assert body["title"] == "Not found"


async def test_method_not_allowed_shape_preserves_allow_header(
    error_client: httpx.AsyncClient,
) -> None:
    response = await error_client.get("/api/v1/_test/widgets")
    body = assert_problem(response, status=405, code="method_not_allowed")
    assert body["title"] == "Method not allowed"
    assert "POST" in response.headers.get("allow", "")


async def test_validation_error_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.post("/api/v1/_test/widgets", json={})
    body = assert_problem(response, status=422, code="validation_error")
    [error] = body["errors"]
    assert error["field"] == "name"
    assert error["code"] == "missing"
    assert error["detail"] == "Field required"


async def test_validation_error_applies_safe_policy_without_echoing_input(
    error_client: httpx.AsyncClient,
) -> None:
    response = await error_client.post(
        "/api/v1/_test/strict-widgets",
        json={
            "name": "ok",
            "count": "secret-count-value",
            "labels": {"foo": "secret-label-value", "secret-key": "secret-label-value"},
            "secret-extra": "secret-extra-value",
        },
    )
    body = assert_problem(response, status=422, code="validation_error")
    errors = {error["field"]: error for error in body["errors"]}
    assert errors["count"] == {"field": "count", "code": "int_parsing", "detail": "Invalid value"}
    # Identifier-like map keys remain visible; non-identifiers collapse.
    assert errors["labels.foo"] == {
        "field": "labels.foo",
        "code": "int_parsing",
        "detail": "Invalid value",
    }
    assert errors["labels.<key>"] == {
        "field": "labels.<key>",
        "code": "int_parsing",
        "detail": "Invalid value",
    }
    assert errors["<extra>"]["code"] == "extra_forbidden"
    assert errors["<extra>"]["detail"] == "Extra inputs are not permitted"
    for secret in (
        "secret-count-value",
        "secret-key",
        "secret-label-value",
        "secret-extra",
        "secret-extra-value",
    ):
        assert secret not in response.text


async def test_validation_error_sanitizes_hyphenated_header_alias_field_path(
    error_client: httpx.AsyncClient,
) -> None:
    response = await error_client.get(
        "/api/v1/_test/header-alias", headers={"Idempotency-Key": "secret-idem-value"}
    )
    body = assert_problem(response, status=422, code="validation_error")
    [error] = body["errors"]
    assert error == {"field": "<key>", "code": "int_parsing", "detail": "Invalid value"}
    assert "secret-idem-value" not in response.text


async def test_explicit_5xx_app_error_keeps_client_safe_detail_and_fields(
    error_client: httpx.AsyncClient,
) -> None:
    response = await error_client.get("/api/v1/_test/unavailable")
    body = assert_problem(response, status=503, code="widget_unavailable")
    assert body["detail"] == "Widget storage is unavailable."
    assert body["errors"] == [
        {"field": "widget", "code": "widget_unavailable", "detail": "Try again later."}
    ]


async def test_unhandled_error_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get(
        "/api/v1/_test/boom", headers={"X-Request-ID": "test-request-id"}
    )
    body = assert_problem(response, status=500, code="internal_error", request_id="test-request-id")
    assert body["detail"] == "Internal server error."
    # The exception text must not leak into the response body.
    assert "kaboom" not in response.text


# Backend-only fixture. The frontend error contract test consumes the shared
# @jakeperalta7/ui-components/test/errorEnvelopes table instead of this file;
# this JSON stays as the backend's canonical wire-shape sample for the
# ErrorResponse model test below. Do not re-import it from web/src.
CONTRACT_TABLE_PATH = (
    Path(__file__).resolve().parents[1] / "web/src/test/error-envelopes.contract.json"
)
CONTRACT_TABLE: dict[str, dict[str, Any]] = json.loads(
    CONTRACT_TABLE_PATH.read_text(encoding="utf-8")
)


@pytest.mark.parametrize("status", sorted(CONTRACT_TABLE))
def test_canonical_error_envelope_contract_table(status: str) -> None:
    """The shared canonical table validates against the backend error model."""
    body = CONTRACT_TABLE[status]
    assert "message" not in body and "fields" not in body
    parsed = ErrorResponse.model_validate(body)
    assert parsed.status == int(status)
    assert parsed.detail
    if parsed.errors:
        assert all(isinstance(error, SharedFieldError) for error in parsed.errors)
