"""Ratchet: shared auth primitives come from the exact-pinned quoin-auth.

Behavior tests stay in their original modules; this file only pins the
dependency and proves the host thinned its duplicates instead of keeping a
second implementation behind the package import. Host policy that must not
move into the package (cookie names, TTL, secret custody, session storage,
database setup adapter) is pinned here too.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
AUTH = ROOT / "app" / "auth"
PIN = "quoin-auth==0.1.0"


def _pyproject() -> dict[str, Any]:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _lock() -> dict[str, Any]:
    return tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))


def _source(module: str) -> str:
    return (AUTH / module).read_text(encoding="utf-8")


def test_quoin_auth_is_exactly_pinned_in_pyproject() -> None:
    dependencies = _pyproject()["project"]["dependencies"]
    quoin = [
        dependency
        for dependency in dependencies
        if dependency.lower().replace("_", "-").startswith("quoin-auth")
    ]
    assert quoin == [PIN]


def test_uv_lock_pins_quoin_auth_0_1_0_from_pypi() -> None:
    packages = [package for package in _lock()["package"] if package["name"] == "quoin-auth"]
    assert len(packages) == 1
    package = packages[0]
    assert package["version"] == "0.1.0"
    assert package["source"] == {"registry": "https://pypi.org/simple"}
    assert package["wheels"], "uv.lock carries no hashed wheel for quoin-auth"


def test_csrf_delegates_codec_and_binding_to_package() -> None:
    source = _source("csrf.py")
    assert "from quoin_auth import" in source
    for symbol in ("CsrfCodec", "constant_time_equals", "session_binding"):
        assert symbol in source, symbol
    for duplicate in ("hmac.", "hashlib.", "def _expected_mac", "token.split"):
        assert duplicate not in source, duplicate


def test_cookie_helper_builds_attributes_with_package() -> None:
    source = _source("cookies.py")
    assert "from quoin_auth import" in source
    assert "cookie_args" in source
    for duplicate in ('"path": "/"', '"samesite":', '"httponly":'):
        assert duplicate not in source, duplicate


def test_session_hashing_comes_from_package() -> None:
    source = _source("sessions.py")
    assert "from quoin_auth import" in source
    for symbol in ("hash_session_token", "new_session_token"):
        assert symbol in source, symbol
    assert "hashlib" not in source


def test_setup_token_module_reexports_package_policy() -> None:
    source = _source("setup_token.py")
    assert "from quoin_auth.setup_token import" in source
    for symbol in (
        "SetupTokenPolicy",
        "SetupTokenState",
        "hash_setup_token",
        "mint_setup_token",
    ):
        assert symbol in source, symbol
    for duplicate in ("class SetupTokenPolicy", "def mint_setup_token", "hmac.", "hashlib."):
        assert duplicate not in source, duplicate


def test_setup_db_adapter_keeps_persistence_policy() -> None:
    source = _source("setup.py")
    assert "from app.auth.setup_token import" in source
    assert "pg_advisory_xact_lock" in source
    assert 'logger.info("setup_token=%s", token)' in source


def test_host_cookie_policy_is_retained() -> None:
    csrf = _source("csrf.py")
    sessions = _source("sessions.py")
    assert 'CSRF_COOKIE = "dispatch_csrf"' in csrf
    assert "CSRF_MAX_AGE_SECONDS = 7 * 24 * 60 * 60" in csrf
    assert 'SESSION_COOKIE = "dispatch_session"' in sessions
    assert "ABSOLUTE_EXPIRY = timedelta(days=7)" in sessions


def test_auth_primitives_have_no_local_reimplementation() -> None:
    for module in ("csrf.py", "cookies.py", "sessions.py", "setup_token.py"):
        source = _source(module)
        assert "hmac.compare_digest" not in source, module
        assert "hashlib.sha256" not in source, module
