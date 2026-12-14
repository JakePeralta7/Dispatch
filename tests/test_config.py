from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings


def _settings() -> Settings:
    # tests/conftest.py isolates env vars and cwd, so a developer's local
    # `.env` cannot leak into these pins.
    return Settings()


def test_defaults() -> None:
    settings = _settings()
    assert settings.bind_host == "127.0.0.1"
    assert settings.bind_port == 8000
    assert settings.database_url.startswith("postgresql+asyncpg://")
    assert settings.attachment_dir == Path("data/attachments")
    assert settings.attachment_max_bytes == 25 * 1024 * 1024
    assert settings.trusted_proxies == []
    assert settings.cookie_secure is False
    assert settings.log_level == "info"
    assert settings.enable_docs is False


def test_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("DISPATCH_BIND_PORT", "9000")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/dispatch")
    monkeypatch.setenv("DISPATCH_ATTACHMENT_DIR", "/data/attachments")
    monkeypatch.setenv("DISPATCH_ATTACHMENT_MAX_BYTES", "1234")
    monkeypatch.setenv("DISPATCH_COOKIE_SECURE", "true")
    monkeypatch.setenv("DISPATCH_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("DISPATCH_ENABLE_DOCS", "true")

    settings = _settings()
    assert settings.bind_host == "0.0.0.0"
    assert settings.bind_port == 9000
    assert settings.database_url == "postgresql+asyncpg://u:p@db:5432/dispatch"
    assert settings.attachment_dir == Path("/data/attachments")
    assert settings.attachment_max_bytes == 1234
    assert settings.cookie_secure is True
    assert settings.log_level == "debug"
    assert settings.enable_docs is True


def test_trusted_proxies_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_TRUSTED_PROXIES", "127.0.0.1, 10.0.0.0/8 ,")
    assert _settings().trusted_proxies == ["127.0.0.1", "10.0.0.0/8"]

    monkeypatch.setenv("DISPATCH_TRUSTED_PROXIES", "")
    assert _settings().trusted_proxies == []


def test_invalid_log_level_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_LOG_LEVEL", "shouty")
    with pytest.raises(ValidationError):
        _settings()


def test_bind_port_range_pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_BIND_PORT", "0")
    with pytest.raises(ValidationError):
        _settings()
    monkeypatch.setenv("DISPATCH_BIND_PORT", "70000")
    with pytest.raises(ValidationError):
        _settings()
