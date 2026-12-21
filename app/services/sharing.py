"""External sharing: public read-only capability links (E19).

Security design
---------------
* **Capability tokens.** new_share_token() mints a 256-bit URL-safe token;
  only its SHA-256 hex is stored (ShareLink.token_hash) and the plaintext is
  returned exactly once at creation. Resolution re-hashes the presented token
  and verifies the stored digest with hmac.compare_digest before any row is
  trusted.
* **Single target.** A link row carries its project and, for board/task
  scopes, exactly one narrowed target (database CHECK). The public reader
  never accepts an id from the request: the token alone selects the target.
* **Uniform 404.** Unknown, malformed, revoked, expired, archived and
  deleted targets all answer the same 404 body. A valid link with a
  password answers 401 share_password_required (the portal must know to
  prompt) and a wrong password 403 share_password_invalid.
* **Passwords.** Optional passwords are Argon2id hashes (never plaintext).
  A correct check mints a short-lived HMAC unlock token bound to the link
  id; subsequent reads present it in a header, never a URL.
* **Rate limits.** A bounded in-process sliding window (single-replica
  deployment contract) caps reads per link prefix + source address and,
  separately, password attempts.
* **Audit.** Creation, views, password failures, revocation and access
  attempts against expired/revoked targets land in security_event with no
  token, password or hash in the detail document. Unknown-token guesses are
  deliberately not audited (unbounded anonymous noise).
* **Sanitized output.** Public payloads carry task titles/descriptions and
  status names only -- no internal ids, comments, attachments, custom
  fields, emails or usernames.

Expired links are not swept automatically; their rows stay readable to
project admins and are inert (the expiry check is authoritative).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password, verify_password
from app.errors import AppError, not_found, validation_error
from app.models import (
    Board,
    Project,
    ShareLink,
    Task,
    TaskStatus,
    User,
    utcnow,
)
from app.schemas.common import Items
from app.schemas.sharing import (
    PublicBoardInfo,
    PublicProjectInfo,
    PublicShareRead,
    PublicStatusInfo,
    PublicTaskDetail,
    PublicTaskSummary,
    ShareLinkCreate,
    ShareLinkCreated,
    ShareLinkRead,
    ShareUnlockRead,
)
from app.services import security_audit
from app.services.authz import get_project, require_project_role
from app.services.pagination import paginate

#: Bytes of entropy behind one capability token.
TOKEN_BYTES = 32
#: Stored token prefix length for display (never enough to use the token).
TOKEN_PREFIX_LENGTH = 12
#: Accepted token alphabet/length; anything else is a uniform 404.
TOKEN_PATTERN = r"^[A-Za-z0-9_-]{20,200}$"
#: SPA route that renders a public link.
PUBLIC_PATH_TEMPLATE = "/share/{token}"
#: Read budget per link prefix + source address in one window.
DEFAULT_READ_LIMIT = 60
#: Password-attempt budget per link prefix + source address in one window.
DEFAULT_PASSWORD_LIMIT = 10
DEFAULT_RATE_WINDOW_SECONDS = 60.0
DEFAULT_PASSWORD_WINDOW_SECONDS = 300.0
DEFAULT_RATE_MAX_KEYS = 2048
#: Public listings are bounded; the payload reports truncation.
PUBLIC_TASK_LIMIT = 200
PUBLIC_SUBTASK_LIMIT = 50
#: How long a password check stays valid.
UNLOCK_TTL = timedelta(hours=2)


def sha256_hex(value: str) -> str:
    """Hex SHA-256 used for capability tokens."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_share_token(token: str) -> str:
    """The stored digest for a presented capability token."""
    return sha256_hex(token)


def new_share_token() -> tuple[str, str, str]:
    """Mint (plaintext, stored hash, display prefix) for one share link."""
    plaintext = secrets.token_urlsafe(TOKEN_BYTES)
    return plaintext, hash_share_token(plaintext), plaintext[:TOKEN_PREFIX_LENGTH]


