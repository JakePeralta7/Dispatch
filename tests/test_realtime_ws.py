"""Realtime WebSocket backend: tickets, origin/setup gates, fan-out, queues.

Integration scenarios drive Starlette's TestClient (whose portal runs the
ASGI app, HTTP middleware included, on its own event-loop thread) from a
worker thread via ``asyncio.to_thread``: seeding happens on the test loop,
everything socket-shaped happens in the portal loop exactly once per app,
so no asyncpg connection is ever shared across loops. Frame waits are
bounded (thread-join timeouts / bounded polls), never sleeps-as-sync.
"""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
import warnings
from contextlib import ExitStack
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocket, WebSocketDisconnect

from app.config import Settings
from app.events import ActivityEvent
from app.main import create_app
from app.realtime.manager import Connection, WsManager
from app.realtime.router import origin_matches
from app.realtime.tickets import TicketStore
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_workspace,
)
from tests.auth_helpers import (
    STRONG_PASSWORD,
    create_real_user,
    seed_setup_completed,
)

ORIGIN = "http://testserver"
FRAME_TIMEOUT_SECONDS = 10.0


async def _seed_env(db_session: AsyncSession, *, setup_completed: bool = True) -> SimpleNamespace:
    owner = await create_real_user(db_session, "rt-owner")
    member = await create_real_user(db_session, "rt-member")
    member2 = await create_real_user(db_session, "rt-member2")
    outsider = await create_real_user(db_session, "rt-outsider")
    if setup_completed:
        await seed_setup_completed(db_session)
    workspace = await create_workspace(db_session, name="RT")
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, member, "member")
    await add_workspace_member(db_session, workspace, member2, "member")
    project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name="RT Project", key_prefix="RT"
    )
    await add_project_member(db_session, project, owner, "owner")
    await add_project_member(db_session, project, member, "member")
    await add_project_member(db_session, project, member2, "member")
    return SimpleNamespace(
        owner=owner,
        member=member,
        member2=member2,
        outsider=outsider,
        workspace=workspace,
        project=project,
    )


# --- sync scenario helpers (run inside the TestClient portal thread) -------


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("dispatch_csrf")
    return {"X-CSRF-Token": token} if token else {}


def _login(client: TestClient, username: str) -> None:
    primed = client.get("/api/v1/auth/csrf")
    assert primed.status_code == 200, primed.text
    response = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": STRONG_PASSWORD},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 200, response.text


def _logout(client: TestClient) -> None:
    response = client.post("/api/v1/auth/logout", headers=_csrf_headers(client))
    assert response.status_code == 204, response.text


def _login_as(client: TestClient, username: str) -> None:
    _logout(client)
    _login(client, username)


def _mint_ticket(client: TestClient) -> str:
    response = client.post("/api/v1/ws/tickets", headers=_csrf_headers(client))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["expires_in"] == 60
    return str(body["ticket"])


def _connect(
    stack: ExitStack,
    client: TestClient,
    ticket: str,
    *,
    origin: str | None = ORIGIN,
) -> Any:
    headers = {"Origin": origin} if origin is not None else {}
    return stack.enter_context(
        client.websocket_connect(f"/api/v1/ws?ticket={ticket}", headers=headers)
    )


def _recv(ws: Any) -> dict[str, Any]:
    """Receive one frame with a bounded wait (daemon thread + join timeout)."""
    box: dict[str, Any] = {}

    def _run() -> None:
        try:
            box["frame"] = ws.receive_json()
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            box["error"] = exc

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(FRAME_TIMEOUT_SECONDS)
    assert not thread.is_alive(), "timed out waiting for a websocket frame"
    if "error" in box:
        raise box["error"]
    frame = box["frame"]
    assert isinstance(frame, dict)
    return frame


def _recv_until_pong(ws: Any) -> list[dict[str, Any]]:
    """Collect frames up to and including pong (bounded by the recv timeout)."""
    frames: list[dict[str, Any]] = []
    for _ in range(10):
        frame = _recv(ws)
        frames.append(frame)
        if frame.get("type") == "pong":
            return frames
    raise AssertionError(f"no pong after 10 frames: {frames!r}")


