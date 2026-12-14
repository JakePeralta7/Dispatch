from __future__ import annotations

import httpx
import pytest

import app.main as main_module
from app.config import Settings
from app.main import create_app


async def test_healthz_returns_ok_and_version(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert isinstance(body["version"], str) and body["version"]


async def test_healthz_echoes_or_mints_request_id(client: httpx.AsyncClient) -> None:
    minted = await client.get("/api/v1/healthz")
    assert minted.headers["X-Request-ID"]

    echoed = await client.get("/api/v1/healthz", headers={"X-Request-ID": "req-123"})
    assert echoed.headers["X-Request-ID"] == "req-123"


async def test_readyz_ready_when_database_probe_passes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_ready(engine: object) -> bool:
        return True

    monkeypatch.setattr(main_module, "_check_database", fake_ready)
    response = await client.get("/api/v1/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"database": "ok"}
    assert isinstance(body["version"], str) and body["version"]


async def test_readyz_not_ready_when_database_probe_fails(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_down(engine: object) -> bool:
        return False

    monkeypatch.setattr(main_module, "_check_database", fake_down)
    response = await client.get("/api/v1/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"] == {"database": "unavailable"}


async def test_readyz_not_ready_when_probe_raises(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Readiness must never raise: a broken probe is a not-ready answer.
    async def fake_broken(engine: object) -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr(main_module, "_check_database", fake_broken)
    response = await client.get("/api/v1/readyz")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"


async def test_readyz_not_ready_without_engine(client: httpx.AsyncClient) -> None:
    # ASGITransport never runs lifespan, so app.state has no engine: the
    # real probe must answer not-ready instead of raising.
    response = await client.get("/api/v1/readyz")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "unavailable"}


def test_docs_disabled_by_default() -> None:
    app = create_app(
        Settings(database_url="postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch_test")
    )
    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None
    # The build-time export still works with runtime docs off.
    spec = app.openapi()
    assert "/api/v1/readyz" in spec["paths"]
    assert "/api/v1/healthz" in spec["paths"]


def test_docs_enabled_only_when_explicitly_requested() -> None:
    app = create_app(
        Settings(
            database_url="postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch_test",
            enable_docs=True,
        )
    )
    assert app.docs_url == "/docs"
    assert app.redoc_url == "/redoc"
    assert app.openapi_url == "/openapi.json"
