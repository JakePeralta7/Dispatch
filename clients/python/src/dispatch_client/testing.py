"""Test doubles for consumers of dispatch-client.

No network, no sleeps: fake transports record every prepared request and
return scripted raw responses, so tests can assert exactly what the client
would have sent. The generic fakes come from ``quoin-client``.
"""

from __future__ import annotations

from quoin_client.testing import (
    AsyncFakeSleeper,
    AsyncFakeTransport,
    AsyncRecordedTransport,
    FakeClock,
    FakeSleeper,
    FakeTransport,
    RecordedTransport,
    make_problem,
    make_response,
)

__all__ = [
    "AsyncFakeSleeper",
    "AsyncFakeTransport",
    "AsyncRecordedTransport",
    "FakeClock",
    "FakeSleeper",
    "FakeTransport",
    "RecordedTransport",
    "make_problem",
    "make_response",
]
