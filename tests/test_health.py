from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

import app.main as main_module
from app.config import Settings
from app.main import create_app


async def test_healthz_returns_ok_and_version(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/healthz")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "ok"
    assert isinstance(body["version"], str) and body["version"]


async def test_root_healthz_alias_returns_real_liveness_body(client: httpx.AsyncClient) -> None:
    # The conventional root path must answer the real JSON probe, never
    # SPA HTML from the fallback serving (the SPA trap, D2).
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "ok"
    assert isinstance(body["version"], str) and body["version"]


async def test_healthz_never_touches_the_database_probe(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Liveness is shallow by design at both prefixes: an exploding probe
    # must not affect it.
    async def exploding(engine: object) -> bool:
        raise AssertionError("liveness must not probe the database")

    monkeypatch.setattr(main_module, "_check_database", exploding)
    for path in ("/api/v1/healthz", "/healthz"):
        response = await client.get(path)
        assert response.status_code == 200, path
        assert response.json()["status"] == "ok"


async def test_healthz_echoes_or_mints_request_id(client: httpx.AsyncClient) -> None:
    minted = await client.get("/api/v1/healthz")
    minted_id = minted.headers["X-Request-ID"]
    assert len(minted_id) == 32
    assert all(character in "0123456789abcdef" for character in minted_id)

    echoed = await client.get("/api/v1/healthz", headers={"X-Request-ID": "req-123"})
    assert echoed.headers["X-Request-ID"] == "req-123"

    padded = await client.get("/api/v1/healthz", headers={"X-Request-ID": "  padded-id  "})
    assert padded.headers["X-Request-ID"] == "padded-id"

    valid_long = "v" * 64
    long_response = await client.get("/api/v1/healthz", headers={"X-Request-ID": valid_long})
    assert long_response.headers["X-Request-ID"] == valid_long


async def test_healthz_replaces_malformed_request_id(client: httpx.AsyncClient) -> None:
    for raw in ("bad id!", "v" * 65):
        response = await client.get("/api/v1/healthz", headers={"X-Request-ID": raw})
        replacement = response.headers["X-Request-ID"]
        assert replacement != raw
        assert len(replacement) == 32
        assert all(character in "0123456789abcdef" for character in replacement)


async def test_readyz_ready_when_database_probe_passes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_ready(engine: object) -> bool:
        return True

    monkeypatch.setattr(main_module, "_check_database", fake_ready)
    response = await client.get("/api/v1/readyz")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"] == {"database": "ok"}
    assert isinstance(body["version"], str) and body["version"]


async def test_root_readyz_alias_mirrors_canonical_readyz(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_ready(engine: object) -> bool:
        return True

    monkeypatch.setattr(main_module, "_check_database", fake_ready)
    for path in ("/readyz", "/api/v1/readyz"):
        response = await client.get(path)
        assert response.status_code == 200, path
        assert response.headers["content-type"].startswith("application/json")
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["status"] == "ready", path
        assert body["checks"] == {"database": "ok"}, path
        assert isinstance(body["version"], str) and body["version"]


async def test_readyz_not_ready_when_database_probe_fails(
    client: httpx.AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_down(engine: object) -> bool:
        return False

    # An engine is configured, so a failed probe is "unavailable" (the
    # no-engine "not_configured" case is pinned separately below).
    app.state.engine = object()
    monkeypatch.setattr(main_module, "_check_database", fake_down)
    for path in ("/api/v1/readyz", "/readyz"):
        response = await client.get(path)
        assert response.status_code == 503, path
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["status"] == "not_ready", path
        assert body["checks"] == {"database": "unavailable"}, path


async def test_readyz_not_ready_when_probe_raises(
    client: httpx.AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Readiness must never raise: a broken probe is a not-ready answer.
    async def fake_broken(engine: object) -> bool:
        raise RuntimeError("boom")

    app.state.engine = object()
    monkeypatch.setattr(main_module, "_check_database", fake_broken)
    response = await client.get("/api/v1/readyz")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"] == {"database": "unavailable"}


async def test_readyz_not_ready_without_engine(client: httpx.AsyncClient) -> None:
    # ASGITransport never runs lifespan, so app.state has no engine: the
    # real probe must answer not-ready (``not_configured``, distinct from
    # a failed probe's ``unavailable``) instead of raising, at both prefixes.
    for path in ("/api/v1/readyz", "/readyz"):
        response = await client.get(path)
        assert response.status_code == 503, path
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["status"] == "not_ready", path
        assert body["checks"] == {"database": "not_configured"}, path


async def test_readyz_timeout_is_bounded(
    client: httpx.AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A hanging probe surfaces as unavailable at the handler bound (2s by
    # default; shrunk here so the test does not wait it out).
    async def hanging(engine: object) -> bool:
        await asyncio.Event().wait()
        return True  # pragma: no cover - never reached

    app.state.engine = object()
    monkeypatch.setattr(main_module, "_check_database", hanging)
    monkeypatch.setattr(main_module, "_READY_TIMEOUT_SECONDS", 0.2)
    started = time.monotonic()
    response = await client.get("/api/v1/readyz")
    elapsed = time.monotonic() - started
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "unavailable"}
    assert elapsed < 2.0


async def test_check_database_does_not_swallow_cancellation() -> None:
    # On py3.14 ``asyncio.CancelledError`` is a ``BaseException``, so the
    # probe's ``except Exception`` must let cancellation (and with it the
    # ``wait_for`` timeout) propagate instead of reporting a result.
    entered = asyncio.Event()
    release = asyncio.Event()

    class SlowConnection:
        async def __aenter__(self) -> SlowConnection:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def execute(self, *args: Any) -> None:
            entered.set()
            await release.wait()

    class SlowEngine:
        def connect(self) -> SlowConnection:
            return SlowConnection()

    task = asyncio.create_task(main_module._check_database(cast(AsyncEngine, SlowEngine())))
    await asyncio.wait_for(entered.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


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
    # Root aliases serve the same handlers but stay out of the schema:
    # the canonical /api/v1 pair is the documented surface.
    assert "/readyz" not in spec["paths"]
    assert "/healthz" not in spec["paths"]
    database_enum = spec["components"]["schemas"]["ReadinessChecks"]["properties"]["database"][
        "enum"
    ]
    assert database_enum == ["ok", "unavailable", "not_configured"]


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


def test_container_healthchecks_probe_liveness_not_readiness() -> None:
    # Docker/Compose have a single health slot, so they must probe the
    # shallow liveness path: a database outage must not mark the app
    # container unhealthy (restarting it cannot fix the database).
    root = Path(__file__).resolve().parents[1]
    for name in ("compose.yaml", "Dockerfile"):
        text = (root / name).read_text(encoding="utf-8")
        assert "127.0.0.1:80/api/v1/healthz" in text, name
        assert "readyz" not in text, name
