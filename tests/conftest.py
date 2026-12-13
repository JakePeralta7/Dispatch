from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.main import create_app

# Every env var Settings understands (both spellings). Tests start from a
# clean environment and an empty cwd (so a developer's local `.env` next to
# the repo cannot leak in); individual tests set what they need.
_SETTINGS_ENV_KEYS = [
    "DISPATCH_BIND_HOST",
    "BIND_HOST",
    "DISPATCH_BIND_PORT",
    "BIND_PORT",
    "DATABASE_URL",
    "DISPATCH_DATABASE_URL",
    "DISPATCH_ATTACHMENT_DIR",
    "ATTACHMENT_DIR",
    "DISPATCH_TRUSTED_PROXIES",
    "TRUSTED_PROXIES",
    "DISPATCH_COOKIE_SECURE",
    "COOKIE_SECURE",
    "DISPATCH_LOG_LEVEL",
    "LOG_LEVEL",
]


@pytest.fixture(autouse=True)
def _clean_settings_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in _SETTINGS_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """A minimal async HTTP client against a fresh app (no DB yet)."""
    transport = httpx.ASGITransport(app=create_app(Settings()))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
