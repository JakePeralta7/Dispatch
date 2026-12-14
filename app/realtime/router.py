"""Ticket minting endpoint and the ``/api/v1/ws`` WebSocket route.

Close codes: ``4401`` invalid/spent/expired ticket (or a ticket whose user
is gone/disabled), ``4403`` Origin mismatch or setup incomplete at connect.
The HTTP fail-closed setup middleware only sees HTTP scopes, so the socket
handler re-checks setup completion itself (defense in depth).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, WebSocket
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from app.auth.deps import CurrentUser, get_current_user
from app.auth.setup import is_setup_completed
from app.models import User
from app.realtime.manager import Connection, WsManager, credential_is_live, resolve_session_factory
from app.realtime.tickets import TICKET_TTL_SECONDS, TicketGrant, TicketStore
from app.services.authz import get_accessible_project

logger = logging.getLogger("dispatch.realtime")

router = APIRouter(tags=["realtime"])

# The ticket-mint endpoint's caller dependency, spelled directly from
# app.auth.deps so this module needs no app.api import (the same
# Annotated[CurrentUser, Depends(...)] shape as app.api.deps.Caller).
Caller = Annotated[CurrentUser, Depends(get_current_user)]

CLOSE_INVALID_TICKET = 4401
CLOSE_FORBIDDEN = 4403

_DEFAULT_PORTS = {"http": 80, "ws": 80, "https": 443, "wss": 443}


class TicketRead(BaseModel):
    ticket: str
    expires_in: int


def origin_matches(host_header: str | None, origin_header: str | None) -> bool:
    """True when Origin's host:port equals Host's host:port (Plogger pattern).

    Missing or unparseable headers never match: browsers always send Origin
    on a same-origin WebSocket handshake. Scheme default ports are
    normalised, so ``http://example.com`` matches ``Host: example.com`` and
    ``Host: example.com:80`` alike.
    """
    if not host_header or not origin_header:
        return False
    try:
        origin = urlsplit(origin_header)
        if origin.scheme not in _DEFAULT_PORTS or not origin.hostname:
            return False
        default_port = _DEFAULT_PORTS[origin.scheme]
        origin_port = origin.port if origin.port is not None else default_port
        host = urlsplit(f"//{host_header}")
        if not host.hostname:
            return False
        host_port = host.port if host.port is not None else default_port
    except ValueError:
        return False
    return (origin.hostname.lower(), origin_port) == (host.hostname.lower(), host_port)


@router.post("/ws/tickets", response_model=TicketRead)
async def mint_ticket(request: Request, current: Caller) -> TicketRead:
    """Mint a single-use ticket bound to the caller's user id.

    A normal authenticated, CSRF-guarded mutating POST: the session cookie
    authenticates the HTTP call, and the returned ticket alone authorizes
    exactly one WebSocket connect within its TTL.
    """
    store: TicketStore = request.app.state.ticket_store
    # Bind the minting credential identity so publish-time revalidation can
    # terminate this socket if that exact session/token later dies.
    credential_kind: str | None = None
    credential_fingerprint: str | None = None
    api_token_id: int | None = None
    if current.auth_method == "token" and current.api_token_id is not None:
        credential_kind = "token"
        api_token_id = current.api_token_id
    elif current.session_token_hash is not None:
        credential_kind = "session"
        credential_fingerprint = current.session_token_hash
    elif current.session is not None:
        credential_kind = "session"
        credential_fingerprint = current.session.token_hash
    return TicketRead(
        ticket=store.mint(
            current.user.id,
            credential_kind=credential_kind,
            credential_fingerprint=credential_fingerprint,
            api_token_id=api_token_id,
        ),
        expires_in=TICKET_TTL_SECONDS,
    )


async def _load_user_at_connect(app: Any, grant: TicketGrant) -> User | None:
    """Fresh user row for the ticket owner, or None when gone/disabled/dead."""
    async with resolve_session_factory(app)() as db:
        user = await db.get(User, grant.user_id)
        if user is None or user.is_disabled:
            return None
        if not await credential_is_live(
            db,
            user_id=grant.user_id,
            credential_kind=grant.credential_kind,
            credential_fingerprint=grant.credential_fingerprint,
            api_token_id=grant.api_token_id,
        ):
            return None
    return user


async def _setup_completed_at_connect(app: Any) -> bool:
    try:
        async with resolve_session_factory(app)() as db:
            return await is_setup_completed(db)
    except Exception:  # noqa: BLE001 - fail closed like the HTTP gate
        logger.exception("setup check at websocket connect failed; failing closed")
        return False


def _error_frame(code: str, message: str) -> dict[str, Any]:
    return {"type": "error", "code": code, "message": message}


def _project_id_from(data: dict[str, Any]) -> int | None:
    value = data.get("project_id")
    # bool is an int subclass; a JSON true is not a project id.
    return value if type(value) is int else None


async def _handle_subscribe(
    websocket: WebSocket, connection: Connection, data: dict[str, Any]
) -> None:
    project_id = _project_id_from(data)
    if project_id is None:
        await connection.send_frame(
            _error_frame("invalid_frame", "subscribe requires an integer project_id.")
        )
        return
    dead_credential = False
    try:
        async with resolve_session_factory(websocket.app)() as db:
            user = await db.get(User, connection.user_id)
            visible = None
            if user is not None and not user.is_disabled:
                visible = await get_accessible_project(db, user, project_id)
                if visible is not None and not await credential_is_live(
                    db,
                    user_id=connection.user_id,
                    credential_kind=connection.credential_kind,
                    credential_fingerprint=connection.credential_fingerprint,
                    api_token_id=connection.api_token_id,
                ):
                    dead_credential = True
    except Exception:  # noqa: BLE001 - report, keep the connection usable
        logger.exception("subscribe authorization failed for user %s", connection.user_id)
        await connection.send_frame(
            _error_frame("internal_error", "Subscription could not be checked.")
        )
        return
    if dead_credential:
        connection.request_close(4401, "credential_revoked")
        return
    if visible is None:
        # Invisible is indistinguishable from missing (404-coded), exactly
        # like the HTTP API: no hint that the project exists.
        await connection.send_frame(_error_frame("not_found", "Project not found."))
        return
    connection.project_ids.add(project_id)
    await connection.send_frame({"type": "subscribed", "project_id": project_id})


async def _handle_message(websocket: WebSocket, connection: Connection, text: str) -> None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError, ValueError:
        await connection.send_frame(_error_frame("invalid_frame", "Frames must be JSON objects."))
        return
    if not isinstance(data, dict):
        await connection.send_frame(_error_frame("invalid_frame", "Frames must be JSON objects."))
        return
    frame_type = data.get("type")
    if frame_type == "ping":
        await connection.send_frame({"type": "pong"})
    elif frame_type == "subscribe":
        await _handle_subscribe(websocket, connection, data)
    elif frame_type == "unsubscribe":
        project_id = _project_id_from(data)
        if project_id is None:
            await connection.send_frame(
                _error_frame("invalid_frame", "unsubscribe requires an integer project_id.")
            )
            return
        connection.drop_subscription(project_id)
        await connection.send_frame({"type": "unsubscribed", "project_id": project_id})
    else:
        await connection.send_frame(_error_frame("invalid_frame", "Unknown frame type."))


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Authenticated change-event stream; see module docstring for codes."""
    app = websocket.app
    if not origin_matches(websocket.headers.get("host"), websocket.headers.get("origin")):
        await websocket.close(code=CLOSE_FORBIDDEN, reason="origin_mismatch")
        return
    store: TicketStore = app.state.ticket_store
    # consume_grant() is synchronous: check-and-pop cannot interleave.
    grant = store.consume_grant(websocket.query_params.get("ticket", ""))
    if grant is None:
        await websocket.close(code=CLOSE_INVALID_TICKET, reason="invalid_ticket")
        return
    user_id = grant.user_id
    if not await _setup_completed_at_connect(app):
        await websocket.close(code=CLOSE_FORBIDDEN, reason="setup_incomplete")
        return
    try:
        user = await _load_user_at_connect(app, grant)
    except Exception:  # noqa: BLE001 - a broken lookup is a failed ticket
        logger.exception("websocket connect user lookup failed; failing closed")
        user = None
    if user is None:
        await websocket.close(code=CLOSE_INVALID_TICKET, reason="invalid_ticket")
        return

    manager: WsManager = app.state.ws_manager
    await websocket.accept()
    connection = manager.new_connection(
        websocket,
        user_id,
        credential_kind=grant.credential_kind,
        credential_fingerprint=grant.credential_fingerprint,
        api_token_id=grant.api_token_id,
    )
    await manager.register(connection)
    receive_task = asyncio.ensure_future(websocket.receive_text())
    try:
        # Poll the receive task on a short cadence as well as awaiting it:
        # a sender-side close (credential death) must terminate this loop
        # promptly even when the peer never answers the close handshake,
        # so a plain shielded receive would hang until the idle timeout.
        idle_deadline = time.monotonic() + manager.idle_timeout
        while True:
            done, _pending = await asyncio.wait({receive_task}, timeout=0.1)
            if connection.closed or connection.close_code is not None:
                break
            if not done:
                if time.monotonic() >= idle_deadline:
                    await websocket.close(code=1001, reason="idle_timeout")
                    break
                continue
            try:
                text = receive_task.result()
            except WebSocketDisconnect:
                break
            idle_deadline = time.monotonic() + manager.idle_timeout
            receive_task = asyncio.ensure_future(websocket.receive_text())
            try:
                await _handle_message(websocket, connection, text)
            except WebSocketDisconnect, RuntimeError:
                break
            if connection.closed:
                break
    finally:
        receive_task.cancel()
        await manager.remove(connection)
