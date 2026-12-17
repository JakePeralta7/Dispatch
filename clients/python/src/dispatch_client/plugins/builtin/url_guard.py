"""Protected URL guard: origin pinning and private-network blocking.

Every request must stay on the origin of the configured base URL. Loopback,
link-local (including cloud metadata addresses), private, reserved and
unspecified addresses are rejected unless the caller explicitly allows a
private network. Hostnames are never resolved here: pinning to the validated
origin is the control, and DNS resolution would add network I/O and a
rebinding window.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import SplitResult, urlsplit

from ...errors import ConfigurationError
from ..base import Plugin, PluginSlot, RequestContext

__all__ = ["UrlGuardPlugin"]

#: Hostnames that always mean "this machine" or a metadata service.
_BLOCKED_HOSTNAMES = frozenset(
    {"localhost", "metadata", "metadata.google.internal", "metadata.goog"}
)

_DEFAULT_PORTS = {"http": 80, "https": 443}


class UrlGuardPlugin(Plugin):
    """Pin every request to the configured origin and refuse non-public hosts."""

    id = "url_guard"
    slot = PluginSlot.SECURITY
    protected = True

    def __init__(self, base_url: str, *, allow_private_network: bool = False) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
            raise ConfigurationError(
                f"URL guard needs an absolute http(s) base URL, got {base_url!r}"
            )
        if parts.username is not None or parts.password is not None:
            raise ConfigurationError("URL guard base URL must not contain userinfo")
        self._scheme = parts.scheme
        self._host = parts.hostname.lower()
        self._port = _port(parts)
        self._allow_private_network = allow_private_network
        self._check_network(self._host)
        self._origin = f"{self._scheme}://{self._host}:{self._port}"

    def before_request(self, ctx: RequestContext) -> None:
        self.validate_url(ctx.url)

    def validate_url(self, url: str) -> None:
        """Reject ``url`` unless it is on the configured origin and public enough."""
        parts = urlsplit(url)
        if parts.scheme not in _DEFAULT_PORTS:
            raise ConfigurationError(f"URL must be absolute http(s): {url!r}")
        if parts.username is not None or parts.password is not None:
            raise ConfigurationError("URL must not contain userinfo")
        if not parts.hostname:
            raise ConfigurationError(f"URL has no host: {url!r}")
        origin = (parts.scheme, parts.hostname.lower(), _port(parts))
        if origin != (self._scheme, self._host, self._port):
            raise ConfigurationError(f"URL {url!r} leaves the configured origin {self._origin}")
        self._check_network(parts.hostname)

    def _check_network(self, hostname: str) -> None:
        if self._allow_private_network:
            return
        name = hostname.lower().rstrip(".")
        if name in _BLOCKED_HOSTNAMES or name.endswith(".localhost"):
            raise ConfigurationError(f"URL guard blocks local hostname {hostname!r}")
        try:
            address = ipaddress.ip_address(name)
        except ValueError:
            return
        candidates = [address]
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            candidates.append(address.ipv4_mapped)
        for candidate in candidates:
            if not candidate.is_global:
                raise ConfigurationError(
                    f"URL guard blocks non-public address {candidate}"
                    " (set allow_private_network=True to opt in)"
                )

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(origin={self._origin!r},"
            f" allow_private_network={self._allow_private_network!r})"
        )


def _port(parts: SplitResult) -> int:
    try:
        port = parts.port
    except ValueError as exc:
        raise ConfigurationError(f"invalid port in URL: {parts.netloc!r}") from exc
    if port is not None:
        return port
    return _DEFAULT_PORTS[parts.scheme]
