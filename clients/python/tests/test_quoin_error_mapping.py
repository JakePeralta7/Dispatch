"""Quoin ClientError mapping regressions (sync + async)."""

from __future__ import annotations

import pytest
from pydantic import SecretStr
from quoin_client.errors import ClientError as QuoinClientError

from dispatch_client import AsyncDispatchClient, DispatchClient
from dispatch_client.errors import ProtocolError
from dispatch_client.testing import AsyncFakeTransport, FakeTransport, make_response


class _UnmappedQuoinError(QuoinClientError):
    default_code = "unmapped_quoin_error"


class _BadChain:
    def before_request(self, ctx):
        raise _UnmappedQuoinError("boom")

    async def before_request_async(self, ctx):
        raise _UnmappedQuoinError("boom")

    def after_response(self, ctx):
        return None

    def after_success(self, ctx):
        return None

    def on_error(self, ctx):
        return None


def _sync_client(transport: FakeTransport):
    return DispatchClient(
        "https://dispatch.example.com",
        SecretStr("super-secret-token"),
        transport=transport,
    )


def _async_client(transport: AsyncFakeTransport):
    return AsyncDispatchClient(
        "https://dispatch.example.com",
        SecretStr("super-secret-token"),
        transport=transport,
    )


def test_unmapped_quoin_client_error_from_transport_is_non_retryable_sync() -> None:
    transport = FakeTransport([_UnmappedQuoinError("network-ish"), make_response(200, {})])
    client = _sync_client(transport)
    with pytest.raises(ProtocolError) as excinfo:
        client.execute("tasks.get", path_params={"task_id": 1})
    err = excinfo.value
    assert err.retryable is False
    assert "unmapped client error" in str(err).lower()
    assert len(transport.requests) == 1  # no retry


@pytest.mark.asyncio
async def test_unmapped_quoin_client_error_from_transport_is_non_retryable_async() -> None:
    transport = AsyncFakeTransport([_UnmappedQuoinError("network-ish"), make_response(200, {})])
    client = _async_client(transport)
    with pytest.raises(ProtocolError) as excinfo:
        await client.execute("tasks.get", path_params={"task_id": 1})
    err = excinfo.value
    assert err.retryable is False
    assert "unmapped client error" in str(err).lower()
    assert len(transport.requests) == 1


def test_unmapped_quoin_client_error_from_setup_is_non_retryable_sync() -> None:
    transport = FakeTransport([make_response(200, {})])
    client = _sync_client(transport)
    client._executor._chain = _BadChain()  # type: ignore[assignment]
    with pytest.raises(ProtocolError) as excinfo:
        client.execute("tasks.get", path_params={"task_id": 1})
    err = excinfo.value
    assert err.retryable is False
    assert "request setup failed" in str(err).lower()
    assert transport.requests == []


@pytest.mark.asyncio
async def test_unmapped_quoin_client_error_from_setup_is_non_retryable_async() -> None:
    transport = AsyncFakeTransport([make_response(200, {})])
    client = _async_client(transport)
    client._executor._chain = _BadChain()  # type: ignore[assignment]
    with pytest.raises(ProtocolError) as excinfo:
        await client.execute("tasks.get", path_params={"task_id": 1})
    err = excinfo.value
    assert err.retryable is False
    assert "request setup failed" in str(err).lower()
    assert transport.requests == []
