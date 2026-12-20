"""Peer-IP and cookie-security decisions shared by throttling and cookies."""

from __future__ import annotations

from quoin_net import (
    HopFormat,
    InvalidEntryPolicy,
    InvalidHopPolicy,
    SchemePolicy,
    TrustedNetworks,
    resolve_client,
    resolve_scheme,
)
from quoin_net import is_trusted_peer as _shared_is_trusted_peer

from app.auth.protocols import RequestLike
from app.config import Settings


def _trusted_networks(trusted_proxies: list[str]) -> TrustedNetworks:
    """Compiled matcher for the configured proxy entries.

    Dispatch keeps its lenient configuration policy: an entry that is not an
    IP address or CIDR range is ignored rather than failing startup. The
    shared matcher canonicalizes and de-duplicates entries internally, which
    does not change which addresses are trusted.
    """
    return TrustedNetworks(trusted_proxies, policy=InvalidEntryPolicy.SKIP)


def peer_host(request: RequestLike) -> str:
    """The direct peer host as seen by the server (never a forwarded value)."""
    if request.client is None:
        return ""
    return request.client.host or ""


def is_trusted_peer(request: RequestLike, trusted_proxies: list[str]) -> bool:
    """Whether the direct peer matches a configured proxy address or CIDR."""
    return _shared_is_trusted_peer(peer_host(request), _trusted_networks(trusted_proxies))


def client_ip(request: RequestLike, settings: Settings) -> str:
    """Source IP for throttling, with append-style proxies in mind.

    The peer is believed only when it is not a configured trusted proxy.
    Behind trusted proxies the chain (X-Forwarded-For entries plus the
    peer) is walked right-to-left skipping trusted hops; the first
    untrusted entry is the client. Entries left of it may be spoofed and
    are never reached. Every candidate must parse as an IP: any invalid
    entry poisons the header and the peer is used. If the whole chain is
    trusted, the left-most (original) entry is the client.

    The walk is `quoin_net.resolve_client` with Dispatch's
    `InvalidHopPolicy.PEER` (poison-the-header) policy; Dispatch still owns
    the trust defaults and the `unknown` fallback for an absent peer.
    """
    resolved = resolve_client(
        peer_host(request),
        request.headers.get("x-forwarded-for", ""),
        _trusted_networks(settings.trusted_proxies),
        invalid_hop=InvalidHopPolicy.PEER,
        hop_format=HopFormat.IP,
    )
    return resolved or "unknown"


def cookie_secure_for(request: RequestLike, settings: Settings) -> bool:
    """Secure iff configured, the scheme is https, or a trusted proxy says so.

    The forwarded scheme follows `quoin_net.SchemePolicy.WHOLE`: exactly one
    scheme value is accepted and a comma-joined header is rejected as
    ambiguous. The shared core also normalizes `ws`/`wss` to
    `http`/`https` and strips surrounding whitespace.
    """
    if settings.cookie_secure:
        return True
    if request.url.scheme == "https":
        return True
    scheme = resolve_scheme(
        peer_host(request),
        request.headers.get("x-forwarded-proto", ""),
        _trusted_networks(settings.trusted_proxies),
        scheme_policy=SchemePolicy.WHOLE,
    )
    return scheme == "https"
