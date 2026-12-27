"""Account provisioning and shared user lookups.

This module owns the username/email uniqueness checks, the construction of a
new User row and the batched id lookups (users and display names) every
service uses. Callers keep their own transactional and error policy (setup's
advisory lock and session creation, OIDC's savepoint/race resolution, the
routers' HTTP mappings), so the same rules run on every surface without
duplicating the queries.

It sits in the service layer, below app.api and above app.auth, and imports
no HTTP framework types.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password, validate_password_policy
from app.models import User


class UserProvisioningError(Exception):
    """A new account could not be provisioned; the caller maps it to its surface."""


class UsernameTakenError(Exception):
    """The requested username is already in use."""


class EmailTakenError(Exception):
    """The requested email is already in use."""


def _claim_text(claims: Mapping[str, Any], key: str) -> str:
    value = claims.get(key)
    return value.strip() if isinstance(value, str) else ""


async def users_by_id(db: AsyncSession, user_ids: Iterable[int | None]) -> dict[int, User]:
    """Users keyed by id for one batch of ids (None and missing ids are skipped)."""
    wanted = {int(user_id) for user_id in user_ids if user_id is not None}
    if not wanted:
        return {}
    users = (await db.scalars(select(User).where(User.id.in_(wanted)))).all()
    return {user.id: user for user in users}


async def display_names_by_id(db: AsyncSession, user_ids: Iterable[int | None]) -> dict[int, str]:
    """Display names keyed by user id for one batch of ids (missing ids are skipped)."""
    wanted = {int(user_id) for user_id in user_ids if user_id is not None}
    if not wanted:
        return {}
    rows = await db.execute(select(User.id, User.display_name).where(User.id.in_(wanted)))
    return {int(user_id): str(display_name) for user_id, display_name in rows.all()}


async def username_taken(db: AsyncSession, username: str) -> bool:
    found = await db.scalar(select(User.id).where(User.username == username))
    return found is not None


async def email_taken(db: AsyncSession, email: str) -> bool:
    found = await db.scalar(select(User.id).where(User.email == email))
    return found is not None


async def create_user(
    db: AsyncSession,
    *,
    username: str,
    display_name: str,
    email: str | None = None,
    password: str | None = None,
    oidc_subject: str | None = None,
    is_instance_admin: bool = False,
    last_login_at: datetime | None = None,
) -> User:
    """The one new-account path: uniqueness checks, construction and add.

    The admin API, first-access setup and CLI all go through here, so the
    username/email rules -- including the email check the CLI used to miss
    -- cannot drift; OIDC's subject-keyed find-or-create shares the same
    build_user constructor below. The password policy runs before the
    uniqueness queries, matching the admin surface's historical order.
    The caller owns the transaction and maps UsernameTakenError /
    EmailTakenError / the password policy AppError to its own surface.
    """
    if password is not None:
        validate_password_policy(password, username=username, email=email)
    if await username_taken(db, username):
        raise UsernameTakenError
    if email is not None and await email_taken(db, email):
        raise EmailTakenError
    user = build_user(
        username=username,
        display_name=display_name,
        email=email,
        password=password,
        oidc_subject=oidc_subject,
        is_instance_admin=is_instance_admin,
    )
    if last_login_at is not None:
        user.last_login_at = last_login_at
    db.add(user)
    return user


async def _unique_username(db: AsyncSession, base: str, sub: str) -> str:
    """First free username for base, suffixed deterministically on clash."""
    if not await username_taken(db, base):
        return base
    suffix_chars = "".join(char for char in sub if char.isalnum())[:8] or "user"
    stem = base[: 150 - len(suffix_chars) - 1]
    candidate = f"{stem}-{suffix_chars}"
    counter = 2
    while await username_taken(db, candidate):
        extra = f"-{counter}"
        candidate = f"{stem[: 150 - len(suffix_chars) - len(extra) - 1]}-{suffix_chars}{extra}"
        counter += 1
    return candidate


def build_user(
    *,
    username: str,
    display_name: str,
    email: str | None = None,
    password: str | None = None,
    oidc_subject: str | None = None,
    is_instance_admin: bool = False,
) -> User:
    """Construct a new User row.

    password=None is the single-sign-on path (no hash). A password is
    checked against the policy for this identity and then hashed; new
    accounts are enabled, and callers decide any further grants.
    """
    password_hash: str | None = None
    if password is not None:
        validate_password_policy(password, username=username, email=email)
        password_hash = hash_password(password)
    return User(
        username=username,
        email=email,
        display_name=display_name,
        password_hash=password_hash,
        oidc_subject=oidc_subject,
        is_instance_admin=is_instance_admin,
        is_disabled=False,
    )


async def find_or_create_oidc_user(db: AsyncSession, claims: Mapping[str, Any]) -> User:
    """Resolve validated claims to a user by subject; provision if new.

    Phase-1 rules (DP5): identity is sub only; an unknown subject is
    always a new account, never linked to a password account by email.
    New users are plain accounts: no password, never instance admin, no
    memberships, and every role/group claim is ignored. Existing users
    are returned untouched (claims never mutate username/email/flags).
    The caller owns the outer transaction commit.
    """
    sub = _claim_text(claims, "sub")
    if not sub or len(sub) > 255:
        raise UserProvisioningError("id_token subject is missing or too long")
    existing = await db.scalar(select(User).where(User.oidc_subject == sub))
    if existing is not None:
        return existing

    base = _claim_text(claims, "preferred_username")
    email = _claim_text(claims, "email")
    if not base and email:
        base = email.split("@", 1)[0].strip()
    username = await _unique_username(db, (base or "user")[:150], sub)

    usable_email: str | None = None
    if email and len(email) <= 320 and "@" in email:
        if not await email_taken(db, email):
            usable_email = email

    display_name = _claim_text(claims, "name")[:150] or username
    user = build_user(
        username=username,
        display_name=display_name,
        email=usable_email,
        oidc_subject=sub,
    )
    try:
        async with db.begin_nested():
            db.add(user)
            await db.flush()
    except IntegrityError:
        winner = await db.scalar(select(User).where(User.oidc_subject == sub))
        if winner is None:
            raise UserProvisioningError(
                "provisioning subject collided with another account"
            ) from None
        return winner
    return user
