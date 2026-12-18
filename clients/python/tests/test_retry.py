"""Retry classification, backoff, Retry-After and budget behaviour."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Iterable

import pytest
from fakes import task_detail_payload
from pydantic import SecretStr

from dispatch_client.client import DispatchClient
from dispatch_client.errors import (
    ConfigurationError,
    DispatchClientError,
    RateLimitedError,
    ServerError,
    TransportError,
)
from dispatch_client.executor import AsyncExecutor, CircuitBreaker, CircuitState, SyncExecutor
from dispatch_client.models import TaskCreate
from dispatch_client.operations import default_registry
from dispatch_client.plugins.base import ErrorContext, Plugin, PluginChain
from dispatch_client.plugins.builtin import (
    CorrelationPlugin,
    RequestMetric,
    TelemetryPlugin,
)
from dispatch_client.retry import RetryDecision, RetryPolicy
from dispatch_client.testing import FakeTransport, make_response
from dispatch_client.transport import PreparedRequest, RawResponse


class FakeClock:
    """A monotonic clock advanced only by the fake sleep."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay


def make_executor(
    transport: FakeTransport,
    *,
    retry: RetryPolicy | None = None,
    clock: FakeClock | None = None,
    breaker: CircuitBreaker | None = None,
    correlate: bool = False,
) -> SyncExecutor:
    ticking = clock if clock is not None else FakeClock()
    return SyncExecutor(
        transport,
        registry=default_registry(),
        base_url="https://dispatch.example.com/api/v1",
        chain=PluginChain.build([CorrelationPlugin()] if correlate else []),
        retry=retry,
        breaker=breaker,
        clock=ticking,
        sleep=ticking.sleep,
    )


def make_client(transport: FakeTransport, **kwargs: object) -> DispatchClient:
    return DispatchClient(
        "https://dispatch.example.com",
        SecretStr("super-secret-token"),
        transport=transport,
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("method", "retry_safe", "expected"),
    [
        ("GET", False, True),
        ("get", False, True),
        ("HEAD", False, True),
        ("OPTIONS", False, True),
        ("TRACE", False, True),
        ("PUT", False, False),
        ("PUT", True, True),
        ("DELETE", False, False),
        ("DELETE", True, True),
        ("POST", False, False),
        ("POST", True, False),
        ("PATCH", False, False),
        ("PATCH", True, False),
    ],
)
def test_method_classification(method: str, retry_safe: bool, expected: bool) -> None:
    assert RetryPolicy().method_retryable(method, retry_safe=retry_safe) is expected


@pytest.mark.parametrize(
    ("status", "transport_error", "expected"),
    [
        (None, True, True),
        (None, False, False),
        (200, False, False),
        (400, False, False),
        (401, False, False),
        (403, False, False),
        (404, False, False),
        (409, False, False),
        (422, False, False),
        (429, False, True),
        (500, False, False),
        (501, False, False),
        (502, False, True),
        (503, False, True),
        (504, False, True),
        (505, False, False),
    ],
)
def test_condition_classification(
    status: int | None, transport_error: bool, expected: bool
) -> None:
    assert (
        RetryPolicy().condition_retryable(status=status, transport_error=transport_error)
        is expected
    )


def test_get_503_is_retried_with_jittered_backoff() -> None:
    decision = RetryPolicy().decide(
        method="GET", attempts=1, elapsed=0.0, status=503, rand=lambda: 1.0
    )
    assert decision == RetryDecision(True, delay=0.5, reason="HTTP 503")

    jittered = RetryPolicy().decide(
        method="GET", attempts=1, elapsed=0.0, status=503, rand=lambda: 0.5
    )
    assert jittered.retry is True
    assert jittered.delay == pytest.approx(0.25)


def test_post_create_timeout_is_not_retried() -> None:
    decision = RetryPolicy().decide(
        method="POST", attempts=1, elapsed=0.0, transport_error=True, rand=lambda: 1.0
    )
    assert decision.retry is False


def test_patch_conflict_is_not_retried() -> None:
    decision = RetryPolicy().decide(method="PATCH", attempts=1, elapsed=0.0, status=409)
    assert decision.retry is False


@pytest.mark.parametrize("status", [401, 403, 404, 409, 422])
def test_deterministic_statuses_are_never_retried(status: int) -> None:
    decision = RetryPolicy().decide(method="GET", attempts=1, elapsed=0.0, status=status)
    assert decision.retry is False


def test_rate_limit_honours_retry_after() -> None:
    decision = RetryPolicy().decide(
        method="GET", attempts=1, elapsed=0.0, status=429, retry_after=3.0
    )
    assert decision.retry is True
    assert decision.delay == 3.0