def public_path(token: str) -> str:
    """SPA path an anonymous visitor opens for a token."""
    return PUBLIC_PATH_TEMPLATE.format(token=token)


class ShareAccessThrottle:
    """Bounded sliding-window limiter for public link traffic.

    One instance is shared by the process (app.state.share_access_throttle)
    and keyed by caller-chosen strings; keys never contain a full token. Like
    the login and form throttles this is single-process state, acceptable
    because the deployment is single-replica and this is a speed bump in
    front of 256-bit capability tokens and Argon2, not the only barrier.
    """

    def __init__(
        self,
        *,
        now: Callable[[], float] = time.monotonic,
        limit: int = DEFAULT_READ_LIMIT,
        window_seconds: float = DEFAULT_RATE_WINDOW_SECONDS,
        max_keys: int = DEFAULT_RATE_MAX_KEYS,
    ) -> None:
        self._now = now
        self.limit = limit
        self.window_seconds = window_seconds
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def tracked_count(self) -> int:
        with self._lock:
            return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def allow(self, key: str) -> bool:
        """Record one attempt; False when the key is over its window budget."""
        with self._lock:
            now = self._now()
            if key not in self._hits and len(self._hits) >= self._max_keys:
                # Bounded memory without resetting a live budget: only expired
                # windows are pruned. When every tracked window is still live,
                # a new key is refused (it gets no budget this window) instead
                # of evicting someone else's live window. An attacker can
                # therefore fill the map and cause 429s, but can never reset
                # an exhausted password budget by flooding distinct keys.
                self._prune(now)
                if len(self._hits) >= self._max_keys:
                    return False
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def _prune(self, now: float) -> None:
        for key in list(self._hits):
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window_seconds:
                hits.popleft()
            if not hits:
                del self._hits[key]


def _rate_limited() -> AppError:
    return AppError("rate_limited", "Too many attempts; try again later.", 429)


def check_read_rate(throttle: ShareAccessThrottle | None, token: str, client_ip: str) -> None:
    """Consume one read attempt for this link prefix + address or raise 429."""
    limiter = throttle or ShareAccessThrottle()
    if not limiter.allow(f"share-read:{token[:TOKEN_PREFIX_LENGTH]}:{client_ip}"):
        raise _rate_limited()


def check_password_rate(throttle: ShareAccessThrottle | None, token: str, client_ip: str) -> None:
    """Consume one password attempt for this link prefix + address or raise 429.

    Production passes the dedicated password throttle (10 attempts / 5 min);
    the read throttle is a separate instance so a burst of reads can never
    consume or reset the password budget.
    """
    limiter = throttle or ShareAccessThrottle(
        limit=DEFAULT_PASSWORD_LIMIT, window_seconds=DEFAULT_PASSWORD_WINDOW_SECONDS
    )
    if not limiter.allow(f"share-pw:{token[:TOKEN_PREFIX_LENGTH]}:{client_ip}"):
        raise _rate_limited()


# --- unlock tokens -----------------------------------------------------------


def _unlock_key(secret: str | bytes) -> bytes:
    raw = secret.encode("utf-8") if isinstance(secret, str) else secret
    return hmac.new(raw, b"dispatch-share-unlock", hashlib.sha256).digest()


def _unlock_signature(secret: str | bytes, share_id: int, expires_epoch: int, binding: str) -> str:
    message = f"share-unlock:{share_id}:{expires_epoch}:{binding}".encode()
    return hmac.new(_unlock_key(secret), message, hashlib.sha256).hexdigest()


def _unlock_binding(link: ShareLink) -> str:
    """Bind an unlock token to the link's token digest and current password.

    Rotating the link token or changing/removing the password invalidates
    every outstanding unlock token, not just the link id.
    """
    return sha256_hex(f"{link.token_hash}:{link.password_hash or ''}")


