"""Share-link HTTP routes: project management plus the public capability reader.

Authenticated routes are thin adapters over app.services.sharing and follow the
project-private rules (viewer+ reads, admin+ create/revoke). The public pair is
deliberately unauthenticated: the token in the path is the capability, the
payload is sanitized, and unknown/revoked/expired/archived targets are the same
404. The unlock POST is the second sanctioned CSRF exemption outside Bearer
tokens (app.auth.middleware): it never reads a session or cookie.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response

from app.api.deps import Caller, DbSession
from app.auth.net import client_ip
from app.config import Settings
from app.errors import AppError
from app.schemas.common import Items
from app.schemas.sharing import (
    PublicShareRead,
    ShareLinkCreate,
    ShareLinkCreated,
    ShareLinkRead,
    ShareUnlockRead,
    ShareUnlockRequest,
)
from app.services import sharing as share_service

router = APIRouter(tags=["sharing"])

_PUBLIC_CACHE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}

_UNIFORM_404: dict[int | str, dict[str, object]] = {
    404: {
        "description": (
            "Unknown, revoked, expired, archived or deleted target (all indistinguishable)."
        )
    }
}


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def _throttle(request: Request) -> share_service.ShareAccessThrottle | None:
    return getattr(request.app.state, "share_access_throttle", None)


def _secret(request: Request) -> str | bytes:
    """The per-process signing secret, or a fail-closed 503.

    Never falls back to a hardcoded value: a predictable secret would make
    unlock tokens forgeable for any password-protected link.
    """
    secret = getattr(request.app.state, "csrf_secret", None)
    if secret is None:
        raise AppError(
            "sharing_unavailable",
            "External sharing is not available on this instance.",
            503,
        )
    return secret


def _password_throttle(request: Request) -> share_service.ShareAccessThrottle | None:
    """The dedicated password-attempt limiter (10/5 min in production)."""
    return getattr(request.app.state, "share_password_throttle", None)


# --- management --------------------------------------------------------------


@router.get("/projects/{project_id}/share-links", response_model=Items[ShareLinkRead])
async def list_share_links(
    project_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[ShareLinkRead]:
    """List a project's share links, newest first (viewer+; no token material)."""
    return await share_service.list_share_links(
        db, current.user, project_id, limit=limit, offset=offset
    )


@router.post("/projects/{project_id}/share-links", response_model=ShareLinkCreated, status_code=201)
async def create_share_link(
    project_id: int, payload: ShareLinkCreate, db: DbSession, current: Caller
) -> ShareLinkCreated:
    """Create one read-only link for the project, a board or a task (admin+).

    The plaintext token is returned exactly once; only its hash is stored.
    """
    return await share_service.create_share_link(db, current.user, project_id, payload)


@router.get("/projects/{project_id}/share-links/{share_link_id}", response_model=ShareLinkRead)
async def get_share_link(
    project_id: int, share_link_id: int, db: DbSession, current: Caller
) -> ShareLinkRead:
    """Read one link's metadata (viewer+)."""
    return await share_service.get_share_link(db, current.user, project_id, share_link_id)


@router.delete("/projects/{project_id}/share-links/{share_link_id}", status_code=204)
async def revoke_share_link(
    project_id: int, share_link_id: int, db: DbSession, current: Caller
) -> Response:
    """Revoke a link (admin+, idempotent); every later access is a 404."""
    await share_service.revoke_share_link(db, current.user, project_id, share_link_id)
    return Response(status_code=204)


# --- public capability routes -------------------------------------------------


@router.get(
    "/public/shares/{token}",
    response_model=PublicShareRead,
    responses={
        **_UNIFORM_404,
        401: {"description": "The link is password protected (share_password_required)."},
        429: {"description": "Too many reads for this link and source address."},
    },
)
async def read_public_share(
    token: str,
    request: Request,
    response: Response,
    db: DbSession,
    x_share_unlock: Annotated[
        str | None,
        Header(description="Unlock token from POST /public/shares/{token}/unlock."),
    ] = None,
) -> PublicShareRead:
    """Sanitized read-only payload for a public link; anything invalid is 404."""
    response.headers.update(_PUBLIC_CACHE_HEADERS)
    settings = _settings(request)
    return await share_service.get_public_share(
        db,
        token,
        secret=_secret(request),
        unlock_token=x_share_unlock,
        throttle=_throttle(request),
        client_ip=client_ip(request, settings),
    )


@router.post(
    "/public/shares/{token}/unlock",
    response_model=ShareUnlockRead,
    responses={
        **_UNIFORM_404,
        403: {"description": "Wrong password (share_password_invalid)."},
        429: {"description": "Too many password attempts for this link and source address."},
    },
)
async def unlock_public_share(
    token: str,
    payload: ShareUnlockRequest,
    request: Request,
    response: Response,
    db: DbSession,
) -> ShareUnlockRead:
    """Check a link password (rate limited, audited) and mint an unlock token."""
    response.headers.update(_PUBLIC_CACHE_HEADERS)
    settings = _settings(request)
    return await share_service.unlock_share_link(
        db,
        token,
        payload.password,
        secret=_secret(request),
        throttle=_password_throttle(request),
        client_ip=client_ip(request, settings),
    )


__all__ = ["router"]