def test_rate_limit_retry_after_is_capped() -> None:
    decision = RetryPolicy(max_elapsed=120.0).decide(
        method="GET", attempts=1, elapsed=0.0, status=429, retry_after=90.0
    )
    assert decision.retry is True
    assert decision.delay == 60.0


def test_rate_limit_retry_after_over_budget_is_not_retried() -> None:
    decision = RetryPolicy().decide(
        method="GET", attempts=1, elapsed=0.0, status=429, retry_after=90.0
    )
    assert decision.retry is False
    assert decision.reason == "retry would exceed the total budget"


def test_put_and_delete_need_retry_safe() -> None:
    policy = RetryPolicy()
    assert policy.decide(method="PUT", attempts=1, elapsed=0.0, status=503).retry is False
    assert (
        policy.decide(method="PUT", retry_safe=True, attempts=1, elapsed=0.0, status=503).retry
        is True
    )
    assert (
        policy.decide(method="DELETE", retry_safe=True, attempts=1, elapsed=0.0, status=503).retry
        is True
    )


def test_attempt_and_elapsed_budgets() -> None:
    policy = RetryPolicy()
    assert policy.decide(method="GET", attempts=3, elapsed=0.0, status=503).retry is False
    assert policy.decide(method="GET", attempts=1, elapsed=30.0, status=503).retry is False
    assert (
        policy.decide(method="GET", attempts=1, elapsed=29.8, status=503, rand=lambda: 1.0).retry
        is False
    )


def test_invalid_attempt_and_elapsed_values() -> None:
    policy = RetryPolicy()
    with pytest.raises(ValueError):
        policy.decide(method="GET", attempts=0, elapsed=0.0, status=503)
    with pytest.raises(ValueError):
        policy.decide(method="GET", attempts=1, elapsed=-1.0, status=503)
    with pytest.raises(ValueError):
        policy.backoff(0)


def test_backoff_is_exponential_full_jitter_capped_at_eight_seconds() -> None:
    policy = RetryPolicy()
    ceilings = [policy.backoff(attempt, rand=lambda: 1.0) for attempt in range(1, 9)]
    assert ceilings == [0.5, 1.0, 2.0, 4.0, 8.0, 8.0, 8.0, 8.0]
    assert [policy.backoff(attempt, rand=lambda: 0.0) for attempt in range(1, 4)] == [0.0] * 3


@pytest.mark.parametrize(
    ("hint", "expected"),
    [(None, None), (0.0, 0.0), (-1.0, 0.0), (5.0, 5.0), (60.0, 60.0), (61.0, 60.0)],
)
def test_retry_after_delay(hint: float | None, expected: float | None) -> None:
    assert RetryPolicy().retry_after_delay(hint) == expected


@pytest.mark.parametrize(
    "options",
    [
        {"max_attempts": 0},
        {"max_attempts": True},
        {"max_elapsed": 0},
        {"base": 0},
        {"cap": -1},
        {"retry_after_cap": -0.1},
    ],
)
def test_policy_validation(options: dict[str, object]) -> None:
    with pytest.raises(ConfigurationError):
        RetryPolicy(**options)  # type: ignore[arg-type]


def test_defaults() -> None:
    policy = RetryPolicy()
    assert (
        policy.max_attempts,
        policy.max_elapsed,
        policy.base,
        policy.cap,
        policy.retry_after_cap,
    ) == (3, 30.0, 0.5, 8.0, 60.0)


# -- the executor retry matrix (v4 §9.5) ---------------------------------------


def test_executor_retries_get_503_then_200() -> None:
    transport = FakeTransport(
        [
            make_response(503, {"code": "server_error", "message": "down"}),
            make_response(200, task_detail_payload()),
        ]
    )
    result = make_executor(transport, correlate=True).execute(
        "tasks.get", path_params={"task_id": 1}
    )
    assert result.attempts == 2
    assert len(transport.requests) == 2
    # the retry reuses the same prepared request, including X-Request-ID
    assert transport.requests[0] == transport.requests[1]
    assert (
        transport.requests[0].headers["X-Request-ID"]
        == transport.requests[1].headers["X-Request-ID"]
    )


def test_executor_does_not_retry_post_create_timeout() -> None:
    transport = FakeTransport([TimeoutError("read timed out")])
    with pytest.raises(TransportError):
        make_executor(transport).execute(
            "tasks.create", path_params={"project_id": 1}, body=TaskCreate(title="x")
        )
    assert len(transport.requests) == 1