def issue_unlock_token(
    secret: str | bytes, share_id: int, binding: str = ""
) -> tuple[str, datetime]:
    """Mint a short-lived proof that one link's password was checked."""
    expires_epoch = int(time.time()) + int(UNLOCK_TTL.total_seconds())
    payload = base64.urlsafe_b64encode(f"{share_id}:{expires_epoch}".encode()).rstrip(b"=")
    signature = _unlock_signature(secret, share_id, expires_epoch, binding)
    expires_at = datetime.fromtimestamp(expires_epoch, tz=utcnow().tzinfo)
    return f"{payload.decode('ascii')}.{signature}", expires_at


def verify_unlock_token(
    secret: str | bytes,
    share_id: int,
    token: str | None,
    *,
    binding: str = "",
    now: datetime | None = None,
) -> bool:
    """Whether token is this link's unexpired unlock proof (constant time).

    Malformed input -- including a non-ASCII signature, which cannot equal an
    HMAC hex digest -- is a plain False, never an exception.
    """
    if not token or "." not in token:
        return False
    payload_part, _, signature = token.partition(".")
    if not signature.isascii():
        return False
    try:
        padded = payload_part + "=" * (-len(payload_part) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        raw_share_id, raw_expires = decoded.split(":", 1)
        token_share_id = int(raw_share_id)
        expires_epoch = int(raw_expires)
    except ValueError, UnicodeDecodeError, binascii.Error:
        return False
    if token_share_id != share_id:
        return False
    current = now or utcnow()
    if expires_epoch <= int(current.timestamp()):
        return False
    expected = _unlock_signature(secret, share_id, expires_epoch, binding)
    return hmac.compare_digest(expected, signature)


# --- management --------------------------------------------------------------


def _share_read(link: ShareLink, *, now: datetime | None = None) -> ShareLinkRead:
    current = now or utcnow()
    return ShareLinkRead(
        id=link.id,
        workspace_id=link.workspace_id,
        project_id=link.project_id,
        scope=link.scope,  # type: ignore[arg-type]
        board_id=link.board_id,
        task_id=link.task_id,
        label=link.label,
        token_prefix=link.token_prefix,
        has_password=link.password_hash is not None,
        expires_at=link.expires_at,
        revoked_at=link.revoked_at,
        is_expired=link.expires_at is not None and link.expires_at <= current,
        created_by_id=link.created_by_id,
        last_used_at=link.last_used_at,
        access_count=link.access_count,
        created_at=link.created_at,
        updated_at=link.updated_at,
    )


async def _scoped_project(db: AsyncSession, user: User, project_id: int, minimum: str) -> Project:
    project, _role = await require_project_role(db, user, project_id, minimum)
    return project


async def _scoped_link(
    db: AsyncSession, user: User, project_id: int, share_link_id: int, minimum: str
) -> tuple[Project, ShareLink]:
    project = await _scoped_project(db, user, project_id, minimum)
    link = await db.scalar(
        select(ShareLink).where(ShareLink.id == share_link_id, ShareLink.project_id == project.id)
    )
    if link is None:
        raise not_found("Share link")
    return project, link


async def _validate_target(
    db: AsyncSession, project: Project, payload: ShareLinkCreate
) -> tuple[int | None, int | None]:
    """Resolve and validate the narrowed target; returns (board_id, task_id)."""
    if payload.scope == "project":
        if payload.board_id is not None or payload.task_id is not None:
            raise validation_error(
                "invalid_share_target",
                "A project link cannot also name a board or task.",
                "scope",
                "Omit board_id/task_id for scope=project.",
            )
        return None, None
    if payload.scope == "board":
        if payload.board_id is None or payload.task_id is not None:
            raise validation_error(
                "invalid_share_target",
                "A board link needs exactly board_id.",
                "board_id",
                "Send board_id and no task_id for scope=board.",
            )
        board = await db.get(Board, payload.board_id)
        if board is None or board.project_id != project.id:
            raise validation_error(
                "invalid_share_target",
                "That board does not belong to this project.",
                "board_id",
                "Use a board of this project.",
            )
        return board.id, None
    if payload.task_id is None or payload.board_id is not None:
        raise validation_error(
            "invalid_share_target",
            "A task link needs exactly task_id.",
            "task_id",
            "Send task_id and no board_id for scope=task.",
        )
    task = await db.get(Task, payload.task_id)
    if task is None or task.project_id != project.id or task.deleted_at is not None:
        raise validation_error(
            "invalid_share_target",
            "That task does not belong to this project.",
            "task_id",
            "Use a live task of this project.",
        )
    return None, task.id


async def create_share_link(
    db: AsyncSession, user: User, project_id: int, payload: ShareLinkCreate
) -> ShareLinkCreated:
    """Create one hashed-token link; the plaintext is in the response only."""
    project = await _scoped_project(db, user, project_id, "admin")
    board_id, task_id = await _validate_target(db, project, payload)
    token, token_hash, prefix = new_share_token()
    link = ShareLink(
        workspace_id=project.workspace_id,
        project_id=project.id,
        board_id=board_id,
        task_id=task_id,
        scope=payload.scope,
        label=payload.label,
        token_hash=token_hash,
        token_prefix=prefix,
        password_hash=hash_password(payload.password) if payload.password else None,
        expires_at=payload.expires_at,
        created_by_id=user.id,
    )
    db.add(link)
    await db.flush()
    await security_audit.record_security_event(
        db,
        security_audit.SHARE_CREATE,
        "success",
        user_id=user.id,
        actor_id=user.id,
        detail={
            "share_link_id": link.id,
            "project_id": project.id,
            "scope": payload.scope,
            "board_id": board_id,
            "task_id": task_id,
            "expires_at": payload.expires_at.isoformat() if payload.expires_at else None,
            "password_protected": payload.password is not None,
        },
    )
    await db.commit()
    await db.refresh(link)
    created = _share_read(link)
    return ShareLinkCreated(**created.model_dump(), token=token, public_path=public_path(token))


async def list_share_links(
    db: AsyncSession,
    user: User,
    project_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[ShareLinkRead]:
    """Links of one project, newest first (admin+; no token material).

    Admin-only even though nothing secret is returned: prefix, scope, target
    ids and access metadata are operational details a read-only guest has no
    business seeing (E19 review L10).
    """
    project = await _scoped_project(db, user, project_id, "admin")
    rows = (
        await db.scalars(
            paginate(
                select(ShareLink)
                .where(ShareLink.project_id == project.id)
                .order_by(ShareLink.id.desc()),
                limit=limit,
                offset=offset,
            )
        )
    ).all()
    return Items(items=[_share_read(link) for link in rows])


async def get_share_link(
    db: AsyncSession, user: User, project_id: int, share_link_id: int
) -> ShareLinkRead:
    _project, link = await _scoped_link(db, user, project_id, share_link_id, "admin")
    return _share_read(link)


async def revoke_share_link(
    db: AsyncSession, user: User, project_id: int, share_link_id: int
) -> None:
    """Revoke a link (admin+; idempotent). Every later access is a uniform 404."""
    _project, link = await _scoped_link(db, user, project_id, share_link_id, "admin")
    if link.revoked_at is not None:
        return
    link.revoked_at = utcnow()
    await security_audit.record_security_event(
        db,
        security_audit.SHARE_REVOKE,
        "success",
        user_id=user.id,
        actor_id=user.id,
        detail={"share_link_id": link.id, "project_id": link.project_id, "scope": link.scope},
    )
    await db.commit()


# --- public access -----------------------------------------------------------


async def _link_by_token(db: AsyncSession, token: str) -> ShareLink:
    """Resolve a token to its row, or the uniform 404.

    The digest is compared with hmac.compare_digest after the indexed lookup,
    so no branch depends on a partial match.
    """
    if re.fullmatch(TOKEN_PATTERN, token) is None:
        raise not_found("Share link")
    digest = hash_share_token(token)
    link = await db.scalar(select(ShareLink).where(ShareLink.token_hash == digest))
    if link is None or not hmac.compare_digest(link.token_hash, digest):
        raise not_found("Share link")
    return link


async def _audit_public(
    db: AsyncSession,
    event_type: str,
    outcome: str,
    link: ShareLink | None,
    *,
    reason: str,
    commit: bool = True,
) -> None:
    """Record one anonymous share event without any token material."""
    detail: dict[str, object] = {"reason": reason}
    if link is not None:
        detail.update(
            {
                "share_link_id": link.id,
                "project_id": link.project_id,
                "scope": link.scope,
            }
        )
    await security_audit.record_security_event(
        db, event_type, outcome, detail=detail, commit=commit
    )


async def _live_project(db: AsyncSession, project_id: int) -> Project | None:
    project = await get_project(db, project_id)
    if project is None:
        return None
    if project.is_archived:
        return None
    return project


async def _require_live_target(
    db: AsyncSession, link: ShareLink
) -> tuple[Project, Board | None, Task | None]:
    """The live project/board/task behind a link, or audited uniform 404."""
    now = utcnow()
    if link.revoked_at is not None:
        await _audit_public(db, security_audit.SHARE_DENIED, "denied", link, reason="revoked")
        raise not_found("Share link")
    if link.expires_at is not None and link.expires_at <= now:
        await _audit_public(
            db, security_audit.SHARE_EXPIRED_ACCESS, "denied", link, reason="expired"
        )
        raise not_found("Share link")
    project = await _live_project(db, link.project_id)
    if project is None:
        await _audit_public(
            db, security_audit.SHARE_DENIED, "denied", link, reason="target_unavailable"
        )
        raise not_found("Share link")
    board: Board | None = None
    task: Task | None = None
    if link.scope == "board":
        board = await db.get(Board, link.board_id)
        if board is None or board.project_id != project.id:
            await _audit_public(
                db, security_audit.SHARE_DENIED, "denied", link, reason="target_unavailable"
            )
            raise not_found("Share link")
    if link.scope == "task":
        task = await db.get(Task, link.task_id)
        if task is None or task.project_id != project.id or task.deleted_at is not None:
            await _audit_public(
                db, security_audit.SHARE_DENIED, "denied", link, reason="target_unavailable"
            )
            raise not_found("Share link")
        if task.parent_task_id is not None:
            parent = await db.get(Task, task.parent_task_id)
            if parent is None or parent.deleted_at is not None:
                await _audit_public(
                    db, security_audit.SHARE_DENIED, "denied", link, reason="target_unavailable"
                )
                raise not_found("Share link")
    return project, board, task


async def _touch_link(db: AsyncSession, link: ShareLink) -> None:
    """Bump access metadata with one atomic statement (no lost updates).

    The ORM object is deliberately not mutated: a Core UPDATE plus an ORM
    attribute write could flush the stale attribute back over a concurrent
    increment. ``synchronize_session=False`` keeps the identity map out of it.
    """
    await db.execute(
        update(ShareLink)
        .where(ShareLink.id == link.id)
        .values(access_count=ShareLink.access_count + 1, last_used_at=utcnow())
        .execution_options(synchronize_session=False)
    )


def _require_password(link: ShareLink, unlock_token: str | None, secret: str | bytes) -> None:
    if link.password_hash is None:
        return
    if verify_unlock_token(secret, link.id, unlock_token, binding=_unlock_binding(link)):
        return
    raise AppError(
        "share_password_required",
        "This link is password protected.",
        401,
    )


async def unlock_share_link(
    db: AsyncSession,
    token: str,
    password: str,
    *,
    secret: str | bytes,
    throttle: ShareAccessThrottle | None = None,
    client_ip: str = "",
) -> ShareUnlockRead:
    """Check a link password (rate limited, audited) and mint an unlock token."""
    check_password_rate(throttle, token, client_ip)
    link = await _link_by_token(db, token)
    await _require_live_target(db, link)
    if link.password_hash is None:
        unlock_token, expires_at = issue_unlock_token(secret, link.id, _unlock_binding(link))
        return ShareUnlockRead(unlock_token=unlock_token, expires_at=expires_at)
    if not verify_password(link.password_hash, password):
        await _audit_public(
            db,
            security_audit.SHARE_PASSWORD_FAILURE,
            "failure",
            link,
            reason="wrong_password",
        )
        raise AppError(
            "share_password_invalid",
            "The password is incorrect.",
            403,
        )
    unlock_token, expires_at = issue_unlock_token(secret, link.id, _unlock_binding(link))
    await db.commit()
    return ShareUnlockRead(unlock_token=unlock_token, expires_at=expires_at)


async def _status_categories(db: AsyncSession, status_ids: set[int]) -> dict[int, str]:
    if not status_ids:
        return {}
    rows = await db.execute(
        select(TaskStatus.id, TaskStatus.category).where(TaskStatus.id.in_(status_ids))
    )
    return {status_id: category for status_id, category in rows.all()}


async def _task_keys(
    db: AsyncSession, tasks: list[Task]
) -> tuple[dict[int, str], dict[int, str], dict[int, str]]:
    """Map status id -> name, status id -> category, assignee id -> display name."""
    status_names: dict[int, str] = {}
    status_categories: dict[int, str] = {}
    assignees: dict[int, str] = {}
    status_ids = {task.status_id for task in tasks}
    if status_ids:
        rows = await db.execute(
            select(TaskStatus.id, TaskStatus.name, TaskStatus.category).where(
                TaskStatus.id.in_(status_ids)
            )
        )
        for status_id, name, category in rows.all():
            status_names[status_id] = name
            status_categories[status_id] = category
    assignee_ids = {task.assignee_id for task in tasks if task.assignee_id is not None}
    if assignee_ids:
        assignee_rows = await db.execute(
            select(User.id, User.display_name).where(User.id.in_(assignee_ids))
        )
        assignees = {user_id: name for user_id, name in assignee_rows.all()}
    return status_names, status_categories, assignees


async def _task_summaries(
    db: AsyncSession, project: Project, tasks: list[Task]
) -> list[PublicTaskSummary]:
    statuses, categories, assignees = await _task_keys(db, tasks)
    return [
        PublicTaskSummary(
            key=f"{project.key_prefix}-{task.task_number}",
            title=task.title,
            status=statuses.get(task.status_id, "Unknown"),
            status_category=categories.get(task.status_id, "todo"),
            priority=task.priority,
            due_date=task.due_date,
            assignee=assignees.get(task.assignee_id) if task.assignee_id else None,
            is_completed=task.completed_at is not None,
            updated_at=task.updated_at,
        )
        for task in tasks
    ]


async def _project_tasks(
    db: AsyncSession, project: Project, *, board: Board | None = None
) -> tuple[list[Task], bool]:
    stmt = (
        select(Task)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .where(Task.project_id == project.id, Task.deleted_at.is_(None))
        .order_by(TaskStatus.position_key, Task.position_key, Task.id)
    )
    if board is not None:
        if board.is_default:
            stmt = stmt.where(or_(Task.board_id == board.id, Task.board_id.is_(None)))
        else:
            stmt = stmt.where(Task.board_id == board.id)
    stmt = stmt.limit(PUBLIC_TASK_LIMIT + 1)
    tasks = list((await db.scalars(stmt)).all())
    truncated = len(tasks) > PUBLIC_TASK_LIMIT
    return tasks[:PUBLIC_TASK_LIMIT], truncated


async def _project_info(project: Project) -> PublicProjectInfo:
    return PublicProjectInfo(
        name=project.name, key=project.key_prefix, description=project.description
    )


async def _board_names(db: AsyncSession, project: Project) -> list[PublicBoardInfo]:
    boards = (
        await db.scalars(select(Board).where(Board.project_id == project.id).order_by(Board.name))
    ).all()
    return [PublicBoardInfo(name=board.name) for board in boards]


async def _status_infos(db: AsyncSession, project: Project) -> list[PublicStatusInfo]:
    statuses = (
        await db.scalars(
            select(TaskStatus)
            .where(TaskStatus.project_id == project.id)
            .order_by(TaskStatus.position_key, TaskStatus.id)
        )
    ).all()
    return [PublicStatusInfo(name=status.name, category=status.category) for status in statuses]


async def get_public_share(
    db: AsyncSession,
    token: str,
    *,
    secret: str | bytes,
    unlock_token: str | None = None,
    throttle: ShareAccessThrottle | None = None,
    client_ip: str = "",
) -> PublicShareRead:
    """Sanitized read-only payload for a live link, or the uniform 404.

    Rate limited per link prefix + address; password-protected links require a
    valid unlock token. A successful read is audited and bumps access metadata.
    """
    check_read_rate(throttle, token, client_ip)
    link = await _link_by_token(db, token)
    project, board, task = await _require_live_target(db, link)
    _require_password(link, unlock_token, secret)

    if link.scope == "task" and task is not None:
        subtasks = list(
            (
                await db.scalars(
                    select(Task)
                    .join(TaskStatus, TaskStatus.id == Task.status_id)
                    .where(Task.parent_task_id == task.id, Task.deleted_at.is_(None))
                    .order_by(TaskStatus.position_key, Task.position_key, Task.id)
                    .limit(PUBLIC_SUBTASK_LIMIT)
                )
            ).all()
        )
        statuses, categories, assignees = await _task_keys(db, [task, *subtasks])
        detail = PublicTaskDetail(
            key=f"{project.key_prefix}-{task.task_number}",
            title=task.title,
            description_text=task.description_text,
            status=statuses.get(task.status_id, "Unknown"),
            status_category=categories.get(task.status_id, "todo"),
            priority=task.priority,
            due_date=task.due_date,
            assignee=assignees.get(task.assignee_id) if task.assignee_id else None,
            is_completed=task.completed_at is not None,
            created_at=task.created_at,
            updated_at=task.updated_at,
            subtasks=await _task_summaries(db, project, subtasks),
        )
        payload = PublicShareRead(scope="task", project=await _project_info(project), task=detail)
    else:
        tasks, truncated = await _project_tasks(db, project, board=board)
        payload = PublicShareRead(
            scope="project" if board is None else "board",
            project=await _project_info(project),
            board=PublicBoardInfo(name=board.name) if board is not None else None,
            statuses=await _status_infos(db, project) if board is not None else [],
            tasks=await _task_summaries(db, project, tasks),
            truncated=truncated,
        )

    await _touch_link(db, link)
    await _audit_public(
        db,
        security_audit.SHARE_VIEW,
        "success",
        link,
        reason="viewed",
        commit=False,
    )
    await db.commit()
    return payload


__all__ = [
    "PUBLIC_PATH_TEMPLATE",
    "PUBLIC_TASK_LIMIT",
    "ShareAccessThrottle",
    "UNLOCK_TTL",
    "check_password_rate",
    "check_read_rate",
    "create_share_link",
    "get_public_share",
    "get_share_link",
    "hash_share_token",
    "issue_unlock_token",
    "list_share_links",
    "new_share_token",
    "public_path",
    "revoke_share_link",
    "sha256_hex",
    "unlock_share_link",
    "verify_unlock_token",
]
