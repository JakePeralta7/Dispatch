"""DB-free conformance tests for the setup-token policy and its adapter.

The policy tests drive a plain dataclass, proving the state machine never
needs the ORM. The adapter tests pair it with a fake async session so the
database-facing half (lock, singleton creation, flush) is characterised
without Postgres. The ratchets pin the extraction: crypto leaves the
adapter, the policy stays stdlib-only, and the bootstrap log line stays in
exactly one place.
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.setup import (
    ensure_setup_token,
    mark_setup_complete,
    record_failed_setup_attempt,
)
from app.auth.setup_token import SetupTokenPolicy
from app.models import SetupState

ROOT = Path(__file__).resolve().parents[1]
POLICY = SetupTokenPolicy()


@dataclass
class FakeState:
    token_hash: str | None = None
    attempts: int = 0
    completed_at: datetime | None = None


class FakeSession:
    def __init__(self, state: FakeState | None = None, *, admin_exists: bool = False) -> None:
        self.state = state
        self.admin_exists = admin_exists
        self.added: list[Any] = []
        self.flushes = 0
        self.locks = 0

    async def execute(self, *args: Any, **kwargs: Any) -> None:
        self.locks += 1

    async def scalar(self, stmt: Any) -> int | None:
        return 1 if self.admin_exists else None

    async def get(self, model: Any, pk: Any) -> FakeState | None:
        return self.state

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushes += 1


def _session(
    state: FakeState | None = None, *, admin_exists: bool = False
) -> tuple[FakeSession, AsyncSession]:
    fake = FakeSession(state, admin_exists=admin_exists)
    return fake, cast(AsyncSession, fake)


def _setup_state(state: FakeState) -> SetupState:
    return cast(SetupState, state)


# --- policy ------------------------------------------------------------------


def test_mint_stores_only_the_digest_and_resets_attempts() -> None:
    state = FakeState(token_hash="old-hash", attempts=7)
    token = POLICY.mint(state)
    assert state.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert state.token_hash != token
    assert state.attempts == 0


def test_mint_returns_a_fresh_urlsafe_token() -> None:
    first = POLICY.mint(FakeState())
    second = POLICY.mint(FakeState())
    assert first != second
    assert re.fullmatch(r"[A-Za-z0-9_-]+", first)
    raw = base64.urlsafe_b64decode(first + "=" * (-len(first) % 4))
    assert len(raw) >= 32


def test_should_mint_matrix() -> None:
    existing = FakeState(token_hash="abc", attempts=0)
    exhausted = FakeState(token_hash=None, attempts=10)
    assert POLICY.should_mint(existing, rotate=True)
    assert POLICY.should_mint(exhausted, rotate=True)
    assert not POLICY.should_mint(existing, rotate=False)
    assert POLICY.should_mint(FakeState(attempts=0), rotate=False)
    assert POLICY.should_mint(FakeState(attempts=9), rotate=False)
    assert not POLICY.should_mint(FakeState(attempts=10), rotate=False)


def test_verify_accepts_only_the_matching_token() -> None:
    state = FakeState()
    token = POLICY.mint(state)
    assert POLICY.verify(state, token)
    assert not POLICY.verify(state, "wrong-token")
    assert not POLICY.verify(state, "")


def test_verify_rejects_missing_state_or_hash() -> None:
    assert not POLICY.verify(None, "anything")
    assert not POLICY.verify(FakeState(token_hash=None), "anything")


def test_record_failure_increments_below_the_budget() -> None:
    state = FakeState(token_hash="hash", attempts=0)
    POLICY.record_failure(state)
    assert (state.attempts, state.token_hash) == (1, "hash")
    state = FakeState(token_hash="hash", attempts=8)
    POLICY.record_failure(state)
    assert (state.attempts, state.token_hash) == (9, "hash")


def test_record_failure_at_the_last_attempt_clears_the_hash() -> None:
    state = FakeState(token_hash="hash", attempts=9)
    POLICY.record_failure(state)
    assert state.attempts == 10
    assert state.token_hash is None


def test_record_failure_at_or_above_the_budget_never_increments() -> None:
    at_budget = FakeState(token_hash="hash", attempts=10)
    POLICY.record_failure(at_budget)
    assert at_budget.attempts == 10
    assert at_budget.token_hash is None
    above = FakeState(token_hash="hash", attempts=11)
    POLICY.record_failure(above)
    assert above.attempts == 11
    assert above.token_hash is None


def test_complete_stamps_the_injected_time_and_clears_state() -> None:
    fixed = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    state = FakeState(token_hash="hash", attempts=4)
    POLICY.complete(state, now=fixed)
    assert state.completed_at == fixed
    assert state.token_hash is None
    assert state.attempts == 0


def test_policy_honours_an_injected_budget() -> None:
    policy = SetupTokenPolicy(max_attempts=3)
    state = FakeState(token_hash="hash", attempts=2)
    policy.record_failure(state)
    assert state.attempts == 3
    assert state.token_hash is None
    policy.record_failure(state)
    assert state.attempts == 3


# --- adapter -----------------------------------------------------------------


async def test_ensure_setup_token_creates_the_singleton_and_mints() -> None:
    fake, session = _session(None)
    token = await ensure_setup_token(session)
    assert token is not None
    assert len(fake.added) == 1
    created = fake.added[0]
    assert isinstance(created, SetupState)
    assert created.id == 1
    assert created.attempts == 0
    assert created.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert fake.flushes == 1
    assert fake.locks == 1


async def test_ensure_setup_token_rotates_even_an_exhausted_budget() -> None:
    fake, session = _session(FakeState(token_hash=None, attempts=10))
    token = await ensure_setup_token(session, rotate=True)
    assert token is not None
    assert fake.state is not None
    assert fake.state.attempts == 0
    assert fake.state.token_hash is not None
    assert fake.flushes == 1


async def test_ensure_setup_token_does_not_remint_an_exhausted_budget() -> None:
    fake, session = _session(FakeState(token_hash=None, attempts=10))
    assert await ensure_setup_token(session, rotate=False) is None
    assert fake.flushes == 0
    assert fake.state is not None
    assert fake.state.token_hash is None


async def test_ensure_setup_token_is_a_noop_when_completed() -> None:
    completed = FakeState(completed_at=datetime(2026, 1, 1, tzinfo=UTC))
    fake, session = _session(completed)
    assert await ensure_setup_token(session, rotate=True) is None
    assert fake.flushes == 0
    assert fake.added == []


async def test_record_failed_setup_attempt_flushes_once() -> None:
    state = FakeState(token_hash="hash", attempts=0)
    fake, session = _session(state)
    await record_failed_setup_attempt(session, _setup_state(state))
    assert state.attempts == 1
    assert fake.flushes == 1


def test_mark_setup_complete_uses_utcnow() -> None:
    state = FakeState(token_hash="hash", attempts=5)
    mark_setup_complete(_setup_state(state))
    assert state.completed_at is not None
    assert state.token_hash is None
    assert state.attempts == 0


# --- ratchets ----------------------------------------------------------------


def test_setup_adapter_delegates_token_crypto() -> None:
    text = (ROOT / "app" / "auth" / "setup.py").read_text(encoding="utf-8")
    for owner in ("hashlib", "hmac", "secrets"):
        assert owner not in text


def test_setup_token_module_is_pure() -> None:
    text = (ROOT / "app" / "auth" / "setup_token.py").read_text(encoding="utf-8")
    for forbidden in ("sqlalchemy", "fastapi", "starlette", "import app", "from app"):
        assert forbidden not in text


def test_setup_token_is_logged_from_one_place() -> None:
    text = (ROOT / "app" / "auth" / "setup.py").read_text(encoding="utf-8")
    assert text.count('logger.info("setup_token=%s", token)') == 1
