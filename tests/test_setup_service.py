"""Setup service: status read and the bootstrap claim transaction, DB-free.

A scripted fake session records the transaction event order, so every branch
of the moved router body (lock, completion, token budget, password policy,
uniqueness, race, commit, rollback, IntegrityError) is covered without a
database. Source ratchets pin the router as a thin adapter and keep the admin
error-code literals out of the service.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import cast

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError
from app.models import Session, SetupState, User, utcnow
from app.schemas.setup import BootstrapCreate, SetupStatusRead
from app.services import setup as setup_service
from app.services.setup import (
    BootstrapResult,
    EmailTakenError,
    InvalidSetupTokenError,
    SetupCompletedError,
    UsernameTakenError,
)

APP = Path(__file__).resolve().parents[1] / "app"

RIGHT_TOKEN = "the-right-setup-token"
WRONG_TOKEN = "the-wrong-setup-token"
STRONG_PASSWORD = "a-very-strong-password-42"


class _FakeSession:
    """Scripted AsyncSession double recording the transaction event order."""

    def __init__(
        self,
        *,
        state: SetupState | None = None,
        admin_results: Iterable[bool] | None = None,
        username_row: object | None = None,
        email_row: object | None = None,
        flush_error: Exception | None = None,
    ) -> None:
        self.state = state
        self._admin_results = None if admin_results is None else list(admin_results)
        self._username_row = username_row
        self._email_row = email_row
        self._flush_error = flush_error
        self.events: list[str] = []
        self.added: list[object] = []

    async def execute(self, statement: object, params: object | None = None) -> None:
        self.events.append("execute")

    async def get(self, model: type, ident: object) -> object | None:
        assert model is SetupState
        self.events.append("get")
        return self.state

    async def scalar(self, statement: object) -> object | None:
        sql = str(statement)
        if "is_instance_admin" in sql:
            self.events.append("scalar:admin")
            if self._admin_results is None:
                return None
            return object() if self._admin_results.pop(0) else None
        if "username" in sql:
            self.events.append("scalar:username")
            return self._username_row
        if "email" in sql:
            self.events.append("scalar:email")
            return self._email_row
        raise AssertionError(f"unexpected statement: {sql}")

    def add(self, instance: object) -> None:
        self.added.append(instance)
        self.events.append(f"add:{type(instance).__name__}")

    async def flush(self) -> None:
        self.events.append("flush")
        if self._flush_error is not None:
            error, self._flush_error = self._flush_error, None
            raise error

    async def commit(self) -> None:
        self.events.append("commit")

    async def rollback(self) -> None:
        self.events.append("rollback")


def _db(fake: _FakeSession) -> AsyncSession:
    return cast(AsyncSession, fake)


def _state(*, completed: bool = False, attempts: int = 0) -> SetupState:
    return SetupState(
        id=1,
        token_hash=hashlib.sha256(RIGHT_TOKEN.encode("utf-8")).hexdigest(),
        attempts=attempts,
        completed_at=utcnow() if completed else None,
    )


def _payload(
    *,
    token: str = RIGHT_TOKEN,
    username: str = "alice",
    password: str = STRONG_PASSWORD,
    email: str | None = None,
) -> BootstrapCreate:
    return BootstrapCreate(
        setup_token=token,
        username=username,
        display_name="Alice",
        password=password,
        email=email,
    )


def _users(fake: _FakeSession) -> list[User]:
    return [row for row in fake.added if isinstance(row, User)]


def _sessions(fake: _FakeSession) -> list[Session]:
    return [row for row in fake.added if isinstance(row, Session)]


@pytest.fixture(autouse=True)
def _fast_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    # The one account-provisioning path lives in app.services.users now.
    from app.services import users as users_service

    monkeypatch.setattr(users_service, "hash_password", lambda password: f"hashed:{password}")


# --- status read --------------------------------------------------------------


async def test_status_commits_and_returns_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeSession()
    rotates: list[bool] = []

    async def _ensure(db: AsyncSession, *, rotate: bool = False) -> None:
        rotates.append(rotate)

    async def _needs_admin(db: AsyncSession) -> bool:
        return True

    async def _completed(db: AsyncSession) -> bool:
        return False

    monkeypatch.setattr(setup_service, "ensure_setup_token", _ensure)
    monkeypatch.setattr(setup_service, "needs_admin_query", _needs_admin)
    monkeypatch.setattr(setup_service, "is_setup_completed", _completed)

    result = await setup_service.read_setup_status(_db(fake))

    assert rotates == [False]
    assert fake.events == ["commit"]
    assert result == SetupStatusRead(needs_admin=True, setup_completed=False)


# --- bootstrap branches -------------------------------------------------------


async def test_completed_marker_short_circuits() -> None:
    fake = _FakeSession(state=_state(completed=True))

    with pytest.raises(SetupCompletedError):
        await setup_service.claim_bootstrap(_db(fake), _payload())

    assert "rollback" in fake.events
    assert _users(fake) == []


async def test_invalid_token_records_budget_and_commits() -> None:
    state = _state(attempts=0)
    fake = _FakeSession(state=state)

    with pytest.raises(InvalidSetupTokenError):
        await setup_service.claim_bootstrap(_db(fake), _payload(token=WRONG_TOKEN))

    assert state.attempts == 1
    assert "commit" in fake.events
    assert "rollback" not in fake.events


async def test_weak_password_propagates_the_policy_error() -> None:
    fake = _FakeSession(state=_state())

    with pytest.raises(AppError) as caught:
        await setup_service.claim_bootstrap(_db(fake), _payload(password="short"))

    assert caught.value.code == "password_policy"
    assert "commit" not in fake.events
    assert "rollback" not in fake.events
    assert _users(fake) == []


async def test_username_taken_rolls_back() -> None:
    fake = _FakeSession(state=_state(), username_row=object())

    with pytest.raises(UsernameTakenError):
        await setup_service.claim_bootstrap(_db(fake), _payload())

    assert "rollback" in fake.events
    assert _users(fake) == []


async def test_email_taken_rolls_back() -> None:
    fake = _FakeSession(state=_state(), email_row=object())

    with pytest.raises(EmailTakenError):
        await setup_service.claim_bootstrap(_db(fake), _payload(email="taken@example.com"))

    assert "rollback" in fake.events
    assert _users(fake) == []


async def test_admin_created_after_token_check_rolls_back() -> None:
    fake = _FakeSession(state=_state(), admin_results=[False, True])

    with pytest.raises(SetupCompletedError):
        await setup_service.claim_bootstrap(_db(fake), _payload())

    assert fake.events[-1] == "rollback"
    assert _users(fake) == []


async def test_success_creates_admin_session_and_completes() -> None:
    state = _state()
    fake = _FakeSession(state=state)

    result = await setup_service.claim_bootstrap(_db(fake), _payload())

    assert isinstance(result, BootstrapResult)
    users = _users(fake)
    sessions = _sessions(fake)
    assert len(users) == 1 and len(sessions) == 1
    assert users[0].is_instance_admin is True
    assert users[0].is_disabled is False
    assert users[0].password_hash == f"hashed:{STRONG_PASSWORD}"
    assert state.completed_at is not None
    assert state.token_hash is None
    assert "commit" in fake.events
    assert result.raw_session_token


async def test_integrity_error_rolls_back_as_username_taken() -> None:
    fake = _FakeSession(
        state=_state(),
        flush_error=IntegrityError("INSERT INTO user", {}, Exception("duplicate key")),
    )

    with pytest.raises(UsernameTakenError):
        await setup_service.claim_bootstrap(_db(fake), _payload())

    assert "rollback" in fake.events


# --- source ratchets ----------------------------------------------------------


def test_router_is_a_thin_adapter() -> None:
    source = (APP / "api" / "setup.py").read_text(encoding="utf-8")
    for token in [
        "db.add",
        "db.commit",
        "db.rollback",
        "db.flush",
        "select(",
        "hash_password",
        "create_session(",
        "User(",
        "IntegrityError",
        "acquire_setup_lock",
    ]:
        assert token not in source, token


def test_service_owns_no_admin_error_codes() -> None:
    source = (APP / "services" / "setup.py").read_text(encoding="utf-8")
    for token in ['"username_taken"', '"email_taken"', '"last_admin"']:
        assert token not in source, token


def test_service_imports_no_http_types() -> None:
    source = (APP / "services" / "setup.py").read_text(encoding="utf-8")
    for token in ["fastapi", "Request", "Response", "set_cookie"]:
        assert token not in source, token
