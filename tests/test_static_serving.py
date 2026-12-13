"""Static SPA serving: index fallback for pages, JSON 404 for unknown API paths."""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.main import create_app
from app.models import SetupState, User, utcnow
from tests.conftest import _test_database_url


def _build_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Dispatch</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('dispatch');", encoding="utf-8")
    return dist


def _spa_client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_unknown_spa_path_returns_index(tmp_path: Path) -> None:
    app = create_app(
        Settings(database_url=_test_database_url()), web_dist_dir=_build_dist(tmp_path)
    )
    async with _spa_client(app) as client:
        response = await client.get("/my-tasks/some/deep/link")
        assert response.status_code == 200
        assert "Dispatch" in response.text
        assert response.headers["cache-control"] == "no-cache"

        root = await client.get("/")
        assert root.status_code == 200
        assert "Dispatch" in root.text
        assert root.headers["cache-control"] == "no-cache"


async def test_real_static_asset_is_served(tmp_path: Path) -> None:
    app = create_app(
        Settings(database_url=_test_database_url()), web_dist_dir=_build_dist(tmp_path)
    )
    async with _spa_client(app) as client:
        response = await client.get("/assets/app.js")
        assert response.status_code == 200
        assert "console.log" in response.text
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


async def test_missing_asset_with_extension_is_json_404_not_index(tmp_path: Path) -> None:
    app = create_app(
        Settings(database_url=_test_database_url()), web_dist_dir=_build_dist(tmp_path)
    )
    async with _spa_client(app) as client:
        missing_asset = await client.get("/assets/old-hash.js")
        assert missing_asset.status_code == 404
        assert missing_asset.headers["content-type"].startswith("application/json")
        assert missing_asset.json()["code"] == "not_found"
        assert "<html" not in missing_asset.text.lower()

        missing_file = await client.get("/missing.png")
        assert missing_file.status_code == 404
        assert missing_file.json()["code"] == "not_found"


async def test_healthz_still_works_with_spa_serving(tmp_path: Path) -> None:
    app = create_app(
        Settings(database_url=_test_database_url()), web_dist_dir=_build_dist(tmp_path)
    )
    async with _spa_client(app) as client:
        response = await client.get("/api/v1/healthz")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


async def test_unknown_api_path_stays_json_404(
    tmp_path: Path, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    app = create_app(
        Settings(database_url=_test_database_url()), web_dist_dir=_build_dist(tmp_path)
    )
    app.state.session_factory = session_factory
    # Seed a completed setup so the fail-closed gate lets the request reach
    # routing (pre-setup it correctly answers 403 setup_incomplete instead).
    async with session_factory() as db:
        db.add(SetupState(id=1, completed_at=utcnow()))
        db.add(
            User(
                username="admin",
                display_name="Admin",
                password_hash="unused",
                is_instance_admin=True,
            )
        )
        await db.commit()
    async with _spa_client(app) as client:
        response = await client.get("/api/v1/no-such-endpoint")
        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["code"] == "not_found"
        assert "<html" not in response.text.lower()


async def test_missing_dist_registers_no_fallback(tmp_path: Path) -> None:
    app = create_app(Settings(database_url=_test_database_url()), web_dist_dir=tmp_path / "absent")
    async with _spa_client(app) as client:
        response = await client.get("/my-tasks")
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"
