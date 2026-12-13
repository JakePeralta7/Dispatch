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
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.websockets import WebSocket

from app.api.authz import effective_project_role, get_project
from app.db import create_engine, create_session_factory
from app.events import ActivityEvent
from app.models import User, utcnow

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
    engine = create_engine(database_url)
    app.state.engine = engine
    factory = create_session_factory(engine)
    app.state.session_factory = factory
    return factory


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
    ) -> None:
        if queue_size < 1:
            raise ValueError("queue_size must be at least 1")
        self.websocket = websocket
        self.user_id = user_id
        self.project_ids: set[int] = set()
        self.closed = False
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

    # -- sending -----------------------------------------------------------

    async def send_frame(self, frame: dict[str, Any]) -> None:
        """Send one frame now, serialized against the queue sender."""
        async with self._send_lock:
            await self.websocket.send_json(frame)

    def offer_activity(self, frame: dict[str, Any]) -> bool:
        """Enqueue one activity hint without blocking the publisher.

        Activity frames are expendable hints: on overflow every pending
        activity frame is dropped and a single ``resync_required`` control
        frame for the project takes their place.
        """
        if self.closed:
            return False
        try:
            self._queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
            pass
        kept = self._clear_activity_frames()
        resync = {"type": "resync_required", "project_id": frame.get("project_id")}
        if resync not in kept:
            kept.append(resync)
        for item in kept:
            try:
                self._queue.put_nowait(item)
            except asyncio.QueueFull:  # queue full of control frames only
                logger.warning("dropping frame for user %s: control queue full", self.user_id)
        return False

    def offer_control(self, frame: dict[str, Any]) -> bool:
        """Enqueue a control frame, evicting activity hints if full."""
        if self.closed:
            return False
        try:
            self._queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
            pass
        kept = self._clear_activity_frames()
        kept.append(frame)
        for item in kept:
            try:
                self._queue.put_nowait(item)
            except asyncio.QueueFull:
                logger.warning("dropping control frame for user %s: queue full", self.user_id)
                return False
        return True

    def _clear_activity_frames(self) -> list[dict[str, Any]]:
        """Drain the queue synchronously, returning non-activity frames."""
        kept: list[dict[str, Any]] = []
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item.get("type") != "activity":
                kept.append(item)
        return kept

    async def _run_sender(self) -> None:
        try:
            while not self.closed:
                frame = await self._queue.get()
                try:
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

    def new_connection(self, websocket: WebSocket, user_id: int) -> Connection:
        return Connection(websocket, user_id=user_id, queue_size=self.queue_size)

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
        """Fresh-session access check: ``ok``, ``revoked`` or ``error``."""
        try:
            async with self._session_factory_resolver()() as db:
                user = await db.get(User, connection.user_id)
                if user is None or user.is_disabled:
                    return "revoked"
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