def test_executor_does_not_retry_patch_conflict() -> None:
    transport = FakeTransport(
        [make_response(409, {"code": "version_conflict", "message": "stale version"})]
    )
    with pytest.raises(DispatchClientError):
        make_executor(transport).execute(
            "tasks.update", path_params={"task_id": 1}, body={"title": "x"}
        )
    assert len(transport.requests) == 1


@pytest.mark.parametrize("status", [401, 403, 404, 422])
def test_executor_does_not_retry_deterministic_statuses(status: int) -> None:
    transport = FakeTransport([make_response(status, {"code": "nope", "message": "no"})])
    with pytest.raises(DispatchClientError):
        make_executor(transport).execute("tasks.get", path_params={"task_id": 1})
    assert len(transport.requests) == 1


def test_executor_429_honours_retry_after() -> None:
    clock = FakeClock()
    transport = FakeTransport(
        [
            make_response(
                429,
                {"code": "rate_limited", "message": "slow down"},
                headers={"Retry-After": "3"},
            ),
            make_response(200, {"items": []}),
        ]
    )
    result = make_executor(transport, clock=clock).execute(
        "tasks.list", path_params={"project_id": 1}
    )
    assert clock.sleeps == [3.0]
    assert result.attempts == 2


def test_executor_respects_the_total_budget() -> None:
    clock = FakeClock()
    limited = make_response(
        429, {"code": "rate_limited", "message": "slow"}, headers={"Retry-After": "0.4"}
    )
    transport = FakeTransport([limited, limited, limited])
    policy = RetryPolicy(max_attempts=5, max_elapsed=1.0)
    with pytest.raises(RateLimitedError):
        make_executor(transport, retry=policy, clock=clock).execute(
            "tasks.list", path_params={"project_id": 1}
        )
    assert len(transport.requests) == 3
    assert clock.sleeps == [0.4, 0.4]


# -- circuit breaker -------------------------------------------------------------


def _open_breaker(executor: SyncExecutor, breaker: CircuitBreaker) -> None:
    for _ in range(5):
        with pytest.raises(ServerError):
            executor.execute("tasks.get", path_params={"task_id": 1})
    assert breaker.state is CircuitState.OPEN


def test_circuit_opens_after_five_5xx_failures_and_short_circuits() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    transport = FakeTransport([make_response(503, {"code": "server_error", "message": "down"})] * 5)
    executor = make_executor(
        transport, retry=RetryPolicy(max_attempts=1), clock=clock, breaker=breaker
    )
    _open_breaker(executor, breaker)
    with pytest.raises(TransportError, match="circuit breaker is open"):
        executor.execute("tasks.get", path_params={"task_id": 1})
    assert len(transport.requests) == 5


def test_circuit_opens_after_five_transport_failures() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    transport = FakeTransport([TimeoutError("down")] * 5)
    executor = make_executor(
        transport, retry=RetryPolicy(max_attempts=1), clock=clock, breaker=breaker
    )
    for _ in range(5):
        with pytest.raises(TransportError):
            executor.execute("tasks.get", path_params={"task_id": 1})
    assert breaker.state is CircuitState.OPEN


def test_circuit_half_opens_after_cooldown_and_closes_on_success() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    transport = FakeTransport([make_response(503, {"code": "server_error", "message": "down"})] * 5)
    executor = make_executor(
        transport, retry=RetryPolicy(max_attempts=1), clock=clock, breaker=breaker
    )
    _open_breaker(executor, breaker)

    clock.now += 900.0
    assert breaker.state is CircuitState.HALF_OPEN
    transport.queue(make_response(200, task_detail_payload()))
    result = executor.execute("tasks.get", path_params={"task_id": 1})
    assert result.status == 200
    assert breaker.state is CircuitState.CLOSED


def test_circuit_reopens_when_the_half_open_probe_fails() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    transport = FakeTransport([make_response(503, {"code": "server_error", "message": "down"})] * 6)
    executor = make_executor(
        transport, retry=RetryPolicy(max_attempts=1), clock=clock, breaker=breaker
    )
    _open_breaker(executor, breaker)
    clock.now += 900.0
    with pytest.raises(ServerError):
        executor.execute("tasks.get", path_params={"task_id": 1})
    assert breaker.state is CircuitState.OPEN