def _create_task(client: TestClient, project_id: int, title: str) -> dict[str, Any]:
    response = client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": title},
        headers=_csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert isinstance(body, dict)
    return body


def _subscribe(ws: Any, project_id: int) -> dict[str, Any]:
    ws.send_json({"type": "subscribe", "project_id": project_id})
    return _recv(ws)


async def _run_scenario(app: Any, scenario: Any) -> None:
    """Run *scenario(client)* on a worker thread against a fresh TestClient.

    The portal thread must run a Selector loop: asyncpg cannot operate on
    Windows' default Proactor loop (sockets die inside proactor send), and
    the loop policy is process-wide, so setting it here reaches the portal
    thread's new_event_loop too.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        selector_policy = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
        if selector_policy is not None:
            asyncio.set_event_loop_policy(selector_policy())

    def _inner() -> None:
        # Context manager: one persistent portal loop for the whole scenario
        # (and lifespan, which builds the app's engine in that loop).
        # Without it, TestClient spins a fresh portal per request and pooled
        # asyncpg connections leak across loops.
        with TestClient(app) as client:
            scenario(client)

    await asyncio.to_thread(_inner)


# --- unit tests: ticket store + origin matching ----------------------------


def test_ticket_store_hashes_and_spends_once() -> None:
    store = TicketStore()
    ticket = store.mint(42)
    # Only the sha256 is retained, never the plaintext ticket.
    assert ticket not in store._tickets  # noqa: SLF001 - white-box store check
    assert hashlib.sha256(ticket.encode()).hexdigest() in store._tickets  # noqa: SLF001
    assert store.consume(ticket) == 42
    assert store.consume(ticket) is None  # spent
    assert store.consume("never-minted") is None
    assert store.consume("") is None


def test_ticket_store_expired_ticket_rejected() -> None:
    store = TicketStore(ttl_seconds=0)
    ticket = store.mint(7)
    assert store.consume(ticket) is None


def test_origin_matches_normalizes_default_ports() -> None:
    assert origin_matches("testserver", "http://testserver")
    assert origin_matches("example.com:80", "http://example.com")
    assert origin_matches("example.com", "http://example.com:80")
    assert origin_matches("Example.COM:443", "https://example.com")
    # A portless Host takes the Origin scheme's default port.
    assert origin_matches("example.com", "https://example.com")
    assert not origin_matches("example.com:8443", "https://example.com")
    assert not origin_matches("example.com:8080", "http://example.com")
    assert not origin_matches("example.com", "http://evil.example.com")
    assert not origin_matches("example.com", None)
    assert not origin_matches(None, "http://example.com")
    assert not origin_matches("example.com", "")
    assert not origin_matches("example.com", "not a url")


# --- factory wiring ---------------------------------------------------------


async def test_create_app_installs_fresh_bus_and_manager_each_time(
    database_url: str,
) -> None:
    app_a = create_app(Settings(database_url=database_url))
    bus_a = app_a.state.event_bus
    manager_a = app_a.state.ws_manager
    app_b = create_app(Settings(database_url=database_url))
    bus_b = app_b.state.event_bus
    assert bus_b is not bus_a
    assert app_b.state.ws_manager is not manager_a
    # Two app instances in one process never cross-publish: a subscriber on
    # A's bus is untouched by activity published through B's bus.
    seen_a: list[ActivityEvent] = []
    bus_a.subscribe(seen_a.append)
    await bus_b.publish_activity(ActivityEvent(activity_id=1, verb="task.created"))
    assert seen_a == []
    assert app_b.state.ticket_store is not app_a.state.ticket_store


# --- connection gates -------------------------------------------------------


async def test_bad_and_spent_tickets_rejected_4401(app, db_session) -> None:
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        with ExitStack() as stack:
            with pytest.raises(WebSocketDisconnect) as bad:
                _connect(stack, client, "not-a-ticket")
            assert bad.value.code == 4401
            _login(client, "rt-owner")
            # Minting is a normal mutating call: CSRF middleware applies.
            unprotected = client.post("/api/v1/ws/tickets")
            assert unprotected.status_code == 403, unprotected.text
            assert unprotected.json()["code"] == "csrf_invalid"
            ticket = _mint_ticket(client)
            ws = _connect(stack, client, ticket)
            ws.send_json({"type": "ping"})
            assert _recv(ws)["type"] == "pong"
        # The ticket was spent by the connect above.
        with ExitStack() as stack:
            with pytest.raises(WebSocketDisconnect) as spent:
                _connect(stack, client, ticket)
            assert spent.value.code == 4401

    await _run_scenario(app, scenario)
    assert env.project.id > 0


async def test_origin_mismatch_rejected_4403(app, db_session) -> None:
    await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        _login(client, "rt-owner")
        ticket = _mint_ticket(client)
        with ExitStack() as stack:
            with pytest.raises(WebSocketDisconnect) as mismatch:
                _connect(stack, client, ticket, origin="http://evil.example")
            assert mismatch.value.code == 4403

    await _run_scenario(app, scenario)


async def test_setup_incomplete_connect_refused_4403(app, db_session) -> None:
    env = await _seed_env(db_session, setup_completed=False)
    # No instance admin exists and no completion marker is stamped, and the
    # ticket endpoint itself is behind the HTTP setup gate -- so mint the
    # (valid) ticket straight into the store the way a completed instance
    # would have, then prove the socket still refuses to open.
    ticket = app.state.ticket_store.mint(env.owner.id)

    def scenario(client: TestClient) -> None:
        with ExitStack() as stack:
            with pytest.raises(WebSocketDisconnect) as refused:
                _connect(stack, client, ticket)
            assert refused.value.code == 4403

    await _run_scenario(app, scenario)


async def test_disconnect_cleans_up_connection(app, db_session) -> None:
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        _login(client, "rt-owner")
        ticket = _mint_ticket(client)
        with ExitStack() as stack:
            ws = _connect(stack, client, ticket)
            assert _subscribe(ws, env.project.id)["type"] == "subscribed"
            assert app.state.ws_manager.connection_count == 1
        # Bounded poll: the portal processes the close asynchronously.
        deadline = time.monotonic() + FRAME_TIMEOUT_SECONDS
        while app.state.ws_manager.connection_count != 0:
            assert time.monotonic() < deadline, "connection leaked after disconnect"
            client.get("/api/v1/healthz")
            time.sleep(0.01)

    await _run_scenario(app, scenario)


# --- protocol + fan-out ------------------------------------------------------


async def test_ping_pong_and_bad_frames(app, db_session) -> None:
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        _login(client, "rt-owner")
        ticket = _mint_ticket(client)
        with ExitStack() as stack:
            ws = _connect(stack, client, ticket)
            ws.send_json({"type": "ping"})
            assert _recv(ws) == {"type": "pong"}
            ws.send_json({"type": "bogus"})
            frame = _recv(ws)
            assert frame["type"] == "error" and frame["code"] == "invalid_frame"
            ws.send_text("this is not json")
            frame = _recv(ws)
            assert frame["type"] == "error" and frame["code"] == "invalid_frame"
            ws.send_json({"type": "subscribe"})  # missing project_id
            frame = _recv(ws)
            assert frame["type"] == "error" and frame["code"] == "invalid_frame"
            # The connection survives bad frames.
            ws.send_json({"type": "ping"})
            assert _recv(ws) == {"type": "pong"}

    await _run_scenario(app, scenario)
    assert env.project.id > 0


async def test_subscribe_invisible_project_refused_and_no_events(app, db_session) -> None:
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        _login(client, "rt-outsider")
        ticket = _mint_ticket(client)
        with ExitStack() as stack:
            ws = _connect(stack, client, ticket)
            frame = _subscribe(ws, env.project.id)
            assert frame["type"] == "error"
            assert frame["code"] == "not_found"
            # A real mutation in that project must not leak to the outsider.
            _login_as(client, "rt-owner")
            _create_task(client, env.project.id, "Secret-ish task")
            ws.send_json({"type": "ping"})
            frames = _recv_until_pong(ws)
            assert [f for f in frames if f.get("type") == "activity"] == []

    await _run_scenario(app, scenario)


async def test_two_clients_receive_api_mutation_event(app, db_session) -> None:
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        with ExitStack() as stack:
            _login(client, "rt-member")
            ws_a = _connect(stack, client, _mint_ticket(client))
            assert _subscribe(ws_a, env.project.id) == {
                "type": "subscribed",
                "project_id": env.project.id,
            }
            _login(client, "rt-member2")
            ws_b = _connect(stack, client, _mint_ticket(client))
            assert _subscribe(ws_b, env.project.id)["type"] == "subscribed"
            _login(client, "rt-member")
            created = _create_task(client, env.project.id, "Broadcast me")
            for ws in (ws_a, ws_b):
                frame = _recv(ws)
                assert set(frame) == {
                    "type",
                    "project_id",
                    "activity_id",
                    "task_id",
                    "verb",
                    "at",
                }
                assert frame["type"] == "activity"
                assert frame["project_id"] == env.project.id
                assert frame["task_id"] == created["id"]
                assert frame["verb"] == "task.created"
                assert isinstance(frame["activity_id"], int) and frame["activity_id"] > 0
                assert isinstance(frame["at"], str) and frame["at"]

    await _run_scenario(app, scenario)


async def test_unsubscribe_stops_events(app, db_session) -> None:
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        _login(client, "rt-owner")
        ticket = _mint_ticket(client)
        with ExitStack() as stack:
            ws = _connect(stack, client, ticket)
            assert _subscribe(ws, env.project.id)["type"] == "subscribed"
            ws.send_json({"type": "unsubscribe", "project_id": env.project.id})
            assert _recv(ws) == {"type": "unsubscribed", "project_id": env.project.id}
            _create_task(client, env.project.id, "After unsubscribe")
            ws.send_json({"type": "ping"})
            frames = _recv_until_pong(ws)
            assert [f for f in frames if f.get("type") == "activity"] == []

    await _run_scenario(app, scenario)


async def test_revoked_membership_stops_events(app, db_session) -> None:
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        with ExitStack() as stack:
            _login(client, "rt-member")
            ws = _connect(stack, client, _mint_ticket(client))
            assert _subscribe(ws, env.project.id)["type"] == "subscribed"
            _login(client, "rt-owner")
            removed = client.delete(
                f"/api/v1/projects/{env.project.id}/members/{env.member.id}",
                headers=_csrf_headers(client),
            )
            assert removed.status_code == 204, removed.text
            _create_task(client, env.project.id, "After revocation")
            frame = _recv(ws)
            assert frame == {
                "type": "unsubscribed",
                "project_id": env.project.id,
                "reason": "access_revoked",
            }
            _create_task(client, env.project.id, "Second after revocation")
            ws.send_json({"type": "ping"})
            frames = _recv_until_pong(ws)
            assert [f for f in frames if f.get("type") == "activity"] == []

    await _run_scenario(app, scenario)


# --- bounded queue overflow (manager-level, deterministic) -------------------


class _BlockingWebSocket:
    """Fake socket whose sender blocks until the test opens the gate."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.gate = asyncio.Event()
        self.entered = asyncio.Event()

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.entered.set()
        await self.gate.wait()
        self.sent.append(frame)


