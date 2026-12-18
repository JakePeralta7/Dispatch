"""Peer-IP and cookie-security decisions shared by throttling and cookies."""

from __future__ import annotations

import ipaddress

from app.auth.protocols import RequestLike
from app.config import Settings

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def _parse_ip(value: str) -> IpAddress | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _trusted_networks(
    trusted_proxies: list[str],
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in trusted_proxies:
        candidate = entry.strip()
        if not candidate:
            continue
        try:
            if "/" in candidate:
                networks.append(ipaddress.ip_network(candidate, strict=False))
            else:
                address = ipaddress.ip_address(candidate)
                networks.append(ipaddress.ip_network(address))
        except ValueError:
            continue
    return networks


def _ip_is_trusted(
    ip: IpAddress,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(ip in network for network in networks)


def peer_host(request: RequestLike) -> str:
    """The direct peer host as seen by the server (never a forwarded value)."""
    if request.client is None:
        return ""
    return request.client.host or ""


def is_trusted_peer(request: RequestLike, trusted_proxies: list[str]) -> bool:
    """Whether the direct peer matches a configured proxy address or CIDR."""
    peer = _parse_ip(peer_host(request))
    if peer is None:
        return False
    return _ip_is_trusted(peer, _trusted_networks(trusted_proxies))


def client_ip(request: RequestLike, settings: Settings) -> str:
    """Source IP for throttling, with append-style proxies in mind.

    The peer is believed only when it is not a configured trusted proxy.
    Behind trusted proxies the chain (X-Forwarded-For entries plus the
    peer) is walked right-to-left skipping trusted hops; the first
    untrusted entry is the client. Entries left of it may be spoofed and
    are never reached. Every candidate must parse as an IP: any invalid
    entry poisons the header and the peer is used. If the whole chain is
    trusted, the left-most (original) entry is the client.
    """
    peer = _parse_ip(peer_host(request))
    if peer is None:
        return peer_host(request) or "unknown"
    peer_text = str(peer)
    networks = _trusted_networks(settings.trusted_proxies)
    if not _ip_is_trusted(peer, networks):
        return peer_text

    forwarded = request.headers.get("x-forwarded-for", "")
    entries = [part.strip() for part in forwarded.split(",")]
    parsed: list[IpAddress] = []
    for entry in entries:
        if not entry:
            continue
        address = _parse_ip(entry)
        if address is None:
            return peer_text
        parsed.append(address)
    if not parsed:
        return peer_text

    for candidate in reversed([*parsed, peer]):
        if not _ip_is_trusted(candidate, networks):
            return str(candidate)
    return str(parsed[0])


def cookie_secure_for(request: RequestLike, settings: Settings) -> bool:
    """Secure iff configured, the scheme is https, or a trusted proxy says so."""
    if settings.cookie_secure:
        return True
    if request.url.scheme == "https":
        return True
    if is_trusted_peer(request, settings.trusted_proxies):
        return request.headers.get("x-forwarded-proto", "").lower() == "https"
    return False
