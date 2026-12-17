"""Shared helpers for the dispatch-client test suite."""

from __future__ import annotations

from collections.abc import Mapping

from dispatch_client.testing import FakeTransport, make_response
from dispatch_client.transport import PreparedRequest, RawResponse, Timeout

__all__ = [
    "FakeTransport",
    "PreparedRequest",
    "RawResponse",
    "Timeout",
    "make_request",
    "make_response",
]


def make_request(
    method: str = "GET",
    url: str = "https://dispatch.example.com/api/v1/healthz",
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    timeout: Timeout | None = None,
) -> PreparedRequest:
    """Build a prepared request with sensible defaults."""
    return PreparedRequest(
        method=method,
        url=url,
        headers=headers or {},
        content=content,
        timeout=timeout or Timeout(),
    )
