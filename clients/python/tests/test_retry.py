"""Retry classification, backoff, Retry-After and budget behaviour."""

from __future__ import annotations

import pytest

from dispatch_client.errors import ConfigurationError
from dispatch_client.retry import RetryDecision, RetryPolicy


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
