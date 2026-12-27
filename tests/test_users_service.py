"""Unit tests for the shared user provisioning and lookup service (BE-05 slice 18).

Provisioning is DB-free: an async fake session stands in for AsyncSession so
the OIDC provisioning rules (subject identity, username suffixing, email
rules, flags, savepoint/race resolution) and the generic build_user policy
path are pinned without Postgres or HTTP fixtures. The shared id lookups
(`users_by_id`, `display_names_by_id`) are pinned against the real test DB.

The ratchet tests pin the layer boundary: app/auth/oidc.py no longer
constructs users or runs uniqueness queries, and app/services/users.py
imports no HTTP framework.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import verify_password
from app.errors import AppError
from app.models import User
from app.services import users as users_service
from tests.api_helpers import create_user as seed_user

ROOT = Path(__file__).resolve().parents[1]
VALID_PASSWORD = "Correct-Horse-Battery-99!"


class _Nested:
    def __init__(self, session: FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> None:
        self._session.savepoints += 1
        return None

    async def __aexit__(self, *exc: object) -> bool:
        return False


class FakeSession:
    def __init__(self, scalars: list[object], *, flush_error: Exception | None = None) -> None:
        self.scalars = list(scalars)
        self.added: list[object] = []
        self.flushes = 0
        self.savepoints = 0
        self._flush_error = flush_error

    async def scalar(self, stmt: object) -> object:
        assert self.scalars, "unexpected query"
        return self.scalars.pop(0)

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushes += 1
        if self._flush_error is not None:
            raise self._flush_error

    def begin_nested(self) -> _Nested:
        return _Nested(self)


def _as_session(fake: FakeSession) -> AsyncSession:
    return cast(AsyncSession, fake)


async def test_existing_subject_returns_user_without_creating() -> None:
    existing = User(username="ada", display_name="Ada")
    fake = FakeSession([existing])
    result = await users_service.find_or_create_oidc_user(
        _as_session(fake), {"sub": "sub-ada-0001"}
    )
    assert result is existing
    assert fake.added == []
    assert fake.flushes == 0
    assert fake.savepoints == 0


async def test_new_subject_creates_plain_user() -> None:
    fake = FakeSession([None, None, None])
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake),
        {
            "sub": "sub-ada-0001",
            "preferred_username": "ada",
            "email": "ada@example.com",
            "name": "Ada Example",
        },
    )
    assert user.username == "ada"
    assert user.email == "ada@example.com"
    assert user.display_name == "Ada Example"
    assert user.password_hash is None
    assert user.oidc_subject == "sub-ada-0001"
    assert user.is_instance_admin is False
    assert user.is_disabled is False
    assert len(fake.added) == 1
    assert fake.flushes == 1


async def test_username_collision_suffixes_from_subject() -> None:
    fake = FakeSession([None, 1, None])
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake), {"sub": "sub-ada-0001", "preferred_username": "ada"}
    )
    assert user.username == "ada-subada00"


async def test_username_counter_increments_until_free() -> None:
    fake = FakeSession([None, 1, 1, None])
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake), {"sub": "sub-ada-0001", "preferred_username": "ada"}
    )
    assert user.username == "ada-subada00-2"


async def test_username_is_capped_at_150() -> None:
    fake = FakeSession([None, 1, None])
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake), {"sub": "sub-ada-0001", "preferred_username": "a" * 200}
    )
    assert len(user.username) <= 150
    assert user.username.endswith("-subada00")


async def test_email_clash_is_dropped() -> None:
    fake = FakeSession([None, None, 42])
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake),
        {"sub": "sub-ada-0001", "preferred_username": "ada", "email": "ada@example.com"},
    )
    assert user.email is None


@pytest.mark.parametrize("email", ["not-an-email", "a" * 309 + "@example.com"])
async def test_invalid_email_is_dropped_without_a_query(email: str) -> None:
    fake = FakeSession([None, None])
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake),
        {"sub": "sub-ada-0001", "preferred_username": "ada", "email": email},
    )
    assert user.email is None
    assert fake.scalars == []


async def test_username_falls_back_to_email_local_part() -> None:
    fake = FakeSession([None, None, None])
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake), {"sub": "sub-ada-0001", "email": "ada@example.com"}
    )
    assert user.username == "ada"


async def test_username_falls_back_to_user() -> None:
    fake = FakeSession([None, None])
    user = await users_service.find_or_create_oidc_user(_as_session(fake), {"sub": "sub-ada-0001"})
    assert user.username == "user"


@pytest.mark.parametrize("sub", ["", "x" * 256])
async def test_missing_or_oversized_subject_raises(sub: str) -> None:
    fake = FakeSession([])
    with pytest.raises(users_service.UserProvisioningError):
        await users_service.find_or_create_oidc_user(_as_session(fake), {"sub": sub})


async def test_integrity_error_returns_subject_winner() -> None:
    winner = User(username="winner", display_name="Winner")
    fake = FakeSession(
        [None, None, None, winner],
        flush_error=IntegrityError("INSERT INTO user", {}, Exception("duplicate key")),
    )
    user = await users_service.find_or_create_oidc_user(
        _as_session(fake),
        {"sub": "sub-ada-0001", "preferred_username": "ada", "email": "ada@example.com"},
    )
    assert user is winner


async def test_integrity_error_without_winner_raises() -> None:
    fake = FakeSession(
        [None, None, None, None],
        flush_error=IntegrityError("INSERT INTO user", {}, Exception("duplicate key")),
    )
    with pytest.raises(users_service.UserProvisioningError):
        await users_service.find_or_create_oidc_user(
            _as_session(fake),
            {"sub": "sub-ada-0001", "preferred_username": "ada", "email": "ada@example.com"},
        )


def test_build_user_without_password_has_no_hash() -> None:
    user = users_service.build_user(username="ada", display_name="Ada")
    assert user.password_hash is None
    assert user.email is None
    assert user.oidc_subject is None
    assert user.is_instance_admin is False
    assert user.is_disabled is False


def test_build_user_rejects_weak_password() -> None:
    with pytest.raises(AppError) as caught:
        users_service.build_user(username="ada", display_name="Ada", password="short")
    assert caught.value.code == "password_policy"
    assert caught.value.status == 422
    assert caught.value.fields is not None
    assert "password" in caught.value.fields


def test_build_user_hashes_valid_password() -> None:
    user = users_service.build_user(username="ada", display_name="Ada", password=VALID_PASSWORD)
    assert verify_password(user.password_hash, VALID_PASSWORD) is True


def test_oidc_module_no_longer_provisions_users() -> None:
    text = (ROOT / "app" / "auth" / "oidc.py").read_text(encoding="utf-8")
    assert "User(" not in text
    assert "User.username ==" not in text
    assert "User.email ==" not in text
    assert "_unique_username" not in text


def test_user_service_stays_below_http() -> None:
    text = (ROOT / "app" / "services" / "users.py").read_text(encoding="utf-8")
    assert "fastapi" not in text
    assert "starlette" not in text


# --- the one account-provisioning path ---------------------------------------


async def test_create_user_checks_identity_and_adds_the_built_row() -> None:
    fake = FakeSession([None, None])
    user = await users_service.create_user(
        _as_session(fake),
        username="ada",
        display_name="Ada",
        email="ada@example.com",
        password=VALID_PASSWORD,
    )
    assert fake.added == [user]
    assert user.username == "ada"
    assert user.email == "ada@example.com"
    assert verify_password(user.password_hash, VALID_PASSWORD) is True


async def test_create_user_rejects_a_taken_username() -> None:
    fake = FakeSession([1])
    with pytest.raises(users_service.UsernameTakenError):
        await users_service.create_user(_as_session(fake), username="ada", display_name="Ada")
    assert fake.added == []


async def test_create_user_rejects_a_taken_email() -> None:
    fake = FakeSession([None, 1])
    with pytest.raises(users_service.EmailTakenError):
        await users_service.create_user(
            _as_session(fake),
            username="ada",
            display_name="Ada",
            email="ada@example.com",
        )
    assert fake.added == []


def test_only_the_user_service_constructs_user_rows() -> None:
    import ast

    offenders: list[str] = []
    for path in (ROOT / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "User"
                and path != ROOT / "app" / "services" / "users.py"
            ):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_account_surfaces_share_the_one_creation_path() -> None:
    for relative in (
        "app/services/admin_users.py",
        "app/services/setup.py",
        "app/cli.py",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "user_service.create_user(" in text, relative


# --- shared user lookups ------------------------------------------------------


async def test_users_by_id_returns_requested_users_and_skips_missing(db_session) -> None:
    ada = await seed_user(db_session, "lookup-users-ada", display_name="Ada")
    grace = await seed_user(db_session, "lookup-users-grace", display_name="Grace")
    found = await users_service.users_by_id(db_session, [ada.id, grace.id, 999_999_999, None])
    assert set(found) == {ada.id, grace.id}
    assert found[ada.id].username == "lookup-users-ada"
    assert found[grace.id].username == "lookup-users-grace"
    assert await users_service.users_by_id(db_session, [None]) == {}


async def test_display_names_by_id_maps_names_and_skips_missing(db_session) -> None:
    ada = await seed_user(db_session, "lookup-names-ada", display_name="Ada Names")
    names = await users_service.display_names_by_id(db_session, [ada.id, 999_999_999, None])
    assert names == {ada.id: "Ada Names"}
    assert await users_service.display_names_by_id(db_session, []) == {}
