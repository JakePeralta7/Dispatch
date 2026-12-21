"""API token management: create (plaintext once), list, revoke (Task 12).

These routes are session-only in practice: ``get_current_user`` refuses
token-authenticated calls to ``/api/v1/auth/tokens`` with
``scope_forbidden``, so a token can never mint or revoke tokens. Creation
returns the plaintext exactly once; every later read carries only the
SHA-256 hash's metadata (name, scopes, timestamps).
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from app.api.deps import Caller, DbSession
from app.api.errors import not_found, validation_error
from app.auth.tokens import generate_token, hash_token, normalize_scopes
from app.models import ApiToken, utcnow
from app.schemas.common import Items
from app.schemas.tokens import ApiTokenCreate, ApiTokenCreatedRead, ApiTokenRead, api_token_read
from app.services import security_audit

router = APIRouter(tags=["api-tokens"])


def _validate_scopes(raw: list[str] | None) -> list[str]:
    try:
        return normalize_scopes(raw)
    except ValueError as error:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "scopes",
            str(error),
        ) from None


@router.post("/auth/tokens", response_model=ApiTokenCreatedRead, status_code=201)
async def create_token(
    payload: ApiTokenCreate, db: DbSession, current: Caller, request: Request
) -> ApiTokenCreatedRead:
    """Create a token for the caller; the plaintext is returned once only."""
    scopes = _validate_scopes(payload.scopes)
    plaintext = generate_token()
    row = ApiToken(
        user_id=current.user.id,
        name=payload.name,
        token_hash=hash_token(plaintext),
        scopes=scopes,
        expires_at=payload.expires_at,
    )
    db.add(row)
    await db.flush()
    await security_audit.record_security_event(
        db,
        security_audit.TOKEN_CREATE,
        "success",
        user_id=current.user.id,
        actor_id=current.user.id,
        request=request,
        detail={"token_id": row.id, "name": payload.name, "scopes": scopes},
    )
    await db.commit()
    await db.refresh(row)
    return ApiTokenCreatedRead(**api_token_read(row).model_dump(), token=plaintext)


@router.get("/auth/tokens", response_model=Items[ApiTokenRead])
async def list_tokens(db: DbSession, current: Caller) -> Items[ApiTokenRead]:
    """The caller's tokens, newest first (no plaintext, ever)."""
    rows = list(
        (
            await db.scalars(
                select(ApiToken)
                .where(ApiToken.user_id == current.user.id)
                .order_by(ApiToken.id.desc())
            )
        ).all()
    )
    return Items(items=[api_token_read(row) for row in rows])


@router.delete("/auth/tokens/{token_id}", status_code=204)
async def revoke_token(token_id: int, db: DbSession, current: Caller, request: Request) -> Response:
    """Revoke one of the caller's tokens (others' tokens are 404)."""
    row = await db.scalar(
        select(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == current.user.id)
    )
    if row is None:
        raise not_found("API token")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        await security_audit.record_security_event(
            db,
            security_audit.TOKEN_REVOKE,
            "success",
            user_id=current.user.id,
            actor_id=current.user.id,
            request=request,
            detail={"token_id": row.id, "name": row.name},
        )
        await db.commit()
    return Response(status_code=204)