async def test_queue_overflow_yields_single_resync_required(db_session, session_factory) -> None:
    env = await _seed_env(db_session)
    manager = WsManager(
        session_factory_resolver=lambda: session_factory,
        queue_size=2,
    )
    fake = _BlockingWebSocket()
    connection = manager.new_connection(cast(WebSocket, fake), env.owner.id)
    connection.project_ids.add(env.project.id)
    await manager.register(connection)
    try:

        def event(activity_id: int) -> ActivityEvent:
            return ActivityEvent(
                activity_id=activity_id,
                verb="task.created",
                workspace_id=env.workspace.id,
                project_id=env.project.id,
                task_id=1,
            )

        await manager.publish(event(1))
        # The sender now holds frame 1 inside the blocking send.
        await asyncio.wait_for(fake.entered.wait(), timeout=5)
        for activity_id in (2, 3, 4, 5):
            await manager.publish(event(activity_id))
        fake.gate.set()
        for _ in range(1000):
            if len(fake.sent) >= 3:
                break
            await asyncio.sleep(0)
        else:  # pragma: no cover - bounded wait exhausted
            raise AssertionError(f"expected 3 sent frames, got {fake.sent!r}")
        assert fake.sent[0]["type"] == "activity"
        assert fake.sent[0]["activity_id"] == 1
        assert fake.sent[1] == {
            "type": "resync_required",
            "project_id": env.project.id,
        }
        assert fake.sent[2]["type"] == "activity"
        assert fake.sent[2]["activity_id"] == 5
        assert [f for f in fake.sent if f["type"] == "resync_required"] == [fake.sent[1]]
    finally:
        await manager.remove(connection)


