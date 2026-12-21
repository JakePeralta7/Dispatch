"""Append-only security audit writer with strict redaction.

The security log is deliberately separate from the business activity
stream (``activity_event``): it answers "who authenticated, changed
access or touched a credential" for instance admins, while activity
answers "what happened to this task". Rows carry the subject
(``user_id``), the actor (``actor_id``; NULL for anonymous attempts),
request provenance and a small JSONB ``detail`` document.

Redaction happens before insert, not at read time: sensitive keys
(password/token/secret/hash/code/cookie/authorization/csrf/TOTP/recovery)
are dropped, values are limited to scalars/short string lists and text is
truncated. Callers must still never pass a credential in the first place;
this is the second line of defence the tests assert.
"""

from __future__ import annotations

from contextvars import ContextVar, Token

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.net import client_ip
from app.auth.protocols import RequestLike
from app.config import Settings
from app.models import SecurityEvent

OUTCOMES = ("success", "failure", "denied", "info")

#: The request being served, bound by the HTTP middleware so audit writers
#: deep in the service layer still record IP/user-agent/request id without
#: threading a Request through every signature. Unbound (CLI jobs, tests
#: calling services directly) simply records no provenance.
_AUDIT_REQUEST: ContextVar[RequestLike | None] = ContextVar("audit_request", default=None)


def bind_audit_request(request: RequestLike) -> Token[RequestLike | None]:
    """Bind the current request for audit provenance; pair with a reset."""
    return _AUDIT_REQUEST.set(request)


def reset_audit_request(token: Token[RequestLike | None]) -> None:
    _AUDIT_REQUEST.reset(token)


def current_audit_request() -> RequestLike | None:
    return _AUDIT_REQUEST.get()


#: Event type names (stable strings; the UI groups by prefix).
AUTH_LOGIN = "auth.login"
AUTH_LOGOUT = "auth.logout"
AUTH_OIDC_LOGIN = "auth.oidc_login"
AUTH_PASSWORD_CHANGE = "auth.password_change"
AUTH_PASSWORD_RESET_REQUEST = "auth.password_reset_request"
AUTH_PASSWORD_RESET = "auth.password_reset"
AUTH_INVITATION_ACCEPT = "auth.invitation_accept"
AUTH_INVITATION_SEND = "admin.invitation_send"
MFA_CHALLENGE = "auth.mfa_challenge"
MFA_ENROLL = "auth.mfa_enroll"
MFA_ENABLE = "auth.mfa_enable"
MFA_DISABLE = "auth.mfa_disable"
MFA_RECOVERY_REGENERATE = "auth.mfa_recovery_regenerate"
MFA_ADMIN_RESET = "admin.mfa_reset"
SESSION_REVOKE = "session.revoke"
SESSION_REVOKE_ALL = "session.revoke_all"
TOKEN_CREATE = "token.create"
TOKEN_REVOKE = "token.revoke"
SETTINGS_UPDATE = "settings.update"
ADMIN_USER_CREATE = "admin.user_create"
ADMIN_USER_UPDATE = "admin.user_update"
ADMIN_USER_PASSWORD_RESET = "admin.user_password_reset"
# External sharing (E19): guest membership lifecycle and public link use.
GUEST_INVITE = "guest.invite"
GUEST_ACCEPT = "guest.accept"
GUEST_UPDATE = "guest.update"
GUEST_REVOKE = "guest.revoke"
GUEST_ACCESS_DENIED = "guest.access_denied"
SHARE_CREATE = "share.create"
SHARE_VIEW = "share.view"
SHARE_PASSWORD_FAILURE = "share.password_failure"
SHARE_REVOKE = "share.revoke"
SHARE_EXPIRED_ACCESS = "share.expired_access"
SHARE_DENIED = "share.denied"

_SENSITIVE_MARKERS = (
    "password",
    "passwd",
    "token",
    "secret",
    "hash",
    "code",
    "cookie",
    "authorization",
    "csrf",
    "totp",
    "recovery",
    "credential",
    "key",
)
_MAX_TEXT = 200
_MAX_LIST = 20


def _sensitive(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SENSITIVE_MARKERS)


def _clean_text(value: str) -> str:
    printable = "".join(char for char in value if char.isprintable())
    return printable[:_MAX_TEXT]


def _clean_value(value: object) -> object | None:
    if isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        cleaned = _clean_text(value)
        return cleaned or None
    if isinstance(value, list | tuple):
        items = [
            item
            for item in (_clean_value(entry) for entry in value[:_MAX_LIST])
            if item is not None
        ]
        return items or None
    return None


def redact_detail(detail: dict[str, object] | None) -> dict[str, object]:
    """Drop sensitive keys and non-scalar values; truncate strings."""
    if not detail:
        return {}
    redacted: dict[str, object] = {}
    for key, value in detail.items():
        if not isinstance(key, str) or _sensitive(key):
            continue
        cleaned = _clean_value(value)
        if cleaned is not None:
            redacted[key] = cleaned
    return redacted


def _settings(request: RequestLike) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def _request_meta(
    request: RequestLike | None,
) -> tuple[str | None, str | None, str | None]:
    if request is None:
        return None, None, None
    try:
        ip = client_ip(request, _settings(request))
    except Exception:  # noqa: BLE001 - provenance must never break the action
        ip = None
    user_agent = (request.headers.get("user-agent") or "")[:255] or None
    state = getattr(request, "state", None)
    request_id = getattr(state, "request_id", None) or request.headers.get("x-request-id")
    return ip, user_agent, (str(request_id)[:64] if request_id else None)


async def record_security_event(
    db: AsyncSession,
    event_type: str,
    outcome: str,
    *,
    user_id: int | None = None,
    actor_id: int | None = None,
    request: RequestLike | None = None,
    detail: dict[str, object] | None = None,
    commit: bool = False,
) -> SecurityEvent:
    """Insert one audit row (flushed, not committed unless *commit*)."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown security outcome: {outcome!r}")
    ip, user_agent, request_id = _request_meta(request or current_audit_request())
    row = SecurityEvent(
        event_type=event_type[:64],
        outcome=outcome,
        user_id=user_id,
        actor_id=actor_id,
        ip_address=ip,
        user_agent=user_agent,
        detail=redact_detail(detail),
        request_id=request_id,
    )
    db.add(row)
    await db.flush()
    if commit:
        await db.commit()
    return row
