"""Dispatch adoption contracts for the shared `quoin-net` request-trust package.

Parity is checked against the decisions recorded for Dispatch in quoin-net's
host conformance table: the host wrappers keep their public names and policy
while the parsing, chain walk and Host/Origin normalization come from the
package.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import app.__main__ as entrypoint
from app.auth.net import client_ip, cookie_secure_for, is_trusted_peer
from app.config import Settings
from app.realtime.router import origin_matches

ROOT = Path(__file__).resolve().parents[1]

TRUSTED = ["10.0.0.0/8", "2001:db8::/32", "::1"]


def _request(
    peer: str | None,
    *,
    scheme: str = "http",
    headers: dict[str, str] | None = None,
) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=Settings())),
        headers=headers or {},
        cookies={},
        client=None if peer is None else SimpleNamespace(host=peer),
        url=SimpleNamespace(scheme=scheme),
    )


def test_quoin_net_pin_and_lock() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "quoin-net==0.1.0" in project["project"]["dependencies"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {entry["name"]: entry["version"] for entry in lock["package"]}
    assert locked["quoin-net"] == "0.1.0"


@pytest.mark.parametrize(
    ("peer", "forwarded_for", "expected"),
    [
        # The rows Dispatch owns in quoin-net's conformance table.
        ("203.0.113.9", "1.1.1.1, 2.2.2.2", "203.0.113.9"),
        ("10.0.0.5", None, "10.0.0.5"),
        ("10.0.0.5", "9.9.9.9, 198.51.100.7", "198.51.100.7"),
        ("10.0.0.5", "9.9.9.9, 198.51.100.7, 10.0.0.9", "198.51.100.7"),
        ("10.0.0.3", "10.0.0.1, 10.0.0.2", "10.0.0.1"),
        ("10.0.0.5", " , 198.51.100.7, ", "198.51.100.7"),
        # Poison-the-header: one bad hop anywhere keeps the peer.
        ("10.0.0.5", "198.51.100.7, bogus", "10.0.0.5"),
        ("10.0.0.5", "bogus, 198.51.100.7", "10.0.0.5"),
        ("10.0.0.5", "203.0.113.9, 10.0.0.2:1234", "10.0.0.5"),
        ("10.0.0.5", "9.9.9.9, 2001:db8::7", "9.9.9.9"),
        ("10.0.0.5", "9.9.9.9, 2001:db9::7", "2001:db9::7"),
        ("2001:db8::5", "9.9.9.9, 198.51.100.7", "198.51.100.7"),
        ("10.0.0.5", "203.0.113.9:443, [2001:db8::1]:8443", "10.0.0.5"),
        ("unknown", "1.1.1.1", "unknown"),
    ],
)
def test_client_ip_matches_quoin_dispatch_conformance(
    peer: str, forwarded_for: str | None, expected: str
) -> None:
    headers = {} if forwarded_for is None else {"x-forwarded-for": forwarded_for}
    assert client_ip(_request(peer, headers=headers), Settings(trusted_proxies=TRUSTED)) == (
        expected
    )


def test_client_ip_absent_peer_is_unknown() -> None:
    settings = Settings(trusted_proxies=TRUSTED)
    assert client_ip(_request(None), settings) == "unknown"
    assert client_ip(_request(""), settings) == "unknown"


def test_trusted_entry_policy_stays_lenient_and_masked() -> None:
    # Dispatch keeps its lenient configuration policy: malformed, wildcard and
    # hostname entries are ignored, and a host-bit CIDR still masks.
    trusted = ["10.0.0.0/8", "bogus", "*", "proxy.example.test", "192.168.1.5/24"]
    assert is_trusted_peer(_request("10.1.2.3"), trusted) is True
    assert is_trusted_peer(_request("192.168.1.9"), trusted) is True
    assert is_trusted_peer(_request("203.0.113.9"), trusted) is False
    assert is_trusted_peer(_request("not-an-ip"), trusted) is False


@pytest.mark.parametrize(
    ("scheme", "headers", "expected"),
    [
        ("http", {}, False),
        ("https", {}, True),
        ("http", {"x-forwarded-proto": "https"}, True),
        ("http", {"x-forwarded-proto": "HTTPS"}, True),
        ("http", {"x-forwarded-proto": "http"}, False),
        ("http", {"x-forwarded-proto": "https, http"}, False),
    ],
)
def test_cookie_secure_uses_whole_forwarded_scheme(
    scheme: str, headers: dict[str, str], expected: bool
) -> None:
    settings = Settings(cookie_secure=False, trusted_proxies=TRUSTED)
    request = _request("10.0.0.5", scheme=scheme, headers=headers)
    assert cookie_secure_for(request, settings) is expected


def test_cookie_secure_ignores_forwarded_scheme_from_untrusted_peer() -> None:
    settings = Settings(cookie_secure=False, trusted_proxies=TRUSTED)
    request = _request("203.0.113.9", headers={"x-forwarded-proto": "https"})
    assert cookie_secure_for(request, settings) is False


@pytest.mark.parametrize(
    ("host", "origin", "expected"),
    [
        ("example.com", "http://example.com", True),
        ("example.com:80", "http://example.com", True),
        ("example.com:443", "https://example.com", True),
        ("example.com", "https://example.com", True),
        ("example.com", "http://example.com:443", False),
        ("example.com", None, False),
        ("[::1]:8000", "http://[::1]:8000", True),
        ("[::1]:80", "http://[::1]", True),
        ("[::1]", "http://[::1]:8000", False),
        ("example.com", "ftp://example.com", False),
        ("example.com:8443", "https://example.com", False),
        ("example.com", "http://example.com:80", True),
        ("example.com", "https://evil.example", False),
    ],
)
def test_origin_matches_matches_quoin_dispatch_conformance(
    host: str, origin: str | None, expected: bool
) -> None:
    assert origin_matches(host, origin) is expected


def test_origin_matches_rejects_userinfo() -> None:
    # The shared parser refuses userinfo instead of silently reducing it to
    # the hostname; browsers never send it in Origin, so the stricter answer
    # is a hardening, not a functional change for real handshakes.
    assert origin_matches("example.com", "http://user:pass@example.com") is False


def test_entrypoint_disables_uvicorn_proxy_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_run(application: Any, **kwargs: Any) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(entrypoint.uvicorn, "run", fake_run)
    assert entrypoint.main() == 0
    # One forwarded-header authority only: uvicorn's default-on layer is off
    # and no boot-time allowlist is configured (ADR 0019).
    assert captured["proxy_headers"] is False
    assert "forwarded_allow_ips" not in captured
