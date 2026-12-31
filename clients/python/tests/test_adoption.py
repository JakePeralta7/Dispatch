"""Quoin-client adoption: exact pin, no path dep, genuine shared use."""

from __future__ import annotations

import tomllib
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


def _project() -> dict:
    return tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))


def test_quoin_client_runtime_dependency_is_exact_pinned() -> None:
    dependencies = _project()["project"]["dependencies"]
    assert dependencies.count("quoin-client==0.1.0") == 1
    assert not any(
        dep.startswith("quoin-client @") or "quoin-client @ file" in dep for dep in dependencies
    )
    assert not any("/quoin-client" in dep for dep in dependencies)


def test_quoin_client_genuine_shared_use() -> None:
    from quoin_client.plugins.base import PluginIssue as QuoinPluginIssue
    from quoin_client.plugins.base import PluginSlot as QuoinPluginSlot
    from quoin_client.plugins.builtin.auth import AuthPlugin as QuoinAuthPlugin
    from quoin_client.plugins.builtin.correlation import (
        CorrelationPlugin as QuoinCorrelationPlugin,
    )
    from quoin_client.plugins.builtin.idempotency import (
        IdempotencyPlugin as QuoinIdempotencyPlugin,
    )
    from quoin_client.plugins.builtin.redaction import RedactionPlugin as QuoinRedactionPlugin
    from quoin_client.plugins.builtin.url_guard import UrlGuardPlugin as QuoinUrlGuardPlugin
    from quoin_client.testing import FakeTransport as QuoinFakeTransport
    from quoin_client.transport import HttpxAsyncTransport as QuoinHttpxAsyncTransport
    from quoin_client.transport import HttpxSyncTransport as QuoinHttpxSyncTransport

    from dispatch_client.plugins.base import PluginIssue, PluginSlot
    from dispatch_client.plugins.builtin import (
        AuthPlugin,
        CorrelationPlugin,
        IdempotencyPlugin,
        RedactionPlugin,
        UrlGuardPlugin,
    )
    from dispatch_client.testing import FakeTransport
    from dispatch_client.transport import HttpxAsyncTransport, HttpxSyncTransport

    assert FakeTransport is QuoinFakeTransport
    assert issubclass(HttpxSyncTransport, QuoinHttpxSyncTransport)
    assert issubclass(HttpxAsyncTransport, QuoinHttpxAsyncTransport)

    assert PluginIssue is QuoinPluginIssue
    assert PluginSlot is QuoinPluginSlot

    # Builtins are thin Dispatch adapters delegating to quoin-client generic plugins.
    auth = AuthPlugin.__init__
    assert auth is not None
    # Composition: wrappers delegate to quoin implementations.
    from pydantic import SecretStr

    assert isinstance(AuthPlugin(SecretStr("t"))._impl, QuoinAuthPlugin)
    assert isinstance(CorrelationPlugin()._impl, QuoinCorrelationPlugin)
    assert isinstance(IdempotencyPlugin()._impl, QuoinIdempotencyPlugin)
    assert isinstance(RedactionPlugin()._impl, QuoinRedactionPlugin)
    assert isinstance(
        UrlGuardPlugin("https://dispatch.example.com/api/v1")._impl,
        QuoinUrlGuardPlugin,
    )
