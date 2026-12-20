from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.errors import AppError, ErrorResponse
from app.main import create_app
from app.models import SetupState, utcnow


class _Widget(BaseModel):
    name: str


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

    @app.post("/api/v1/_test/widgets")
    def create_widget(widget: _Widget) -> _Widget:
        return widget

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


async def test_validation_error_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.post("/api/v1/_test/widgets", json={})
    body = assert_problem(response, status=422, code="validation_error")
    [error] = body["errors"]
    assert error["field"] == "name"
    assert error["code"] == "missing"
    assert error["detail"]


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
