"""First-access setup endpoints: status and the atomic bootstrap claim."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession
from app.api.schemas.setup import BootstrapCreate, SetupStatusRead
from app.api.schemas.users import UserRead, user_read
from app.auth.csrf import fresh_csrf_token_for_session, set_csrf_cookie
from app.auth.passwords import hash_password, validate_password_policy
from app.auth.sessions import create_session, set_session_cookie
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
from app.errors import AppError
from app.models import SetupState, User, utcnow

router = APIRouter(tags=["setup"])


def _setup_completed_error() -> AppError:
    return AppError("setup_completed", "Setup has already been completed.", 409)


@router.get("/setup/status", response_model=SetupStatusRead)
async def setup_status(db: DbSession) -> SetupStatusRead:
    """Report setup state; mints on demand only when no usable token exists."""
    await ensure_setup_token(db, rotate=False)
    await db.commit()
    return SetupStatusRead(
        needs_admin=await needs_admin_query(db),
        setup_completed=await is_setup_completed(db),
    )


@router.post("/setup/bootstrap", response_model=UserRead, status_code=201)
async def bootstrap(
    payload: BootstrapCreate, db: DbSession, request: Request, response: Response
) -> UserRead:
    """Claim first-admin setup with the per-boot token under the setup lock.

    The advisory lock serialises every claim (and every ensure): the
    completion re-check and token verification happen inside it, so two
    concurrent claims yield exactly one creator and one 409 loser. Failed
    token presentations commit their budget increment before raising, so
    a rollback can never refund an attempt.
    """
    await acquire_setup_lock(db)
    if await is_setup_completed(db):
        await db.rollback()
        raise _setup_completed_error()

    state = await get_setup_state(db)
    if state is None:
        state = SetupState(id=SETUP_STATE_ID, token_hash=None, attempts=0)
        db.add(state)
        await db.flush()

    if not verify_setup_token_value(state, payload.setup_token):
        await record_failed_setup_attempt(db, state)
        await db.commit()
        raise AppError("invalid_setup_token", "Invalid setup token.", 401)

    validate_password_policy(payload.password, username=payload.username, email=payload.email)
    if await db.scalar(select(User.id).where(User.username == payload.username)) is not None:
        await db.rollback()
        raise AppError("username_taken", "That username is already in use.", 409)
    if payload.email is not None and (
        await db.scalar(select(User.id).where(User.email == payload.email)) is not None
    ):
        await db.rollback()
        raise AppError("email_taken", "That email is already in use.", 409)

    # Completion re-check immediately before creating, under the lock.
    if await instance_admin_exists(db):
        await db.rollback()
        raise _setup_completed_error()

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
        raise AppError("username_taken", "That username is already in use.", 409) from None

    set_session_cookie(response, request, raw_token)
    set_csrf_cookie(response, request, fresh_csrf_token_for_session(request, raw_token))
    return user_read(user)
