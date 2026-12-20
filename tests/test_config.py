from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings
from app.db import (
    DEFAULT_DATABASE_URL,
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
    assert settings.settings_key.get_secret_value() == ""
    assert settings.db_pool_size == DEFAULT_POOL_SIZE
    assert settings.db_max_overflow == DEFAULT_MAX_OVERFLOW
    assert settings.db_pool_timeout_seconds == DEFAULT_POOL_TIMEOUT_SECONDS
    assert settings.db_pool_recycle_seconds == DEFAULT_POOL_RECYCLE_SECONDS
    assert settings.db_statement_timeout_ms == DEFAULT_STATEMENT_TIMEOUT_MS


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return imported


def test_database_url_default_is_the_shared_literal() -> None:
    # One DSN literal: Settings' local-development default is app.defaults'
    # DEFAULT_DATABASE_URL, never a second copy that could drift.
    assert _settings().database_url == DEFAULT_DATABASE_URL


def test_default_dsn_literal_lives_only_in_app_defaults() -> None:
    app_dir = Path(__file__).parents[1] / "app"
    literal = "postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch"
    hits = sorted(
        path.relative_to(app_dir).as_posix()
        for path in app_dir.rglob("*.py")
        if literal in path.read_text(encoding="utf-8")
    )
    assert hits == ["defaults.py"]


def test_config_stays_free_of_http_and_db_imports() -> None:
    # The no-http-imports-below-api contract only sees direct imports, so pin
    # app.config here too: it must not regain FastAPI/SQLAlchemy (or app.db)
    # through any import, direct or re-exported.
    imported = _imported_modules(Path(__file__).parents[1] / "app" / "config.py")
    assert imported.isdisjoint({"fastapi", "starlette", "sqlalchemy", "app.db"})
    assert "app.defaults" in imported


def test_defaults_module_is_dependency_free() -> None:
    imported = _imported_modules(Path(__file__).parents[1] / "app" / "defaults.py")
    assert imported - {"__future__"} == set()


def test_pool_defaults_match_app_db_constants() -> None:
    # app/db.py's URL-only defaults must pin the Settings defaults exactly:
    # CLI/test fallbacks build engines from bare URLs and rely on it.
    settings = _settings()
    assert DEFAULT_POOL_SIZE == settings.db_pool_size
    assert DEFAULT_MAX_OVERFLOW == settings.db_max_overflow
    assert DEFAULT_POOL_TIMEOUT_SECONDS == settings.db_pool_timeout_seconds
    assert DEFAULT_POOL_RECYCLE_SECONDS == settings.db_pool_recycle_seconds
    assert DEFAULT_STATEMENT_TIMEOUT_MS == settings.db_statement_timeout_ms


def test_bootstrap_env_overrides_still_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("DISPATCH_BIND_PORT", "9000")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/dispatch")
    monkeypatch.setenv("DISPATCH_ATTACHMENT_DIR", "/data/attachments")
    monkeypatch.setenv("DISPATCH_DB_POOL_SIZE", "7")
    monkeypatch.setenv("DISPATCH_DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("DISPATCH_DB_POOL_TIMEOUT_SECONDS", "9")
    monkeypatch.setenv("DISPATCH_DB_POOL_RECYCLE_SECONDS", "111")
    monkeypatch.setenv("DISPATCH_DB_STATEMENT_TIMEOUT_MS", "2222")
    monkeypatch.setenv("DISPATCH_SETTINGS_KEY", "k" * 40)

    settings = _settings()
    assert settings.bind_host == "0.0.0.0"
    assert settings.bind_port == 9000
    assert settings.database_url == "postgresql+asyncpg://u:p@db:5432/dispatch"
    assert settings.attachment_dir == Path("/data/attachments")
    assert settings.db_pool_size == 7
    assert settings.db_max_overflow == 3
    assert settings.db_pool_timeout_seconds == 9
    assert settings.db_pool_recycle_seconds == 111
    assert settings.db_statement_timeout_ms == 2222
    assert settings.settings_key.get_secret_value() == "k" * 40
    assert "k" * 40 not in repr(settings.settings_key)


def test_runtime_env_vars_are_ignored_by_bootstrap_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Moved runtime env vars are never live configuration."""
    monkeypatch.setenv("DISPATCH_ATTACHMENT_MAX_BYTES", "1234")
    monkeypatch.setenv("DISPATCH_COOKIE_SECURE", "true")
    monkeypatch.setenv("DISPATCH_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("DISPATCH_ENABLE_DOCS", "true")
    monkeypatch.setenv("DISPATCH_TRUSTED_PROXIES", "127.0.0.1,10.0.0.0/8")
    monkeypatch.setenv("DISPATCH_OIDC_ENABLED", "true")
    monkeypatch.setenv("DISPATCH_OIDC_ISSUER_URL", "https://issuer.example.com")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_ID", "dispatch-web")
    monkeypatch.setenv("DISPATCH_OIDC_CLIENT_SECRET", "shh-secret")
    monkeypatch.setenv("DISPATCH_OIDC_REDIRECT_URI", "https://app.example.com/cb")
    monkeypatch.setenv("DISPATCH_RETENTION_ENABLED", "false")
    monkeypatch.setenv("DISPATCH_RETENTION_ACTIVITY_DAYS", "45")
    monkeypatch.setenv("TRUSTED_PROXIES", "192.0.2.1")
    monkeypatch.setenv("LOG_LEVEL", "error")

    settings = _settings()
    assert settings.attachment_max_bytes == 25 * 1024 * 1024
    assert settings.cookie_secure is False
    assert settings.log_level == "info"
    assert settings.enable_docs is False
    assert settings.trusted_proxies == []
    assert settings.oidc_enabled is False
    assert settings.oidc_issuer_url == ""
    assert settings.oidc_client_id == ""
    assert settings.oidc_client_secret.get_secret_value() == ""
    assert settings.oidc_redirect_uri == ""
    assert settings.oidc_configured is False
    assert settings.retention_enabled is True
    assert settings.retention_activity_days == 90


def test_explicit_runtime_values_still_work_for_effective_snapshots() -> None:
    csv_proxies: Any = "127.0.0.1, 10.0.0.0/8 ,"
    debug_level: Any = "DEBUG"
    settings = Settings(
        trusted_proxies=csv_proxies,
        cookie_secure=True,
        log_level=debug_level,
        enable_docs=True,
    )
    assert settings.trusted_proxies == ["127.0.0.1", "10.0.0.0/8"]
    assert settings.cookie_secure is True
    assert settings.log_level == "debug"
    assert settings.enable_docs is True
    empty_csv: Any = ""
    assert Settings(trusted_proxies=empty_csv).trusted_proxies == []


def test_invalid_runtime_values_rejected_when_explicit() -> None:
    bad_level: Any = "shouty"
    with pytest.raises(ValidationError):
        Settings(log_level=bad_level)


def test_bind_port_range_pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPATCH_BIND_PORT", "0")
    with pytest.raises(ValidationError):
        _settings()
    monkeypatch.setenv("DISPATCH_BIND_PORT", "70000")
    with pytest.raises(ValidationError):
        _settings()


def test_settings_key_requires_high_entropy_length_when_set() -> None:
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(settings_key=SecretStr("too-short"))
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(settings_key=SecretStr("x" * 31))
    valid = Settings(settings_key=SecretStr("x" * 32))
    assert valid.settings_key.get_secret_value() == "x" * 32
    assert "x" * 32 not in repr(valid)


@pytest.mark.parametrize("raw_key", ["short-secret-key", "x" * 31])
def test_settings_key_validation_error_never_contains_raw_key(
    raw_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_input: Any = raw_key
    with pytest.raises(ValidationError) as excinfo:
        Settings(settings_key=key_input)
    assert raw_key not in str(excinfo.value)
    assert raw_key not in repr(excinfo.value)
    assert raw_key not in repr(excinfo.value.errors())

    monkeypatch.setenv("DISPATCH_SETTINGS_KEY", raw_key)
    with pytest.raises(ValidationError) as env_exc:
        Settings()
    assert raw_key not in str(env_exc.value)
    assert raw_key not in repr(env_exc.value)
    assert raw_key not in repr(env_exc.value.errors())


def test_settings_key_env_dotenv_error_and_other_field_mismatch_never_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_key = "dotenv-secret-short-key"
    (Path.cwd() / ".env").write_text(f"DISPATCH_SETTINGS_KEY={raw_key}\n", encoding="utf-8")
    with pytest.raises(ValidationError) as excinfo:
        Settings()
    assert raw_key not in str(excinfo.value)
    assert raw_key not in repr(excinfo.value.errors())
    (Path.cwd() / ".env").unlink()

    valid_key = "valid-secret-key-" + "v" * 40
    valid_input: Any = valid_key
    with pytest.raises(ValidationError) as mismatch:
        Settings(settings_key=valid_input, bind_port=0)
    assert valid_key not in str(mismatch.value)
    assert valid_key not in repr(mismatch.value.errors())

    monkeypatch.setenv("DISPATCH_SETTINGS_KEY", raw_key)
    with pytest.raises(ValidationError) as env_short:
        Settings()
    assert raw_key not in repr(env_short.value.errors())


def test_oidc_defaults_off_and_unconfigured() -> None:
    settings = _settings()
    assert settings.oidc_enabled is False
    assert settings.oidc_issuer_url == ""
    assert settings.oidc_client_id == ""
    assert settings.oidc_client_secret.get_secret_value() == ""
    assert settings.oidc_redirect_uri == ""
    assert settings.oidc_configured is False


def test_oidc_explicit_wiring_and_configured_matrix() -> None:
    settings = Settings(
        oidc_enabled=True,
        oidc_issuer_url="https://issuer.example.com/ ",
        oidc_client_id="dispatch-web",
        oidc_client_secret=SecretStr("shh-secret"),
        oidc_redirect_uri="https://app.example.com/cb",
    )
    assert settings.oidc_enabled is True
    assert settings.oidc_issuer_url == "https://issuer.example.com"
    assert settings.oidc_client_secret.get_secret_value() == "shh-secret"
    assert "shh-secret" not in repr(settings.oidc_client_secret)
    assert settings.oidc_configured is True

    # Enabled flag alone is not configured: each missing wire drops it.
    assert Settings(oidc_enabled=True).oidc_configured is False
    assert (
        Settings(
            oidc_enabled=True,
            oidc_issuer_url="https://issuer.example.com",
            oidc_client_id="dispatch-web",
        ).oidc_configured
        is False
    )
    assert (
        Settings(
            oidc_enabled=True,
            oidc_issuer_url="https://issuer.example.com",
            oidc_redirect_uri="https://app.example.com/cb",
        ).oidc_configured
        is False
    )
    assert (
        Settings(
            oidc_enabled=True,
            oidc_client_id="dispatch-web",
            oidc_redirect_uri="https://app.example.com/cb",
        ).oidc_configured
        is False
    )
    assert (
        Settings(oidc_enabled=False, oidc_issuer_url="https://issuer.example.com").oidc_configured
        is False
    )
    with pytest.raises(ValidationError, match="absolute http"):
        Settings(oidc_issuer_url="issuer.example.com")
    with pytest.raises(ValidationError, match="absolute http"):
        Settings(oidc_redirect_uri="/api/v1/auth/oidc/callback")


def test_pool_must_fit_startup_migration_lock_connections() -> None:
    # 1+0 cannot hold the lock connection plus the migration connection.
    with pytest.raises(ValidationError, match="startup migration lock"):
        Settings(db_pool_size=1, db_max_overflow=0)
    # Boundary and defaults fit.
    assert Settings(db_pool_size=2, db_max_overflow=0).db_pool_size == 2
    assert Settings(db_pool_size=1, db_max_overflow=1).db_pool_size == 1
    defaults = _settings()
    assert defaults.db_pool_size == 10 and defaults.db_max_overflow == 5


def test_webhook_allowed_hosts_accepts_comma_separated_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DISPATCH_WEBHOOK_ALLOWED_HOSTS", "hooks.internal, 10.0.0.0/8 ,")
    settings = _settings()
    assert settings.webhook_allowed_hosts == ["hooks.internal", "10.0.0.0/8"]


def test_webhook_retry_cap_must_not_be_below_the_base() -> None:
    with pytest.raises(ValidationError):
        Settings(webhook_retry_base_seconds=120, webhook_retry_max_seconds=60)


def test_webhook_private_targets_are_denied_by_default() -> None:
    settings = _settings()
    assert settings.webhook_allow_private_targets is False
    assert settings.webhook_allowed_hosts == []
