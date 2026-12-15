from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.db import (
    DEFAULT_MAX_OVERFLOW,
    DEFAULT_POOL_RECYCLE_SECONDS,
    DEFAULT_POOL_SIZE,
    DEFAULT_POOL_TIMEOUT_SECONDS,
    DEFAULT_STATEMENT_TIMEOUT_MS,
)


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
    assert settings.db_pool_size == DEFAULT_POOL_SIZE
    assert settings.db_max_overflow == DEFAULT_MAX_OVERFLOW
    assert settings.db_pool_timeout_seconds == DEFAULT_POOL_TIMEOUT_SECONDS
    assert settings.db_pool_recycle_seconds == DEFAULT_POOL_RECYCLE_SECONDS
    assert settings.db_statement_timeout_ms == DEFAULT_STATEMENT_TIMEOUT_MS


def test_pool_defaults_match_app_db_constants() -> None:
    # app/db.py's URL-only defaults must pin the Settings defaults exactly:
    # CLI/test fallbacks build engines from bare URLs and rely on it.
    settings = _settings()
    assert DEFAULT_POOL_SIZE == settings.db_pool_size
    assert DEFAULT_MAX_OVERFLOW == settings.db_max_overflow
    assert DEFAULT_POOL_TIMEOUT_SECONDS == settings.db_pool_timeout_seconds
    assert DEFAULT_POOL_RECYCLE_SECONDS == settings.db_pool_recycle_seconds
    assert DEFAULT_STATEMENT_TIMEOUT_MS == settings.db_statement_timeout_ms


def test_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("DISPATCH_BIND_PORT", "9000")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/dispatch")
    monkeypatch.setenv("DISPATCH_ATTACHMENT_DIR", "/data/attachments")
    monkeypatch.setenv("DISPATCH_ATTACHMENT_MAX_BYTES", "1234")
    monkeypatch.setenv("DISPATCH_COOKIE_SECURE", "true")
    monkeypatch.setenv("DISPATCH_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("DISPATCH_ENABLE_DOCS", "true")
    monkeypatch.setenv("DISPATCH_DB_POOL_SIZE", "7")
    monkeypatch.setenv("DISPATCH_DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("DISPATCH_DB_POOL_TIMEOUT_SECONDS", "9")
    monkeypatch.setenv("DISPATCH_DB_POOL_RECYCLE_SECONDS", "111")
    monkeypatch.setenv("DISPATCH_DB_STATEMENT_TIMEOUT_MS", "2222")

    settings = _settings()
    assert settings.bind_host == "0.0.0.0"
    assert settings.bind_port == 9000
    assert settings.database_url == "postgresql+asyncpg://u:p@db:5432/dispatch"
    assert settings.attachment_dir == Path("/data/attachments")
    assert settings.attachment_max_bytes == 1234
    assert settings.cookie_secure is True
    assert settings.log_level == "debug"
    assert settings.enable_docs is True
    assert settings.db_pool_size == 7
    assert settings.db_max_overflow == 3
    assert settings.db_pool_timeout_seconds == 9
    assert settings.db_pool_recycle_seconds == 111
    assert settings.db_statement_timeout_ms == 2222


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


def test_oidc_defaults_off_and_unconfigured() -> None:
    settings = _settings()
    assert settings.oidc_enabled is False
    assert settings.oidc_issuer_url == ""
    assert settings.oidc_client_id == ""
    assert settings.oidc_client_secret.get_secret_value() == ""
    assert settings.oidc_redirect_uri == ""
    assert settings.oidc_configured is False


def test_oidc_env_wiring_and_configured_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_OIDC_ENABLED", "true")
    monkeypatch.setenv("DISPATCH_OIDC_ISSUER_URL", "https://issuer.example.com/ ")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_ID", "dispatch-web")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "shh-secret")
    monkeypatch.setenv("DISPATCH_OIDC_REDIRECT_URI", "https://app.example.com/cb")
    settings = _settings()
    assert settings.oidc_enabled is True
    assert settings.oidc_issuer_url == "https://issuer.example.com"
    assert settings.oidc_client_secret.get_secret_value() == "shh-secret"
    assert "shh-secret" not in repr(settings.oidc_client_secret)
    assert settings.oidc_configured is True

    # Enabled flag alone is not configured: each missing wire drops it.
    for key in (
        "DISPATCH_OIDC_ISSUER_URL",
        "DISPATCH_OIDC_CLIENT_ID",
        "DISPATCH_OIDC_REDIRECT_URI",
    ):
        monkeypatch.delenv(key, raising=False)
        assert _settings().oidc_configured is False, key
        monkeypatch.setenv(key, "https://issuer.example.com")
    monkeypatch.setenv("DISPATCH_OIDC_ENABLED", "false")
    assert _settings().oidc_configured is False


def test_pool_must_fit_startup_migration_lock_connections() -> None:
    # 1+0 cannot hold the lock connection plus the migration connection.
    with pytest.raises(ValidationError, match="startup migration lock"):
        Settings(db_pool_size=1, db_max_overflow=0)
    # Boundary and defaults fit.
    assert Settings(db_pool_size=2, db_max_overflow=0).db_pool_size == 2
    assert Settings(db_pool_size=1, db_max_overflow=1).db_pool_size == 1
    defaults = _settings()
    assert defaults.db_pool_size == 10 and defaults.db_max_overflow == 5