async def test_queue_overflow_resyncs_every_affected_project(db_session, session_factory) -> None:
    """B hints cleared by an A-triggered overflow resync B as well as A."""
    env = await _seed_env(db_session)
    workspace_b = await create_workspace(db_session, name="RTB")
    project_b, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, workspace_b, name="RT B Project", key_prefix="RB"
    )
    await add_project_member(db_session, project_b, env.owner, "owner")
    manager = WsManager(
        session_factory_resolver=lambda: session_factory,
        queue_size=2,
    )
    fake = _BlockingWebSocket()
    connection = manager.new_connection(cast(WebSocket, fake), env.owner.id)
    connection.project_ids.update({env.project.id, project_b.id})
    await manager.register(connection)
    try:

        def event(activity_id: int, project_id: int) -> ActivityEvent:
            return ActivityEvent(
                activity_id=activity_id,
                verb="task.created",
                workspace_id=env.workspace.id,
                project_id=project_id,
                task_id=1,
            )

        await manager.publish(event(1, project_b.id))
        # The sender now holds B's first frame inside the blocking send.
        await asyncio.wait_for(fake.entered.wait(), timeout=5)
        await manager.publish(event(2, project_b.id))  # queue: B2
        await manager.publish(event(3, project_b.id))  # queue full: B2, B3
        # A's event cannot be queued: overflow clears B2/B3 and must
        # resync both the triggering project (A) and the cleared one (B).
        await manager.publish(event(4, env.project.id))
        fake.gate.set()
        for _ in range(1000):
            if len(fake.sent) >= 3:
                break
            await asyncio.sleep(0)
        else:  # pragma: no cover - bounded wait exhausted
            raise AssertionError(f"expected 3 sent frames, got {fake.sent!r}")
        assert fake.sent[0]["type"] == "activity"
        assert fake.sent[0]["activity_id"] == 1
        assert fake.sent[0]["project_id"] == project_b.id
        assert fake.sent[1] == {
            "type": "resync_required",
            "project_id": env.project.id,
        }
        assert fake.sent[2] == {
            "type": "resync_required",
            "project_id": project_b.id,
        }
        resyncs = [f for f in fake.sent if f["type"] == "resync_required"]
        assert sorted(f["project_id"] for f in resyncs) == sorted([env.project.id, project_b.id])
        # Normal delivery resumes after the overflow for either project.
        await manager.publish(event(5, env.project.id))
        for _ in range(1000):
            if len(fake.sent) >= 4:
                break
            await asyncio.sleep(0)
        else:  # pragma: no cover - bounded wait exhausted
            raise AssertionError(f"expected delivery to resume, got {fake.sent!r}")
        assert fake.sent[3]["type"] == "activity"
        assert fake.sent[3]["activity_id"] == 5
        assert fake.sent[3]["project_id"] == env.project.id
    finally:
        await manager.remove(connection)


