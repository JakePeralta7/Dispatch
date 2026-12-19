"""Setup-completion cache: the fail-closed gate's app.state memo.

Database-free on purpose: a fake session factory plus a patched
``is_setup_completed`` counts how often the gate actually reads setup
state, which is exactly the acceptance property (at most one setup query
on the hot path). The DB-backed suite covers the same code end to end.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI

from app.auth import middleware
from app.auth.middleware import (
    SetupCompletionCache,
    mark_setup_completed,
    prime_setup_cache,
    register_guards,
)
from tests.auth_helpers import real_client


@asynccontextmanager
async def _fake_session() -> AsyncIterator[object]:
    """A stand-in DB session: the gate only passes it to the patched check."""
    yield object()


def _fake_session_factory() -> object:
    return _fake_session()


def _guarded_app() -> FastAPI:
    """A bare app carrying only the setup/CSRF guard plus one gated probe."""
    application = FastAPI()
    register_guards(application)

    @application.get("/api/v1/probe")
    async def probe() -> dict[str, bool]:
        return {"ok": True}

    application.state.session_factory = _fake_session_factory
    return application


def _install_setup_counter(monkeypatch: pytest.MonkeyPatch, *, completed: bool) -> list[int]:
    """Count is_setup_completed calls; return the shared call list."""
    calls: list[int] = []

    async def fake_is_setup_completed(db: object) -> bool:
        calls.append(1)
        return completed

    monkeypatch.setattr(middleware, "is_setup_completed", fake_is_setup_completed)
    return calls


async def test_gate_reads_setup_once_then_serves_from_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = _guarded_app()
    calls = _install_setup_counter(monkeypatch, completed=True)
    async with real_client(application) as client:
        for _ in range(3):
            response = await client.get("/api/v1/probe")
            assert response.status_code == 200, response.text
    assert len(calls) == 1


async def test_primed_cache_skips_the_query(monkeypatch: pytest.MonkeyPatch) -> None:
    application = _guarded_app()
    calls = _install_setup_counter(monkeypatch, completed=True)
    await prime_setup_cache(application)
    assert len(calls) == 1
    async with real_client(application) as client:
        assert (await client.get("/api/v1/probe")).status_code == 200
    assert len(calls) == 1


async def test_mark_setup_completed_flips_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    application = _guarded_app()
    calls = _install_setup_counter(monkeypatch, completed=False)
    async with real_client(application) as client:
        blocked = await client.get("/api/v1/probe")
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "setup_incomplete"
        mark_setup_completed(application)
        assert (await client.get("/api/v1/probe")).status_code == 200
    assert len(calls) == 1


async def test_incomplete_answer_expires_after_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = _guarded_app()
    calls = _install_setup_counter(monkeypatch, completed=False)
    now = [100.0]
    application.state.setup_cache = SetupCompletionCache(ttl_seconds=5.0, clock=lambda: now[0])
    async with real_client(application) as client:
        assert (await client.get("/api/v1/probe")).status_code == 403
        assert (await client.get("/api/v1/probe")).status_code == 403
        assert len(calls) == 1
        now[0] += 5.0
        assert (await client.get("/api/v1/probe")).status_code == 403
    assert len(calls) == 2


def test_completed_answer_is_terminal() -> None:
    now = [0.0]
    cache = SetupCompletionCache(ttl_seconds=5.0, clock=lambda: now[0])
    cache.prime(True)
    now[0] = 10_000.0
    assert cache.cached() is True
