"""Session-factory bootstrap: fallback policy, caching and the realtime ratchet."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI

from app import db as db_module
from app.realtime import manager as manager_module
from app.realtime.manager import resolve_session_factory


def _app(**state: object) -> FastAPI:
    app = FastAPI()
    for key, value in state.items():
        setattr(app.state, key, value)
    return app


def _capture_url(seen: list[str], engine: object) -> Callable[..., object]:
    def _fake(url: str, **_kwargs: object) -> object:
        seen.append(url)
        return engine

    return _fake


def _record(calls: list[Any], label: str, result: object) -> Callable[..., object]:
    def _fake(*args: object, **_kwargs: object) -> object:
        calls.append((label, args))
        return result

    return _fake


def test_existing_factory_short_circuits(monkeypatch: pytest.MonkeyPatch) -> None:
    factory = object()
    app = _app(session_factory=factory)
    calls: list[Any] = []
    monkeypatch.setattr(db_module, "create_engine", _record(calls, "engine", object()))
    monkeypatch.setattr(db_module, "create_session_factory", _record(calls, "factory", object()))
    assert db_module.ensure_session_factory(app) is factory
    assert calls == []


def test_settings_url_builds_from_settings_and_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = SimpleNamespace(database_url="postgresql+asyncpg://u:p@db:5432/x")
    app = _app(settings=settings)
    engine, factory = object(), object()
    calls: list[Any] = []
    monkeypatch.setattr(
        db_module, "create_engine_from_settings", _record(calls, "from_settings", engine)
    )
    monkeypatch.setattr(db_module, "create_engine", _record(calls, "engine", object()))
    monkeypatch.setattr(db_module, "create_session_factory", _record(calls, "factory", factory))
    assert db_module.ensure_session_factory(app) is factory
    assert calls == [("from_settings", (settings,)), ("factory", (engine,))]
    assert app.state.engine is engine
    assert db_module.ensure_session_factory(app) is factory
    assert len(calls) == 2


@pytest.mark.parametrize("database_url", [None, ""])
def test_settings_without_a_url_uses_the_default_engine(
    monkeypatch: pytest.MonkeyPatch, database_url: str | None
) -> None:
    app = _app(settings=SimpleNamespace(database_url=database_url))
    engine, factory = object(), object()
    seen: list[str] = []
    monkeypatch.setattr(
        db_module,
        "create_engine_from_settings",
        lambda *a, **k: pytest.fail("settings engine must not be used without a URL"),
    )
    monkeypatch.setattr(db_module, "create_engine", _capture_url(seen, engine))
    monkeypatch.setattr(db_module, "create_session_factory", lambda e: factory)
    assert db_module.ensure_session_factory(app) is factory
    assert seen == [db_module.DEFAULT_DATABASE_URL]


def test_missing_settings_uses_the_default_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app()
    engine, factory = object(), object()
    seen: list[str] = []
    monkeypatch.setattr(db_module, "create_engine", _capture_url(seen, engine))
    monkeypatch.setattr(db_module, "create_session_factory", lambda e: factory)
    assert db_module.ensure_session_factory(app) is factory
    assert seen == [db_module.DEFAULT_DATABASE_URL]


def test_realtime_resolver_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()
    factory = object()
    called: list[FastAPI] = []

    def _capture_app(app: FastAPI) -> object:
        called.append(app)
        return factory

    monkeypatch.setattr(manager_module, "ensure_session_factory", _capture_app)
    assert resolve_session_factory(app) is factory
    assert called == [app]


def test_realtime_manager_holds_no_bootstrap_copy() -> None:
    source = (Path(__file__).parents[1] / "app" / "realtime" / "manager.py").read_text(
        encoding="utf-8"
    )
    for token in [
        "postgresql+asyncpg://dispatch:dispatch@localhost",
        "create_engine_from_settings",
        "create_engine(",
        "create_session_factory",
    ]:
        assert token not in source, token
    assert "ensure_session_factory(app)" in source


def test_db_module_never_imports_the_settings_singleton() -> None:
    source = (Path(__file__).parents[1] / "app" / "db.py").read_text(encoding="utf-8")
    assert "from app.config import" not in source
