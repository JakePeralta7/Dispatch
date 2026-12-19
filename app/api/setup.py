"""First-access setup endpoints: status and the atomic bootstrap claim."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.deps import DbSession
from app.auth.csrf import fresh_csrf_token_for_session, set_csrf_cookie
from app.auth.middleware import mark_setup_completed
from app.auth.sessions import set_session_cookie
from app.errors import AppError
from app.schemas.setup import BootstrapCreate, SetupStatusRead
from app.schemas.users import UserRead, user_read
from app.services.setup import (
    EmailTakenError,
    InvalidSetupTokenError,
    SetupCompletedError,
    UsernameTakenError,
    claim_bootstrap,
    read_setup_status,
)

router = APIRouter(tags=["setup"])


def _setup_completed_error() -> AppError:
    return AppError("setup_completed", "Setup has already been completed.", 409)


@router.get("/setup/status", response_model=SetupStatusRead)
async def setup_status(db: DbSession) -> SetupStatusRead:
    """Report setup state; mints on demand only when no usable token exists."""
    return await read_setup_status(db)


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
    try:
        result = await claim_bootstrap(db, payload)
    except SetupCompletedError:
        raise _setup_completed_error() from None
    except InvalidSetupTokenError:
        raise AppError("invalid_setup_token", "Invalid setup token.", 401) from None
    except UsernameTakenError:
        raise AppError("username_taken", "That username is already in use.", 409) from None
    except EmailTakenError:
        raise AppError("email_taken", "That email is already in use.", 409) from None

    # Setup is complete from here on: flip the middleware cache instead of
    # letting every later request re-read the database (or wait out the TTL).
    mark_setup_completed(request.app)
    set_session_cookie(response, request, result.raw_session_token)
    set_csrf_cookie(
        response, request, fresh_csrf_token_for_session(request, result.raw_session_token)
    )
    return user_read(result.user)
