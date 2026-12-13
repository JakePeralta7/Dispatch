"""Peer-IP and cookie-security decisions shared by throttling and cookies."""

from __future__ import annotations

import ipaddress

from fastapi import Request

from app.config import Settings


def _parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def peer_host(request: Request) -> str:
    """The direct peer host as seen by the server (never a forwarded value)."""
    if request.client is None:
        return ""
    return request.client.host or ""


def is_trusted_peer(request: Request, trusted_proxies: list[str]) -> bool:
    """Whether the direct peer matches a configured proxy address or CIDR."""
    peer = _parse_ip(peer_host(request))
    if peer is None:
        return False
    for entry in trusted_proxies:
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            if "/" in candidate:
                if peer in ipaddress.ip_network(candidate, strict=False):
                    return True
            elif peer == ipaddress.ip_address(candidate):
                return True
        except ValueError:
            continue
    return False


def client_ip(request: Request, settings: Settings) -> str:
    """Throttling/source IP: X-Forwarded-For only from a trusted peer.

    When honoured, the left-most forwarded entry is the originating client
    as reported by the trusted proxy chain.
    """
    if is_trusted_peer(request, settings.trusted_proxies):
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    return peer_host(request) or "unknown"


def cookie_secure_for(request: Request, settings: Settings) -> bool:
    """Secure iff configured, the scheme is https, or a trusted proxy says so."""
    if settings.cookie_secure:
        return True
    if request.url.scheme == "https":
        return True
    if is_trusted_peer(request, settings.trusted_proxies):
        return request.headers.get("x-forwarded-proto", "").lower() == "https"
    return False
