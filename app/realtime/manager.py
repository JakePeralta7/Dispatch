"""Per-connection WebSocket state and activity fan-out with revalidation.

Frame protocol (JSON text frames; see :mod:`app.realtime.router` for the
client->server side):

* server -> client ``activity``: only ``type``, ``project_id``,
  ``activity_id``, ``task_id``, ``verb`` and ``at`` (server publish time,
  UTC ISO-8601). Never payloads, secrets or description content.
  ``activity_id`` is a serial cursor value, not proof that every smaller id
  has committed; clients refetch a snapshot on (re)connect before advancing
  past it.
* server -> client ``resync_required``: a connection's bounded queue
  overflowed; pending activity hints were dropped and the client must
  resync via the HTTP activity endpoint.
* server -> client ``unsubscribed`` with ``reason="access_revoked"``: live
  membership revalidation on publish found the user no longer sees the
  project, so the subscription was dropped.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.websockets import WebSocket

from app.db import create_engine, create_engine_from_settings, create_session_factory
from app.events import ActivityEvent
from app.models import ApiToken, Session, User, utcnow
from app.services.authz import effective_project_role, get_project

logger = logging.getLogger("dispatch.realtime")

#: Default per-connection bound on queued outbound frames.
DEFAULT_QUEUE_SIZE = 256
#: Close a connection silent for this long (clients ping to keep it alive).
DEFAULT_IDLE_TIMEOUT_SECONDS = 120.0


def resolve_session_factory(app: FastAPI) -> async_sessionmaker[AsyncSession]:
    """Session factory for *app*: lifespan instance, else lazily built.

    Mirrors the HTTP setup gate's fallback: transports without lifespan
    (Starlette's TestClient) get an engine built from settings on first use
    and cached on ``app.state``, so every later user shares one pool created
    in the serving event loop.
    """
    factory: async_sessionmaker[AsyncSession] | None = getattr(app.state, "session_factory", None)
    if factory is not None:
        return factory
    settings = getattr(app.state, "settings", None)
    database_url = getattr(settings, "database_url", None) or (
        "postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch"
    )
    engine = (
        create_engine_from_settings(settings)
        if settings is not None and database_url == getattr(settings, "database_url", None)
        else create_engine(database_url)
    )
    app.state.engine = engine
    factory = create_session_factory(engine)
    app.state.session_factory = factory
    return factory


async def credential_is_live(
    db: AsyncSession,
    *,
    user_id: int,
    credential_kind: str | None,
    credential_fingerprint: str | None = None,
    api_token_id: int | None = None,
) -> bool:
    """Whether the credential bound to a socket is still live.

    Session: the row with that token_hash exists for this user, is
    unrevoked and unexpired. Token: the row exists for this user, is
    unrevoked and unexpired. Legacy unbound tickets (kind is None -- manual
    mints and test overrides) stay live here; the caller still checks the
    user row itself for disabled/gone.
    """
    now = utcnow()
    if credential_kind == "session":
        if not credential_fingerprint:
            return False
        session_row = await db.scalar(
            select(Session).where(Session.token_hash == credential_fingerprint)
        )
        return (
            session_row is not None
            and session_row.user_id == user_id
            and session_row.revoked_at is None
            and session_row.expires_at > now
        )
    if credential_kind == "token":
        if api_token_id is None:
            return False
        token_row = await db.get(ApiToken, api_token_id)
        return (
            token_row is not None
            and token_row.user_id == user_id
            and token_row.revoked_at is None
            and (token_row.expires_at is None or token_row.expires_at > now)
        )
    return True


class Connection:
    """One authenticated socket: subscriptions, bounded queue, send lock.

    ``activity`` frames travel through the bounded queue drained by a single
    sender task; control replies (``pong``, ``subscribed``, errors) may be
    sent directly. Both paths take the same lock, so a direct send can never
    interleave bytes with a queued send.
    """

    def __init__(
        self,
        websocket: WebSocket,
        *,
        user_id: int,
        queue_size: int = DEFAULT_QUEUE_SIZE,
        credential_kind: str | None = None,
        credential_fingerprint: str | None = None,
        api_token_id: int | None = None,
    ) -> None:
        if queue_size < 1:
            raise ValueError("queue_size must be at least 1")
        self.websocket = websocket
        self.user_id = user_id
        self.credential_kind = credential_kind
        self.credential_fingerprint = credential_fingerprint
        self.api_token_id = api_token_id
        self.project_ids: set[int] = set()
        self.closed = False
        self.close_code: int | None = None
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=queue_size)
        self._send_lock = asyncio.Lock()
        self._sender_task: asyncio.Task[None] | None = None

    # -- lifecycle ---------------------------------------------------------

    def start_sender(self) -> None:
        """Start the task draining the outbound queue to the socket."""
        if self._sender_task is None and not self.closed:
            self._sender_task = asyncio.ensure_future(self._run_sender())

    async def close(self) -> None:
        """Mark closed, drop every subscription and stop the sender task."""
        self.closed = True
        self.project_ids.clear()
        task = self._sender_task
        self._sender_task = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    # -- subscriptions -----------------------------------------------------

    def drop_subscription(self, project_id: int) -> bool:
        """Remove *project_id* synchronously; True only on the transition."""
        if project_id in self.project_ids:
            self.project_ids.discard(project_id)
            return True
        return False

    def request_close(self, code: int = 4401, reason: str = "credential_revoked") -> bool:
        """Queue socket termination (4401) without blocking the publisher.

        Drops every subscription synchronously and enqueues an internal
        close frame the sender task honours by closing the socket. The
        enqueue never awaits: on a full queue every pending frame is
        drained synchronously so the close frame always fits (the queue is
        bounded below by 1). Returns False when already closed/closing.
        """
        if self.closed or self.close_code is not None:
            return False
        self.close_code = code
        self.project_ids.clear()
        frame = {"type": "_close", "code": code, "reason": reason}
        try:
            self._queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
            pass
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        try:
            self._queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:  # pragma: no cover - queue bound is >= 1
            return False

    # -- sending -----------------------------------------------------------

    async def send_frame(self, frame: dict[str, Any]) -> None:
        """Send one frame now, serialized against the queue sender."""
        async with self._send_lock:
            await self.websocket.send_json(frame)

    def offer_activity(self, frame: dict[str, Any]) -> bool:
        """Enqueue one activity hint without blocking the publisher.

        Activity frames are expendable hints: on overflow every pending
        activity frame is dropped and one ``resync_required`` control frame
        is emitted per affected project — the triggering project plus every
        project whose queued hints were cleared — so no project loses hints
        silently. Resync frames are never the ones dropped to make room.
        """
        if self.closed:
            return False
        try:
            self._queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
            pass
        kept, cleared_projects = self._clear_activity_frames()
        affected: list[Any] = []
        for project_id in [frame.get("project_id"), *cleared_projects]:
            if project_id not in affected:
                affected.append(project_id)
        already_pending = [
            kept_frame.get("project_id")
            for kept_frame in kept
            if kept_frame.get("type") == "resync_required"
        ]
        resyncs = [
            {"type": "resync_required", "project_id": project_id}
            for project_id in affected
            if project_id not in already_pending
        ]
        for item in self._fit_with_resyncs(kept, resyncs, affected):
            try:
                self._queue.put_nowait(item)
            except asyncio.QueueFull:  # bound smaller than the affected set itself
                logger.warning("dropping resync frame for user %s: queue bound", self.user_id)
        return False

    def _fit_with_resyncs(
        self,
        kept: list[dict[str, Any]],
        resyncs: list[dict[str, Any]],
        affected: list[Any],
    ) -> list[dict[str, Any]]:
        """Return kept + resyncs trimmed to the queue bound.

        Room is made by dropping the oldest pre-existing queued frames
        first (non-resync frames, then resyncs for unaffected projects);
        the just-built resync frames are never dropped. Only when the
        bound is smaller than the affected set itself can a pending resync
        for an affected project be the one sacrificed.
        """
        frames = [*kept, *resyncs]
        protected = {id(item) for item in resyncs}
        maxsize = self._queue.maxsize
        while maxsize > 0 and len(frames) > maxsize:
            victim = self._oldest_droppable(frames, protected, affected)
            if victim is None:  # pragma: no cover - only protected frames remain
                break
            frames.pop(victim)
        return frames

    @staticmethod
    def _oldest_droppable(
        frames: list[dict[str, Any]], protected: set[int], affected: list[Any]
    ) -> int | None:
        """Index of the oldest droppable frame, least-valuable tier first."""

        def _tier(item: dict[str, Any]) -> int:
            if item.get("type") != "resync_required":
                return 0
            return 2 if item.get("project_id") in affected else 1

        candidates = [
            (index, _tier(item)) for index, item in enumerate(frames) if id(item) not in protected
        ]
        if not candidates:
            return None
        return min(candidates, key=lambda pair: (pair[1], pair[0]))[0]

    def offer_control(self, frame: dict[str, Any]) -> bool:
        """Enqueue a control frame, evicting activity hints if full."""
        if self.closed:
            return False
        try:
            self._queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
            pass
        kept, _cleared_projects = self._clear_activity_frames()
        kept.append(frame)
        for item in kept:
            try:
                self._queue.put_nowait(item)
            except asyncio.QueueFull:
                logger.warning("dropping control frame for user %s: queue full", self.user_id)
                return False
        return True

    def _clear_activity_frames(self) -> tuple[list[dict[str, Any]], list[Any]]:
        """Drain the queue synchronously.

        Returns the kept non-activity frames plus the project ids of every
        cleared activity frame, in first-seen order.
        """
        kept: list[dict[str, Any]] = []
        cleared_projects: list[Any] = []
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item.get("type") != "activity":
                kept.append(item)
            elif item.get("project_id") not in cleared_projects:
                cleared_projects.append(item.get("project_id"))
        return kept, cleared_projects

    async def _run_sender(self) -> None:
        try:
            while not self.closed:
                frame = await self._queue.get()
                try:
                    if frame.get("type") == "_close":
                        async with self._send_lock:
                            await self.websocket.close(code=int(frame.get("code", 4401)))
                        self.closed = True
                        break
                    await self.send_frame(frame)
                except Exception:  # noqa: BLE001 - dead socket ends the sender
                    logger.exception("realtime sender for user %s failed", self.user_id)
                    self.closed = True
                    break
        except asyncio.CancelledError:
            raise


class WsManager:
    """Connection registry plus the bus publish handler.

    Membership is revalidated live on every publish with a fresh session:
    a revoked subscriber loses the subscription and is told why, a database
    error drops that one delivery but keeps the connection (fail closed on
    delivery, not on connection).
    """

    def __init__(
        self,
        *,
        session_factory_resolver: Callable[[], async_sessionmaker[AsyncSession]],
        queue_size: int = DEFAULT_QUEUE_SIZE,
        idle_timeout: float = DEFAULT_IDLE_TIMEOUT_SECONDS,
    ) -> None:
        if queue_size < 1:
            raise ValueError("queue_size must be at least 1")
        self._session_factory_resolver = session_factory_resolver
        self.queue_size = queue_size
        self.idle_timeout = idle_timeout
        self._connections: set[Connection] = set()

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    def new_connection(
        self,
        websocket: WebSocket,
        user_id: int,
        *,
        credential_kind: str | None = None,
        credential_fingerprint: str | None = None,
        api_token_id: int | None = None,
    ) -> Connection:
        return Connection(
            websocket,
            user_id=user_id,
            queue_size=self.queue_size,
            credential_kind=credential_kind,
            credential_fingerprint=credential_fingerprint,
            api_token_id=api_token_id,
        )

    async def register(self, connection: Connection) -> None:
        """Track *connection* and start its queue sender task."""
        self._connections.add(connection)
        connection.start_sender()

    async def remove(self, connection: Connection) -> None:
        """Untrack *connection*, dropping subscriptions and queued frames."""
        self._connections.discard(connection)
        await connection.close()

    async def publish(self, event: ActivityEvent) -> None:
        """Bus subscriber: fan one committed activity event out per project."""
        project_id = event.project_id
        if project_id is None:
            return
        frame: dict[str, Any] = {
            "type": "activity",
            "project_id": project_id,
            "activity_id": event.activity_id,
            "task_id": event.task_id,
            "verb": event.verb,
            "at": utcnow().isoformat(),
        }
        targets = [
            conn
            for conn in list(self._connections)
            if not conn.closed and project_id in conn.project_ids
        ]
        for connection in targets:
            verdict = await self._revalidate(connection, project_id)
            if verdict == "dead":
                # Credential died (session/token revoked or expired, or
                # the user is gone/disabled): drop every subscription and
                # terminate the socket. request_close only enqueues, so
                # the publisher never awaits the socket here.
                connection.request_close(4401, "credential_revoked")
                continue
            if verdict == "revoked":
                if connection.drop_subscription(project_id):
                    connection.offer_control(
                        {
                            "type": "unsubscribed",
                            "project_id": project_id,
                            "reason": "access_revoked",
                        }
                    )
                continue
            if verdict == "ok" and project_id in connection.project_ids:
                # Synchronous re-check: a manual unsubscribe may have landed
                # while revalidation awaited the database.
                connection.offer_activity(frame)

    async def _revalidate(self, connection: Connection, project_id: int) -> str:
        """Fresh-session check: ok, revoked (project), dead (credential), or error."""
        try:
            async with self._session_factory_resolver()() as db:
                user = await db.get(User, connection.user_id)
                if user is None or user.is_disabled:
                    return "dead"
                if not await credential_is_live(
                    db,
                    user_id=connection.user_id,
                    credential_kind=connection.credential_kind,
                    credential_fingerprint=connection.credential_fingerprint,
                    api_token_id=connection.api_token_id,
                ):
                    return "dead"
                project = await get_project(db, project_id)
                if project is None:
                    return "revoked"
                role = await effective_project_role(db, user, project)
                return "ok" if role is not None else "revoked"
        except Exception:  # noqa: BLE001 - drop delivery, keep connection
            logger.exception(
                "realtime revalidation failed for user %s project %s; dropping delivery",
                connection.user_id,
                project_id,
            )
            return "error"
