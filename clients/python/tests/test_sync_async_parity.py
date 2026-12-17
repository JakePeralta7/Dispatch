"""The same scenarios over both facades produce identical requests and outcomes."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

import pytest
from fakes import items, task_detail_payload, task_read_payload
from pydantic import SecretStr

from dispatch_client.client import AsyncDispatchClient, DispatchClient
from dispatch_client.errors import DispatchClientError
from dispatch_client.models import TaskCreate, TaskPatch
from dispatch_client.testing import FakeTransport, make_response
from dispatch_client.transport import PreparedRequest, RawResponse

BASE = "https://dispatch.example.com"
TOKEN = SecretStr("super-secret-token")


class AsyncFakeTransport:
    """Async mirror of :class:`dispatch_client.testing.FakeTransport`."""

    def __init__(self, responses: Iterable[RawResponse | BaseException] = ()) -> None:
        self.requests: list[PreparedRequest] = []
        self.closed = False
        self._responses: deque[RawResponse | BaseException] = deque(responses)

    def queue(self, *responses: RawResponse | BaseException) -> None:
        self._responses.extend(responses)

    async def send(self, request: PreparedRequest) -> RawResponse:
        self.requests.append(request)
        if not self._responses:
            raise AssertionError("AsyncFakeTransport has no scripted response left")
        outcome = self._responses.popleft()
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    async def aclose(self) -> None:
        self.closed = True


def _limited() -> RawResponse:
    return make_response(
        429,
        {"code": "rate_limited", "message": "slow down"},
        headers={"Retry-After": "0"},
    )


SCENARIOS = [
    pytest.param(
        "tasks.create",
        {
            "path_params": {"project_id": 1},
            "body": TaskCreate(title="Parity"),
            "idempotency_key": "key-1",
            "request_id": "fixed-rid",
        },
        lambda: [make_response(201, task_read_payload())],
        id="create",
    ),
    pytest.param(
        "tasks.list",
        {"path_params": {"project_id": 1}, "query": {"status_id": 3}, "request_id": "fixed-rid"},
        lambda: [make_response(200, items(task_read_payload()))],
        id="list",
    ),
    pytest.param(
        "tasks.get",
        {"path_params": {"task_id": 1}, "request_id": "fixed-rid"},
        lambda: [_limited(), make_response(200, task_detail_payload())],
        id="get-retried",
    ),
    pytest.param(
        "tasks.update",
        {"path_params": {"task_id": 1}, "body": TaskPatch(title="x"), "request_id": "fixed-rid"},
        lambda: [make_response(409, {"code": "version_conflict", "message": "stale"})],
        id="update-conflict",
    ),
    pytest.param(
        "tasks.delete",
        {"path_params": {"task_id": 1}, "request_id": "fixed-rid"},
        lambda: [make_response(204)],
        id="delete",
    ),
    pytest.param(
        "tasks.create",
        {
            "path_params": {"project_id": 1},
            "body": TaskCreate(title="x"),
            "request_id": "fixed-rid",
        },
        lambda: [TimeoutError("read timed out")],
        id="create-timeout",
    ),
]


def _outcome_sync(callable_):
    try:
        return ("ok", callable_())
    except DispatchClientError as exc:
        return ("error", type(exc), exc.code, exc.status)


async def _outcome_async(awaitable):
    try:
        return ("ok", await awaitable)
    except DispatchClientError as exc:
        return ("error", type(exc), exc.code, exc.status)


@pytest.mark.parametrize(("operation_id", "kwargs", "responses"), SCENARIOS)
async def test_sync_async_parity(operation_id, kwargs, responses) -> None:
    sync_transport = FakeTransport(responses())
    sync_client = DispatchClient(BASE, TOKEN, transport=sync_transport)
    sync_outcome = _outcome_sync(lambda: sync_client.execute(operation_id, **kwargs))

    async_transport = AsyncFakeTransport(responses())
    async_client = AsyncDispatchClient(BASE, TOKEN, transport=async_transport)
    async_outcome = await _outcome_async(async_client.execute(operation_id, **kwargs))

    assert async_transport.requests == sync_transport.requests
    assert async_outcome == sync_outcome
    assert sync_transport.requests, "each scenario sends at least one request"

    sync_client.close()
    await async_client.aclose()
    assert sync_transport.closed is True
    assert async_transport.closed is True
