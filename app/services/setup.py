"""First-access setup workflows: status read and the atomic bootstrap claim.

The HTTP router keeps parsing, error-code mapping and cookie writes; this
module owns the transaction and returns domain results.

Domain errors are deliberately HTTP-free: the router owns the
setup_completed, invalid_setup_token, username_taken and email_taken error
codes and their statuses, so the admin error-code literals never appear below
the API layer. A password-policy violation is not wrapped here:
validate_password_policy raises its own password_policy AppError, which
reaches the router unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password, validate_password_policy
from app.auth.sessions import create_session
from app.auth.setup import (
    SETUP_STATE_ID,
    acquire_setup_lock,
    ensure_setup_token,
    get_setup_state,
    instance_admin_exists,
    is_setup_completed,
    mark_setup_complete,
    record_failed_setup_attempt,
    verify_setup_token_value,
)
from app.auth.setup import needs_admin as needs_admin_query
from app.models import SetupState, User, utcnow
from app.schemas.setup import BootstrapCreate, SetupStatusRead


class SetupCompletedError(Exception):
    """Setup is already complete (marker stamped or an instance admin exists)."""


class InvalidSetupTokenError(Exception):
    """The presented setup token does not match the current per-boot token."""


class UsernameTakenError(Exception):
    """The requested username is already in use."""


class EmailTakenError(Exception):
    """The requested email is already in use."""


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    """The created first admin and the raw session token for its cookie."""

    user: User
    raw_session_token: str


async def read_setup_status(db: AsyncSession) -> SetupStatusRead:
    """Report setup state; mints on demand only when no usable token exists."""
    await ensure_setup_token(db, rotate=False)
    await db.commit()
    return SetupStatusRead(
        needs_admin=await needs_admin_query(db),
        setup_completed=await is_setup_completed(db),
    )


async def claim_bootstrap(db: AsyncSession, payload: BootstrapCreate) -> BootstrapResult:
    """Claim first-admin setup with the per-boot token under the setup lock.

    The advisory lock serialises every claim (and every ensure): the
    completion re-check and token verification happen inside it, so two
    concurrent claims yield exactly one creator and one domain-completed
    loser. Failed token presentations commit their budget increment before
    raising, so a rollback can never refund an attempt.
    """
    await acquire_setup_lock(db)
    if await is_setup_completed(db):
        await db.rollback()
        raise SetupCompletedError from None

    state = await get_setup_state(db)
    if state is None:
        state = SetupState(id=SETUP_STATE_ID, token_hash=None, attempts=0)
        db.add(state)
        await db.flush()

    if not verify_setup_token_value(state, payload.setup_token):
        await record_failed_setup_attempt(db, state)
        await db.commit()
        raise InvalidSetupTokenError from None

    validate_password_policy(payload.password, username=payload.username, email=payload.email)
    if await db.scalar(select(User.id).where(User.username == payload.username)) is not None:
        await db.rollback()
        raise UsernameTakenError from None
    if payload.email is not None and (
        await db.scalar(select(User.id).where(User.email == payload.email)) is not None
    ):
        await db.rollback()
        raise EmailTakenError from None

    # Completion re-check immediately before creating, under the lock.
    if await instance_admin_exists(db):
        await db.rollback()
        raise SetupCompletedError from None

    user = User(
        username=payload.username,
        email=payload.email,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        is_instance_admin=True,
        is_disabled=False,
        last_login_at=utcnow(),
    )
    db.add(user)
    try:
        await db.flush()
        _session_row, raw_token = await create_session(db, user)
        mark_setup_complete(state)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise UsernameTakenError from None

    return BootstrapResult(user=user, raw_session_token=raw_token)