async def test_overflow_resync_survives_queue_full_of_control_frames() -> None:
    """Resync frames are never the ones dropped to make room on overflow."""
    fake = _BlockingWebSocket()
    fake.gate.set()
    connection = Connection(cast(WebSocket, fake), user_id=1, queue_size=2)
    try:
        assert connection.offer_control({"type": "pong"})
        assert connection.offer_control({"type": "pong"})  # queue full of control
        accepted = connection.offer_activity(
            {"type": "activity", "project_id": 9, "activity_id": 1, "task_id": 1, "verb": "v"}
        )
        assert accepted is False
        connection.start_sender()
        for _ in range(1000):
            if len(fake.sent) >= 2:
                break
            await asyncio.sleep(0)
        else:  # pragma: no cover - bounded wait exhausted
            raise AssertionError(f"expected 2 sent frames, got {fake.sent!r}")
        # The oldest pong made room; the resync frame survived intact.
        assert fake.sent == [
            {"type": "pong"},
            {"type": "resync_required", "project_id": 9},
        ]
    finally:
        await connection.close()


def _expect_disconnect(ws: Any, code: int = 4401) -> None:
    with pytest.raises(WebSocketDisconnect) as dropped:
        _recv(ws)
    assert dropped.value.code == code


async def test_session_revocation_terminates_socket_on_next_publish(app, db_session) -> None:
    """I4: a password change revokes the minting session; the next publish
    must not reach the socket and must terminate it (4401), while a live
    control socket still receives the event."""
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        with ExitStack() as stack:
            _login(client, "rt-member")
            ws_member = _connect(stack, client, _mint_ticket(client))
            assert _subscribe(ws_member, env.project.id)["type"] == "subscribed"

            _login(client, "rt-member2")
            ws_control = _connect(stack, client, _mint_ticket(client))
            assert _subscribe(ws_control, env.project.id)["type"] == "subscribed"

            # A second rt-member session changes the password, revoking
            # every other session -- including the socket's minting one.
            _login(client, "rt-member")
            changed = client.post(
                "/api/v1/auth/change-password",
                json={
                    "current_password": STRONG_PASSWORD,
                    "new_password": "Changed-Password-Value-99!",
                },
                headers=_csrf_headers(client),
            )
            assert changed.status_code == 200, changed.text

            _create_task(client, env.project.id, "After session revocation")

            control_frame = _recv(ws_control)
            assert control_frame["type"] == "activity"
            assert control_frame["verb"] == "task.created"
            _expect_disconnect(ws_member, 4401)

            deadline = time.monotonic() + FRAME_TIMEOUT_SECONDS
            while app.state.ws_manager.connection_count != 1:
                assert time.monotonic() < deadline, "dead socket was not cleaned up"
                client.get("/api/v1/healthz")
                time.sleep(0.01)

    await _run_scenario(app, scenario)


