from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import BaseModel

from app.config import Settings
from app.errors import AppError
from app.main import create_app


class _Widget(BaseModel):
    name: str


@pytest.fixture
async def error_client() -> AsyncIterator[httpx.AsyncClient]:
    """App plus deliberately failing routes, to pin the error body shape."""
    app = create_app(Settings())

    @app.get("/api/v1/_test/app-error")
    def raise_app_error() -> None:
        raise AppError("widget_conflict", "The widget is busy.", 409, fields={"name": ["taken"]})

    @app.get("/api/v1/_test/not-found")
    def raise_not_found() -> None:
        raise AppError("not_found", "No such widget.", 404)

    @app.get("/api/v1/_test/boom")
    def raise_boom() -> None:
        raise RuntimeError("kaboom")

    @app.post("/api/v1/_test/widgets")
    def create_widget(widget: _Widget) -> _Widget:
        return widget

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


async def test_app_error_shape_with_fields(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/_test/app-error")
    assert response.status_code == 409
    assert response.json() == {
        "code": "widget_conflict",
        "message": "The widget is busy.",
        "fields": {"name": ["taken"]},
    }


async def test_app_error_shape_without_fields(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/_test/not-found")
    assert response.status_code == 404
    assert response.json() == {"code": "not_found", "message": "No such widget."}


async def test_unknown_route_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/nope")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "not_found"
    assert isinstance(body["message"], str) and body["message"]


async def test_validation_error_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.post("/api/v1/_test/widgets", json={})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["fields"]["name"]


async def test_unhandled_error_shape(error_client: httpx.AsyncClient) -> None:
    response = await error_client.get("/api/v1/_test/boom")
    assert response.status_code == 500
    assert response.json() == {"code": "internal_error", "message": "Internal server error."}
    # The exception text must not leak into the response body.
    assert "kaboom" not in response.text