def test_circuit_ignores_4xx_and_resets_on_one() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    transport = FakeTransport(
        [make_response(503, {"code": "server_error", "message": "down"})] * 4
        + [make_response(404, {"code": "not_found", "message": "gone"})]
        + [make_response(503, {"code": "server_error", "message": "down"})]
    )
    executor = make_executor(
        transport, retry=RetryPolicy(max_attempts=1), clock=clock, breaker=breaker
    )
    for _ in range(4):
        with pytest.raises(ServerError):
            executor.execute("tasks.get", path_params={"task_id": 1})
    with pytest.raises(DispatchClientError):
        executor.execute("tasks.get", path_params={"task_id": 1})
    with pytest.raises(ServerError):
        executor.execute("tasks.get", path_params={"task_id": 1})
    assert breaker.state is CircuitState.CLOSED


def test_circuit_is_per_client_instance() -> None:
    first_transport = FakeTransport(
        [make_response(503, {"code": "server_error", "message": "down"})] * 5
    )
    first = make_client(first_transport, retry=RetryPolicy(max_attempts=1))
    for _ in range(5):
        with pytest.raises(ServerError):
            first.execute("tasks.get", path_params={"task_id": 1})
    with pytest.raises(TransportError, match="circuit breaker is open"):
        first.execute("tasks.get", path_params={"task_id": 1})

    second_transport = FakeTransport([make_response(200, task_detail_payload())])
    second = make_client(second_transport)
    assert second.execute("tasks.get", path_params={"task_id": 1}).status == 200


class _BlockingAsyncTransport:
    def __init__(self, responses: Iterable[RawResponse]) -> None:
        self.requests: list[PreparedRequest] = []
        self.responses = deque(responses)
        self.block_next = False
        self.started = asyncio.Event()

    async def send(self, request: PreparedRequest) -> RawResponse:
        self.requests.append(request)
        if self.block_next:
            self.started.set()
            await asyncio.Event().wait()
        return self.responses.popleft()

    async def aclose(self) -> None:
        return None


async def test_async_half_open_probe_cancellation_releases_breaker() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    transport = _BlockingAsyncTransport(
        [make_response(503, {"code": "server_error", "message": "down"})] * 5
        + [make_response(200, task_detail_payload())]
    )
    executor = AsyncExecutor(
        transport,
        registry=default_registry(),
        base_url="https://dispatch.example.com/api/v1",
        chain=PluginChain.build([]),
        retry=RetryPolicy(max_attempts=1),
        breaker=breaker,
        clock=clock,
    )
    for _ in range(5):
        with pytest.raises(ServerError):
            await executor.execute("tasks.get", path_params={"task_id": 1})
    assert breaker.state is CircuitState.OPEN

    clock.now += 900.0
    assert breaker.state is CircuitState.HALF_OPEN
    transport.block_next = True
    probe = asyncio.create_task(executor.execute("tasks.get", path_params={"task_id": 1}))
    await asyncio.wait_for(transport.started.wait(), timeout=1)
    probe.cancel()
    with pytest.raises(asyncio.CancelledError):
        await probe
    assert breaker.state is CircuitState.HALF_OPEN

    transport.block_next = False
    result = await executor.execute("tasks.get", path_params={"task_id": 1})
    assert result.status == 200
    assert breaker.state is CircuitState.CLOSED


def test_circuit_breaker_configuration_is_validated() -> None:
    with pytest.raises(ConfigurationError):
        CircuitBreaker(failure_threshold=0)
    with pytest.raises(ConfigurationError):
        CircuitBreaker(failure_threshold=True)  # type: ignore[arg-type]
    with pytest.raises(ConfigurationError):
        CircuitBreaker(recovery_timeout=-1)


def test_circuit_open_short_circuit_runs_error_hooks_and_telemetry() -> None:
    class ErrorRecorder(Plugin):
        id = "error-recorder"

        def __init__(self) -> None:
            self.errors: list[Exception] = []

        def on_error(self, ctx: ErrorContext) -> None:
            self.errors.append(ctx.error)

    recorder = ErrorRecorder()
    metrics: list[RequestMetric] = []
    transport = FakeTransport([make_response(503, {"code": "server_error", "message": "down"})] * 5)
    client = make_client(
        transport,
        retry=RetryPolicy(max_attempts=1),
        plugins=[recorder, TelemetryPlugin(metrics.append)],
    )
    for _ in range(5):
        with pytest.raises(ServerError):
            client.execute("tasks.get", path_params={"task_id": 1})
    with pytest.raises(TransportError, match="circuit breaker is open"):
        client.execute("tasks.get", path_params={"task_id": 1})
    assert len(transport.requests) == 5
    assert len(recorder.errors) == 6
    assert isinstance(recorder.errors[-1], TransportError)
    assert metrics[-1].error_code == "transport_error"
    assert metrics[-1].status is None
    assert metrics[-1].attempts == 0