async def test_revoked_token_terminates_socket_on_next_publish(app, db_session) -> None:
    """I4 (token): minting via a bearer token binds that token row; revoking
    it terminates the socket on the next publish (4401)."""
    env = await _seed_env(db_session)

    def scenario(client: TestClient) -> None:
        with ExitStack() as stack:
            _login(client, "rt-member")
            created = client.post(
                "/api/v1/auth/tokens",
                json={"name": "ws-feed", "scopes": ["read", "write"]},
                headers=_csrf_headers(client),
            )
            assert created.status_code == 201, created.text
            token_body = created.json()
            plaintext = str(token_body["token"])
            token_id = int(token_body["id"])

            minted = client.post(
                "/api/v1/ws/tickets", headers={"Authorization": "Bearer " + plaintext}
            )
            assert minted.status_code == 200, minted.text
            ws_token = _connect(stack, client, str(minted.json()["ticket"]))
            assert _subscribe(ws_token, env.project.id)["type"] == "subscribed"

            _login(client, "rt-member2")
            ws_control = _connect(stack, client, _mint_ticket(client))
            assert _subscribe(ws_control, env.project.id)["type"] == "subscribed"

            _login(client, "rt-member")
            revoked = client.delete(
                f"/api/v1/auth/tokens/{token_id}", headers=_csrf_headers(client)
            )
            assert revoked.status_code == 204, revoked.text

            _create_task(client, env.project.id, "After token revocation")

            control_frame = _recv(ws_control)
            assert control_frame["type"] == "activity"
            assert control_frame["verb"] == "task.created"
            _expect_disconnect(ws_token, 4401)

    await _run_scenario(app, scenario)
