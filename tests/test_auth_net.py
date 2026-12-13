"""Client-IP derivation behind trusted proxies and throttle eviction."""

from __future__ import annotations

from starlette.requests import Request

from app.auth.net import client_ip
from app.auth.throttle import LoginThrottle
from app.config import Settings


def _request(peer: str, xff: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": headers,
        "client": (peer, 1234),
    }
    return Request(scope)


def _settings(*proxies: str) -> Settings:
    return Settings(trusted_proxies=list(proxies))


def test_untrusted_peer_ignores_spoofed_xff_entirely() -> None:
    settings = _settings("10.0.0.0/8")
    request = _request("203.0.113.9", "1.1.1.1, 2.2.2.2")
    assert client_ip(request, settings) == "203.0.113.9"


def test_trusted_append_proxy_keys_on_real_client_not_spoof() -> None:
    settings = _settings("10.0.0.0/8")
    # Append-style proxy: attacker supplied 9.9.9.9, proxy appended the
    # real client 198.51.100.7; peer is the trusted proxy itself.
    request = _request("10.0.0.5", "9.9.9.9, 198.51.100.7")
    assert client_ip(request, settings) == "198.51.100.7"


def test_trusted_chain_skips_trusted_hops_right_to_left() -> None:
    settings = _settings("10.0.0.0/8")
    request = _request("10.0.0.5", "9.9.9.9, 198.51.100.7, 10.0.0.9")
    assert client_ip(request, settings) == "198.51.100.7"


def test_all_trusted_chain_falls_back_to_leftmost() -> None:
    settings = _settings("10.0.0.0/8")
    request = _request("10.0.0.3", "10.0.0.1, 10.0.0.2")
    assert client_ip(request, settings) == "10.0.0.1"


def test_invalid_xff_entry_poisons_header_and_peer_wins() -> None:
    settings = _settings("10.0.0.0/8")
    request = _request("10.0.0.5", "bogus-entry, 198.51.100.7")
    assert client_ip(request, settings) == "10.0.0.5"
    request = _request("10.0.0.5", "9.9.9.9:4444, 198.51.100.7")
    assert client_ip(request, settings) == "10.0.0.5"


def test_mixed_ip_versions_do_not_raise() -> None:
    settings = _settings("10.0.0.0/8")
    request = _request("10.0.0.5", "9.9.9.9, 2001:db8::7")
    assert client_ip(request, settings) == "2001:db8::7"
    v6_settings = _settings("2001:db8::/32")
    request = _request("2001:db8::5", "9.9.9.9, 198.51.100.7")
    assert client_ip(request, v6_settings) == "198.51.100.7"


def test_trusted_peer_without_xff_is_peer() -> None:
    settings = _settings("10.0.0.0/8")
    assert client_ip(_request("10.0.0.5"), settings) == "10.0.0.5"
    assert client_ip(_request("10.0.0.5", ""), settings) == "10.0.0.5"


def test_exact_trusted_proxy_address() -> None:
    settings = _settings("192.0.2.1")
    request = _request("192.0.2.1", "9.9.9.9, 198.51.100.7")
    assert client_ip(request, settings) == "198.51.100.7"
    other = _request("192.0.2.2", "9.9.9.9, 198.51.100.7")
    assert client_ip(other, settings) == "192.0.2.2"


def test_throttle_evicts_expired_entries_when_bound_exceeded() -> None:
    clock = [1000.0]
    throttle = LoginThrottle(now=lambda: clock[0], max_tracked_keys=8)
    for index in range(20):
        throttle.record_failure(f"203.0.113.{index}")
    assert throttle.tracked_count() == 20

    clock[0] += 61.0
    # Any access past the bound opportunistically prunes expired keys.
    assert throttle.is_locked("203.0.113.0") is False
    assert throttle.tracked_count() <= 8


def test_throttle_lockout_expires_and_forgets() -> None:
    clock = [0.0]
    throttle = LoginThrottle(now=lambda: clock[0])
    for _ in range(5):
        throttle.record_failure("198.51.100.7")
    assert throttle.is_locked("198.51.100.7") is True
    clock[0] += 61.0
    assert throttle.is_locked("198.51.100.7") is False
    assert throttle.tracked_count() == 0
    # Counter forgotten too: one new failure does not relock.
    throttle.record_failure("198.51.100.7")
    assert throttle.is_locked("198.51.100.7") is False
