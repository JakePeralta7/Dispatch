from __future__ import annotations

import httpx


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
