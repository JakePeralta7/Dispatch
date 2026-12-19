"""Transport contracts for app.auth: structural HTTP types, no web framework.

The behavior tests drive the pure logic through duck-typed fakes, so they
pass both before and after the protocol retype. The ratchet tests pin the
framework-free module sources and the pruned import-linter baseline; they
are red on main until the protocols land.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.auth.csrf import (
    clear_csrf_cookie,
    constant_time_equals,
    mint_csrf_token,
    set_csrf_cookie,
    validate_csrf_token,
)
from app.auth.net import client_ip, cookie_secure_for
from app.auth.sessions import clear_session_cookie, set_session_cookie
from app.auth.tokens import bearer_plaintext
from app.config import Settings

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"


def test_auth_transport_modules_import_no_web_framework() -> None:
    for module in ("net.py", "csrf.py", "sessions.py", "tokens.py"):
        source = (APP / "auth" / module).read_text(encoding="utf-8")
        assert "fastapi" not in source, module
        assert "starlette" not in source, module


def test_no_http_importlinter_baseline_is_pruned() -> None:
    text = (ROOT / ".importlinter").read_text(encoding="utf-8")
    section = text.split("[importlinter:contract:no-http-imports-below-api]", 1)[1]
    tail = section.split("ignore_imports =", 1)[1]
    entries = [line.strip() for line in tail.splitlines() if line.strip().startswith("app.")]
    assert entries == [
        "app.auth.deps -> fastapi",
        "app.auth.middleware -> fastapi",
        "app.db -> fastapi",
        "app.errors -> fastapi",
        "app.errors -> starlette",
    ]


def _request(
    *,
    peer: str = "203.0.113.9",
    scheme: str = "http",
    headers: dict[str, str] | None = None,
    cookies: dict[str, str] | None = None,
    settings: Settings | None = None,
    csrf_secret: bytes = b"csrf-secret",
) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=settings or Settings(cookie_secure=False, trusted_proxies=[]),
                csrf_secret=csrf_secret,
            )
        ),
        headers=headers or {},
        cookies=cookies or {},
        client=SimpleNamespace(host=peer),
        url=SimpleNamespace(scheme=scheme),
    )


class _Response:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def set_cookie(self, *args: Any, **kwargs: Any) -> None:
        self.calls.append((args, kwargs))

    @property
    def last(self) -> tuple[tuple[Any, ...], dict[str, Any]]:
        return self.calls[-1]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Bearer abc", "abc"),
        ("bearer abc", "abc"),
        ("Bearer  spaced ", "spaced"),
        ("Basic abc", None),
        ("Bearer ", None),
        ("", None),
    ],
)
def test_bearer_plaintext_parses_only_bearer(header: str, expected: str | None) -> None:
    request = SimpleNamespace(headers={"authorization": header})
    assert bearer_plaintext(request) == expected


def test_client_ip_ignores_spoofed_xff_from_untrusted_peer() -> None:
    settings = Settings(trusted_proxies=["10.0.0.0/8"])
    request = _request(peer="203.0.113.9", headers={"x-forwarded-for": "1.1.1.1, 2.2.2.2"})
    assert client_ip(request, settings) == "203.0.113.9"


def test_client_ip_walks_trusted_chain_right_to_left() -> None:
    settings = Settings(trusted_proxies=["10.0.0.0/8"])
    request = _request(peer="10.0.0.5", headers={"x-forwarded-for": "9.9.9.9, 198.51.100.7"})
    assert client_ip(request, settings) == "198.51.100.7"


def test_cookie_secure_for_scheme_and_trusted_proxy() -> None:
    settings = Settings(cookie_secure=False, trusted_proxies=[])
    assert cookie_secure_for(_request(scheme="http", settings=settings), settings) is False
    assert cookie_secure_for(_request(scheme="https", settings=settings), settings) is True

    proxy_settings = Settings(cookie_secure=False, trusted_proxies=["10.0.0.0/8"])
    proxied = _request(
        peer="10.0.0.5",
        scheme="http",
        headers={"x-forwarded-proto": "https"},
        settings=proxy_settings,
    )
    assert cookie_secure_for(proxied, proxy_settings) is True


def test_csrf_cookie_flags_and_clear() -> None:
    request = _request()
    response = _Response()

    set_csrf_cookie(response, request, "token-value")
    args, kwargs = response.last
    assert args == ("dispatch_csrf", "token-value")
    assert kwargs == {
        "path": "/",
        "max_age": 604800,
        "httponly": False,
        "secure": False,
        "samesite": "lax",
    }

    clear_csrf_cookie(response, request)
    args, kwargs = response.last
    assert args == ("dispatch_csrf", "")
    assert kwargs["max_age"] == 0
    assert kwargs["httponly"] is False
    assert kwargs["samesite"] == "lax"


def test_session_cookie_flags_and_clear() -> None:
    request = _request()
    response = _Response()

    set_session_cookie(response, request, "raw-token")
    args, kwargs = response.last
    assert args == ("dispatch_session", "raw-token")
    assert kwargs == {
        "path": "/",
        "max_age": 604800,
        "httponly": True,
        "secure": False,
        "samesite": "lax",
    }

    clear_session_cookie(response, request)
    args, kwargs = response.last
    assert args == ("dispatch_session", "")
    assert kwargs["max_age"] == 0
    assert kwargs["httponly"] is True
    assert kwargs["samesite"] == "lax"


def test_csrf_token_round_trip_is_session_bound() -> None:
    secret = b"a-per-process-secret"
    token = mint_csrf_token(secret, "session:a")
    assert validate_csrf_token(secret, "session:a", token) is True
    assert validate_csrf_token(secret, "session:b", token) is False
    assert validate_csrf_token(secret, "session:a", token + "tampered") is False
    assert validate_csrf_token(secret, "session:a", token.split(".")[0]) is False


def test_csrf_token_expiry_is_embedded_inside_the_mac() -> None:
    secret = b"a-per-process-secret"
    token = mint_csrf_token(secret, "session:a", now=1_000, max_age_seconds=60)
    assert token.split(".")[1] == "1060"
    assert validate_csrf_token(secret, "session:a", token, now=1_030) is True
    # The expiry second itself is still valid; one second later it is not.
    assert validate_csrf_token(secret, "session:a", token, now=1_060) is True
    assert validate_csrf_token(secret, "session:a", token, now=1_061) is False
    nonce, expiry, mac = token.split(".")
    extended = f"{nonce}.{int(expiry) + 1}.{mac}"
    assert validate_csrf_token(secret, "session:a", extended, now=1_030) is False


def test_csrf_constant_time_compare_tolerates_non_ascii() -> None:
    assert constant_time_equals("tökén", "tökén") is True
    assert constant_time_equals("tökén", "token") is False
    assert constant_time_equals(None, "token") is False
    secret = b"a-per-process-secret"
    assert validate_csrf_token(secret, "session:a", "nonce.1.tökén") is False
    assert validate_csrf_token(secret, "session:a", "x" * 300) is False
