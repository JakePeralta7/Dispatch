"""Idempotent task creation contract: ``Idempotency-Key`` on POST tasks.

Pins the server-side contract the ``dispatch-client`` package and Ampy3 rely
on: without the header behaviour is exactly as before; with it the create is
atomic with its claim row, a same-fingerprint retry replays the stored
response (header ``Idempotency-Replayed: true``, no second task, no second
``task.created`` activity or realtime event), a different fingerprint is a
422, an in-flight claim is a 409, an expired row is treated as new, and the
key is scoped per caller and project with only its SHA-256 stored.

Runs against real PostgreSQL like the rest of the suite (no skips).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.auth.tokens import hash_token
from app.events import ActivityEvent
from app.models import ActivityEvent as ActivityEventRow
from app.models import ApiToken, SetupState, Task, TaskIdempotency, utcnow
from app.retention import purge_expired_idempotency, run_retention_sweep
from app.schemas.custom_fields import CustomFieldValueInput
from app.schemas.tasks import TaskCreate
from app.services.tasks import idempotency as task_idempotency
from app.services.tasks.idempotency import (
    _idempotency_key_hash,
    _idempotency_scope_hash,
    _task_create_fingerprint,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)

KEY = "artist-42-episode-7"
BODY: dict[str, Any] = {"title": "Track the artist", "priority": "high"}


def _path(project) -> str:
    return f"/api/v1/projects/{project.id}/tasks"


def _headers(key: str | None) -> dict[str, str]:
    return {} if key is None else {"Idempotency-Key": key}


async def _env(db_session, *, name: str = "Idem"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, _todo, doing, _done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="IDM"
    )
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "doing": doing,
    }


async def _complete_setup(db_session) -> None:
    state = await db_session.get(SetupState, 1)
    if state is None:
        db_session.add(SetupState(id=1, completed_at=utcnow()))
    elif state.completed_at is None:
        state.completed_at = utcnow()
    await db_session.commit()


async def _token_row(
    db_session,
    user,
    plaintext: str,
    scopes=("read", "write"),
    *,
    revoked: bool = False,
) -> ApiToken:
    row = ApiToken(
        user_id=user.id,
        name="direct",
        token_hash=hash_token(plaintext),
        scopes=list(scopes),
        revoked_at=utcnow() if revoked else None,
    )
    db_session.add(row)
    await db_session.commit()
    return row


def _bearer(plaintext: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {plaintext}"}


def _record_events(app) -> list[ActivityEvent]:
    seen: list[ActivityEvent] = []
    app.state.event_bus.subscribe(seen.append)
    return seen


async def _task_count(db_session, project) -> int:
    return int(
        await db_session.scalar(
            select(func.count()).select_from(Task).where(Task.project_id == project.id)
        )
        or 0
    )


async def _activity_count(db_session, task_id: int) -> int:
    return int(
        await db_session.scalar(
            select(func.count())
            .select_from(ActivityEventRow)
            .where(ActivityEventRow.task_id == task_id)
        )
        or 0
    )


async def _idempotency_rows(db_session) -> list[TaskIdempotency]:
    return list((await db_session.scalars(select(TaskIdempotency))).all())


def _pre_e17_fingerprint(payload: TaskCreate) -> str:
    """The fingerprint a pre-E17 server computed: no ``assignees`` key at all."""
    fields = set(task_idempotency._FINGERPRINT_FIELDS) - {"assignees"}
    canonical = json.dumps(
        payload.model_dump(mode="json", include=fields),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _seed_row(
    db_session,
    *,
    project,
    user,
    key: str,
    fingerprint: str,
    expires_at: datetime,
    response_status: int = 201,
    response_body: dict | None = None,
    task_id: int | None = None,
) -> TaskIdempotency:
    row = TaskIdempotency(
        scope_hash=_idempotency_scope_hash(project.id, user.id),
        key_hash=_idempotency_key_hash(key),
        fingerprint=fingerprint,
        response_status=response_status,
        response_body=response_body if response_body is not None else {},
        task_id=task_id,
        expires_at=expires_at,
        created_at=utcnow(),
    )
    db_session.add(row)
    return row


# --- backward compatibility and the happy path --------------------------------


async def test_create_without_header_is_unchanged(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        response = await client.post(_path(env["project"]), json={"title": "Plain"})
    assert response.status_code == 201, response.text
    assert "Idempotency-Replayed" not in response.headers
    assert await _idempotency_rows(db_session) == []
    assert await _activity_count(db_session, response.json()["id"]) == 1


async def test_first_request_stores_the_claim_and_replay_returns_it(
    authed_client, db_session, app
) -> None:
    env = await _env(db_session)
    seen = _record_events(app)
    async with authed_client(env["owner"]) as client:
        first = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        assert first.status_code == 201, first.text
        assert "Idempotency-Replayed" not in first.headers

        row = (await _idempotency_rows(db_session))[0]
        now = utcnow()
        assert row.scope_hash == _idempotency_scope_hash(env["project"].id, env["owner"].id)
        assert row.key_hash == hashlib.sha256(KEY.encode()).hexdigest()
        assert KEY not in str(row.response_body)
        assert row.response_status == 201
        assert row.task_id == first.json()["id"]
        assert timedelta(days=6, hours=23) < row.expires_at - now < timedelta(days=7, minutes=1)

        replay = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        assert replay.status_code == 201, replay.text
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first.json()

    assert await _task_count(db_session, env["project"]) == 1
    assert await _activity_count(db_session, first.json()["id"]) == 1
    assert len(seen) == 1 and seen[0].verb == "task.created"


async def test_fingerprint_mismatch_is_422_and_discards_the_original(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        assert created.status_code == 201, created.text

        mismatch = await client.post(
            _path(env["project"]),
            json={**BODY, "title": "A different task"},
            headers=_headers(KEY),
        )
        assert mismatch.status_code == 422, mismatch.text
        assert mismatch.json()["code"] == "idempotency_key_reused"
        assert "id" not in mismatch.json()

        # A different creation-affecting field is a different fingerprint too.
        date_mismatch = await client.post(
            _path(env["project"]),
            json={**BODY, "due_date": "2026-12-31"},
            headers=_headers(KEY),
        )
        assert date_mismatch.status_code == 422
        assert date_mismatch.json()["code"] == "idempotency_key_reused"

        # The original outcome is still replayable afterwards.
        replay = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        assert replay.status_code == 201
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json()["id"] == created.json()["id"]

    assert await _task_count(db_session, env["project"]) == 1


# --- concurrency, in-flight claims and expiry ----------------------------------


async def test_concurrent_same_key_creates_exactly_one_task(
    authed_client, db_session, monkeypatch
) -> None:
    """Two simultaneous posts: one creates, the in-flight duplicate gets 409.

    The first request holds its claim row uncommitted between the claim insert
    and task creation (paused here for determinism). The second request on a
    separate database connection must fail fast on the unique index with 409
    ``idempotency_in_progress`` instead of blocking until the winner commits;
    after the winner commits, a retry replays the stored 201 response. Exactly
    one task and one activity row exist.
    """
    env = await _env(db_session)
    original_complete = task_idempotency._complete_idempotent_create
    entered = asyncio.Event()
    release = asyncio.Event()

    async def paused_complete(db, user, project, payload, claimed_id):
        entered.set()
        await release.wait()
        return await original_complete(db, user, project, payload, claimed_id)

    monkeypatch.setattr(task_idempotency, "_complete_idempotent_create", paused_complete)
    async with authed_client(env["owner"]) as client:
        first_task = asyncio.create_task(
            client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        )
        await asyncio.wait_for(entered.wait(), timeout=5)
        try:
            second = await asyncio.wait_for(
                client.post(_path(env["project"]), json=BODY, headers=_headers(KEY)),
                timeout=5,
            )
        finally:
            release.set()
            first = await asyncio.wait_for(first_task, timeout=5)

        retry = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))

    assert first.status_code == 201, first.text
    assert "Idempotency-Replayed" not in first.headers
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "idempotency_in_progress"
    assert retry.status_code == 201, retry.text
    assert retry.headers["Idempotency-Replayed"] == "true"
    assert retry.json()["id"] == first.json()["id"]
    assert await _task_count(db_session, env["project"]) == 1
    assert await _activity_count(db_session, first.json()["id"]) == 1


async def test_in_progress_claim_returns_409(authed_client, db_session) -> None:
    env = await _env(db_session)
    db_session.add(
        _seed_row(
            db_session,
            project=env["project"],
            user=env["owner"],
            key=KEY,
            fingerprint=_task_create_fingerprint(TaskCreate(**BODY)),
            expires_at=utcnow() + timedelta(days=1),
            response_status=0,
            response_body={},
        )
    )
    await db_session.commit()
    async with authed_client(env["owner"]) as client:
        response = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "idempotency_in_progress"
    assert await _task_count(db_session, env["project"]) == 0


async def test_expired_row_is_treated_as_a_new_request(authed_client, db_session) -> None:
    env = await _env(db_session)
    db_session.add(
        _seed_row(
            db_session,
            project=env["project"],
            user=env["owner"],
            key=KEY,
            # Even a different fingerprint is irrelevant once expired.
            fingerprint=_task_create_fingerprint(TaskCreate(title="Old body")),
            expires_at=utcnow() - timedelta(seconds=1),
            response_status=201,
            response_body={"id": 999999, "title": "Stale replay"},
            task_id=999999,
        )
    )
    await db_session.commit()
    async with authed_client(env["owner"]) as client:
        response = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
    assert response.status_code == 201, response.text
    assert "Idempotency-Replayed" not in response.headers
    assert response.json()["id"] != 999999
    rows = await _idempotency_rows(db_session)
    assert len(rows) == 1
    assert rows[0].task_id == response.json()["id"]
    assert rows[0].response_status == 201


# --- malformed keys -----------------------------------------------------------


async def test_malformed_keys_are_400_and_255_chars_is_accepted(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        for bad in ("", "   ", "x" * 256):
            response = await client.post(_path(env["project"]), json=BODY, headers=_headers(bad))
            assert response.status_code == 400, (bad[:10], response.text)
            body = response.json()
            assert body["code"] == "idempotency_key_invalid"
            assert {"code", "detail", "title", "status", "type"} <= set(body)
            assert "message" not in body and "fields" not in body
        assert await _idempotency_rows(db_session) == []

        longest = "y" * 255
        accepted = await client.post(_path(env["project"]), json=BODY, headers=_headers(longest))
        assert accepted.status_code == 201, accepted.text
    assert await _task_count(db_session, env["project"]) == 1


# --- authorization order ------------------------------------------------------


async def test_viewer_is_403_and_non_member_is_404(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["viewer"]) as client:
        viewer = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
    assert viewer.status_code == 403, viewer.text
    async with authed_client(env["outsider"]) as client:
        outsider = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
    assert outsider.status_code == 404, outsider.text
    assert await _idempotency_rows(db_session) == []
    assert await _task_count(db_session, env["project"]) == 0


async def test_revoked_token_is_401_before_any_replay(
    client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    await _complete_setup(db_session)
    token = "dsp-revoked-idempotency-token-00000000"
    row = await _token_row(db_session, env["owner"], token)
    created = await client.post(
        _path(env["project"]), json=BODY, headers={**_bearer(token), **_headers(KEY)}
    )
    assert created.status_code == 201, created.text

    row.revoked_at = utcnow()
    await db_session.commit()
    # A revoked Bearer is not CSRF-exempt, so echo a primed double-submit token.
    await client.get("/api/v1/auth/csrf")
    csrf = client.cookies.get("dispatch_csrf")
    response = await client.post(
        _path(env["project"]),
        json=BODY,
        headers={
            **_bearer(token),
            **_headers(KEY),
            "X-CSRF-Token": csrf or "",
        },
    )
    assert response.status_code == 401, response.text
    assert response.json()["code"] == "unauthorized"
    assert "Idempotency-Replayed" not in response.headers
    assert await _task_count(db_session, env["project"]) == 1


async def test_read_only_token_cannot_create(client, override_get_session, db_session) -> None:
    env = await _env(db_session)
    await _complete_setup(db_session)
    token = "dsp-read-only-idempotency-token-0000000"
    await _token_row(db_session, env["owner"], token, ("read",))
    response = await client.post(
        _path(env["project"]), json=BODY, headers={**_bearer(token), **_headers(KEY)}
    )
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "insufficient_scope"
    assert await _task_count(db_session, env["project"]) == 0
    assert await _idempotency_rows(db_session) == []


async def test_token_rotation_still_replays_for_the_same_user(
    client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    await _complete_setup(db_session)
    first_token = "dsp-rotation-token-a-000000000000000000"
    second_token = "dsp-rotation-token-b-000000000000000000"
    await _token_row(db_session, env["owner"], first_token)
    await _token_row(db_session, env["owner"], second_token)
    first = await client.post(
        _path(env["project"]),
        json=BODY,
        headers={**_bearer(first_token), **_headers(KEY)},
    )
    assert first.status_code == 201, first.text
    replay = await client.post(
        _path(env["project"]),
        json=BODY,
        headers={**_bearer(second_token), **_headers(KEY)},
    )
    assert replay.status_code == 201, replay.text
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json()["id"] == first.json()["id"]
    assert await _task_count(db_session, env["project"]) == 1


# --- isolation ----------------------------------------------------------------


async def test_cross_user_and_cross_project_keys_are_isolated(authed_client, db_session) -> None:
    env = await _env(db_session)
    other_project, _b, _todo, _doing, _done = await create_seeded_project(
        db_session, env["workspace"], name="Other Project", key_prefix="OTH"
    )
    await add_project_member(db_session, other_project, env["owner"], "owner")
    async with authed_client(env["owner"]) as client:
        owner_first = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        owner_other_project = await client.post(
            _path(other_project), json=BODY, headers=_headers(KEY)
        )
        owner_replay = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
    async with authed_client(env["member"]) as client:
        member_same_project = await client.post(
            _path(env["project"]), json=BODY, headers=_headers(KEY)
        )

    assert owner_first.status_code == 201 and "Idempotency-Replayed" not in owner_first.headers
    assert owner_other_project.status_code == 201
    assert "Idempotency-Replayed" not in owner_other_project.headers
    assert owner_other_project.json()["id"] != owner_first.json()["id"]
    assert owner_replay.headers["Idempotency-Replayed"] == "true"
    assert owner_replay.json()["id"] == owner_first.json()["id"]
    assert member_same_project.status_code == 201
    assert "Idempotency-Replayed" not in member_same_project.headers
    assert member_same_project.json()["id"] != owner_first.json()["id"]
    assert len(await _idempotency_rows(db_session)) == 3


# --- failure rollback and post-creation replay --------------------------------


async def test_validation_failure_rolls_back_the_claim(authed_client, db_session) -> None:
    env = await _env(db_session)
    _other_project, _b, other_todo, _doing, _done = await create_seeded_project(
        db_session, env["workspace"], name="Foreign", key_prefix="FOR"
    )
    async with authed_client(env["owner"]) as client:
        rejected = await client.post(
            _path(env["project"]),
            json={**BODY, "status_id": other_todo.id},
            headers=_headers(KEY),
        )
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["code"] == "invalid_status"
        assert await _idempotency_rows(db_session) == []

        # Same key, corrected body: the claim was rolled back with the task.
        corrected = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        assert corrected.status_code == 201, corrected.text
    assert await _task_count(db_session, env["project"]) == 1


async def test_replay_survives_deleting_the_task(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
        assert created.status_code == 201
        assert (await client.delete(f"/api/v1/tasks/{created.json()['id']}")).status_code == 204
        replay = await client.post(_path(env["project"]), json=BODY, headers=_headers(KEY))
    assert replay.status_code == 201
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json()["id"] == created.json()["id"]
    assert await _task_count(db_session, env["project"]) == 1  # still the one soft-deleted row


async def test_reused_key_with_different_assignees_is_422(authed_client, db_session) -> None:
    env = await _env(db_session)
    first_body = {**BODY, "assignees": [env["member"].id]}
    async with authed_client(env["owner"]) as client:
        first = await client.post(_path(env["project"]), json=first_body, headers=_headers(KEY))
        assert first.status_code == 201, first.text
        reused = await client.post(
            _path(env["project"]),
            json={**BODY, "assignees": [env["viewer"].id]},
            headers=_headers(KEY),
        )
    assert reused.status_code == 422, reused.text
    assert reused.json()["code"] == "idempotency_key_reused"
    assert await _task_count(db_session, env["project"]) == 1


async def test_replays_a_legacy_stored_response_without_assignees(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    payload = {**BODY, "assignee_id": env["member"].id}
    async with authed_client(env["owner"]) as client:
        created = await client.post(_path(env["project"]), json=payload, headers=_headers(KEY))
        assert created.status_code == 201, created.text
        legacy_body = dict(created.json())
        legacy_body.pop("assignees")

    # Simulate a row written by the pre-E17 server: its fingerprint was
    # computed without the assignees key, and its body has no assignees[].
    row = (await _idempotency_rows(db_session))[0]
    legacy_fingerprint = _pre_e17_fingerprint(TaskCreate(**payload))
    # The server must compute the same hash for a request without assignees,
    # or this retry is a 422 before the stored body can be replayed.
    assert legacy_fingerprint == _task_create_fingerprint(TaskCreate(**payload))
    row.fingerprint = legacy_fingerprint
    row.response_body = legacy_body
    await db_session.commit()

    async with authed_client(env["owner"]) as client:
        replay = await client.post(_path(env["project"]), json=payload, headers=_headers(KEY))
    assert replay.status_code == 201, replay.text
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json()["assignee_id"] == env["member"].id
    assert [entry["user"]["id"] for entry in replay.json()["assignees"]] == [env["member"].id]
    assert replay.json()["assignees"][0]["is_primary"] is True
    assert await _task_count(db_session, env["project"]) == 1


# --- pure helpers and retention ------------------------------------------------


def test_scope_and_fingerprint_are_deterministic_and_field_sensitive() -> None:
    assert _idempotency_key_hash(KEY) == hashlib.sha256(KEY.encode()).hexdigest()
    assert _idempotency_scope_hash(1, 2) != _idempotency_scope_hash(1, 3)
    assert _idempotency_scope_hash(1, 2) != _idempotency_scope_hash(2, 2)

    base = _task_create_fingerprint(TaskCreate(title="Same"))
    assert base == _task_create_fingerprint(TaskCreate(title="Same", priority="none"))
    assert base != _task_create_fingerprint(TaskCreate(title="Different"))
    assert base != _task_create_fingerprint(
        TaskCreate(title="Same", custom_fields={"a": 1, "b": 2})
    )
    assert _task_create_fingerprint(
        TaskCreate(title="Same", custom_fields={"a": 1, "b": 2})
    ) == _task_create_fingerprint(TaskCreate(title="Same", custom_fields={"b": 2, "a": 1}))
    assert base != _task_create_fingerprint(
        TaskCreate(
            title="Same",
            custom_field_values=[CustomFieldValueInput(field_id=1, value="a")],
        )
    )
    # assignees[] is canonicalised as a set but is part of the fingerprint,
    # and assignee_id (the primary) stays a distinct input.
    assert base != _task_create_fingerprint(TaskCreate(title="Same", assignees=[1]))
    assert _task_create_fingerprint(
        TaskCreate(title="Same", assignees=[1, 2])
    ) == _task_create_fingerprint(TaskCreate(title="Same", assignees=[2, 1]))
    assert _task_create_fingerprint(
        TaskCreate(title="Same", assignees=[1, 2])
    ) != _task_create_fingerprint(TaskCreate(title="Same", assignees=[1, 2], assignee_id=2))
    # Absent assignees is omitted from the canonical payload so pre-E17
    # fingerprints stay stable; an explicitly provided (even empty) list is a
    # distinct input.
    assert base == _pre_e17_fingerprint(TaskCreate(title="Same"))
    assert _task_create_fingerprint(TaskCreate(title="Same", assignees=[])) != base


async def test_retention_purges_only_expired_idempotency_rows(session_factory, db_session) -> None:
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    expired = TaskIdempotency(
        scope_hash="a" * 64,
        key_hash="b" * 64,
        fingerprint="c" * 64,
        response_status=201,
        response_body={},
        task_id=None,
        expires_at=now - timedelta(days=1),
        created_at=now - timedelta(days=8),
    )
    live = TaskIdempotency(
        scope_hash="d" * 64,
        key_hash="e" * 64,
        fingerprint="f" * 64,
        response_status=201,
        response_body={},
        task_id=None,
        expires_at=now + timedelta(days=1),
        created_at=now - timedelta(days=6),
    )
    db_session.add_all([expired, live])
    await db_session.commit()

    deleted = await purge_expired_idempotency(db_session, now=now, batch_size=10, max_per_run=10)
    assert deleted == 1
    remaining = await _idempotency_rows(db_session)
    assert [row.id for row in remaining] == [live.id]

    # The periodic sweep drains expired rows too, with the shared bounds.
    db_session.add(
        TaskIdempotency(
            scope_hash="1" * 64,
            key_hash="2" * 64,
            fingerprint="3" * 64,
            response_status=201,
            response_body={},
            task_id=None,
            expires_at=now - timedelta(hours=1),
            created_at=now - timedelta(days=7),
        )
    )
    await db_session.commit()
    result = await run_retention_sweep(session_factory, batch_size=10, max_per_run=10, now=now)
    assert result.idempotency_deleted == 1
    assert [row.id for row in await _idempotency_rows(db_session)] == [live.id]
