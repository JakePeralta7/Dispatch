"""Task 12: API token lifecycle/scope rules, project export, codegen freshness."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.auth.tokens import hash_token
from app.models import ApiToken, Attachment, SetupState, Task, utcnow
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_status,
    create_user,
    create_workspace,
    error_fields,
)
from tests.api_helpers import create_task as create_task_row

ROOT = Path(__file__).resolve().parents[1]


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": [{"type": "text", "text": text}]}],
        }
    }


async def _env(db_session, *, name: str = "Tokens"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="TOK"
    )
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    # The real (non-overridden) auth chain needs completed setup.
    state = await db_session.get(SetupState, 1)
    if state is None:
        db_session.add(SetupState(id=1, completed_at=utcnow()))
    elif state.completed_at is None:
        state.completed_at = utcnow()
    await db_session.commit()
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _token_row(db_session, user, plaintext: str, scopes=("read",), **fields) -> ApiToken:
    row = ApiToken(
        user_id=user.id,
        name=fields.pop("name", "direct"),
        token_hash=hash_token(plaintext),
        scopes=list(scopes),
        **fields,
    )
    db_session.add(row)
    await db_session.commit()
    return row


def _bearer(plaintext: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {plaintext}"}


# --- token lifecycle -----------------------------------------------------------


async def test_token_create_once_list_and_bearer_write_happy_path(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as session_client:
        created = await session_client.post(
            "/api/v1/auth/tokens", json={"name": "ci", "scopes": ["write", "write", "read"]}
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["scopes"] == ["read", "write"]  # validated, deduped, ordered
        plaintext = body["token"]
        assert plaintext.startswith("dsp_")
        stored = await db_session.get(ApiToken, body["id"])
        assert stored.token_hash == hash_token(plaintext)
        assert plaintext not in stored.token_hash

        listed = await session_client.get("/api/v1/auth/tokens")
        assert listed.status_code == 200, listed.text
        assert plaintext not in listed.text
        assert "token" not in listed.json()["items"][0]

    me = await client.get("/api/v1/auth/me", headers=_bearer(plaintext))
    assert me.status_code == 200, me.text
    assert me.json()["username"] == env["owner"].username

    # Write-scope Bearer call with no CSRF header at all: the validated
    # token is the narrow exemption, so this succeeds.
    made = await client.post(
        f"/api/v1/projects/{env['project'].id}/tasks",
        json={"title": "Made by token"},
        headers=_bearer(plaintext),
    )
    assert made.status_code == 201, made.text


async def test_read_scope_token_cannot_write(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    await _token_row(db_session, env["owner"], "dsp-read-only-token-0000000000000000", ("read",))
    headers = _bearer("dsp-read-only-token-0000000000000000")
    read = await client.get("/api/v1/auth/me", headers=headers)
    assert read.status_code == 200, read.text
    write = await client.post(
        f"/api/v1/projects/{env['project'].id}/tasks",
        json={"title": "Nope"},
        headers=headers,
    )
    assert write.status_code == 403, write.text
    assert write.json()["code"] == "insufficient_scope"


async def test_token_caller_cannot_change_password(
    authed_client, client, override_get_session, db_session
) -> None:
    """M1: change-password is session-only; bearer tokens get 403."""
    env = await _env(db_session, name="PwChange")
    await _token_row(
        db_session, env["owner"], "dsp-pw-change-token-00000000000000000", ("read", "write")
    )
    headers = _bearer("dsp-pw-change-token-00000000000000000")
    payload = {"current_password": "whatever-current-1", "new_password": "brand-new-value-99!"}
    response = await client.post("/api/v1/auth/change-password", json=payload, headers=headers)
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "scope_forbidden"

    # Control: the same payload from the session caller passes the gate and
    # fails only at credential verification (seeded hash is not real).
    async with authed_client(env["owner"]) as session_client:
        control = await session_client.post("/api/v1/auth/change-password", json=payload)
        assert control.status_code == 401, control.text


async def test_invalid_expired_and_revoked_tokens(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    expired_pt = "dsp-expired-token-00000000000000000000"
    await _token_row(
        db_session,
        env["owner"],
        expired_pt,
        ("read", "write"),
        expires_at=utcnow() - timedelta(hours=1),
    )
    revoked_pt = "dsp-revoked-token-00000000000000000000"
    revoked = await _token_row(db_session, env["owner"], revoked_pt, ("read",))
    async with authed_client(env["owner"]) as session_client:
        gone = await session_client.delete(f"/api/v1/auth/tokens/{revoked.id}")
        assert gone.status_code == 204, gone.text
        # Revoking again under the same owner stays a no-error 204.
        assert (await session_client.delete(f"/api/v1/auth/tokens/{revoked.id}")).status_code == 204
        # Fix round 1: the read model exposes revoked_at so revoked rows
        # are distinguishable from live ones in listings.
        listed = await session_client.get("/api/v1/auth/tokens")
        by_id = {row["id"]: row for row in listed.json()["items"]}
        assert by_id[revoked.id]["revoked_at"] is not None
        live = await _token_row(
            db_session, env["owner"], "dsp-live-token-000000000000000000000", ("read",)
        )
        listed = await session_client.get("/api/v1/auth/tokens")
        by_id = {row["id"]: row for row in listed.json()["items"]}
        assert by_id[live.id]["revoked_at"] is None

    for plaintext in ("dsp-never-issued-0000000000000000", expired_pt, revoked_pt):
        read = await client.get("/api/v1/auth/me", headers=_bearer(plaintext))
        assert read.status_code == 401, (plaintext, read.text)
        assert read.json()["code"] == "unauthorized"
        # An invalid Bearer is NOT CSRF-exempt: the mutation dies at the
        # CSRF gate (403 csrf_invalid), never reaching auth success.
        write = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Nope"},
            headers=_bearer(plaintext),
        )
        assert write.status_code == 403, (plaintext, write.text)
        assert write.json()["code"] == "csrf_invalid"


async def test_token_forbidden_prefixes_and_never_exempt_paths(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    plaintext = "dsp-write-token-0000000000000000000000"
    await _token_row(db_session, env["owner"], plaintext, ("read", "write"))
    headers = _bearer(plaintext)

    admin = await client.get("/api/v1/admin/users", headers=headers)
    assert admin.status_code == 403, admin.text
    assert admin.json()["code"] == "scope_forbidden"

    tokens = await client.get("/api/v1/auth/tokens", headers=headers)
    assert tokens.status_code == 403, tokens.text
    assert tokens.json()["code"] == "scope_forbidden"

    mint = await client.post("/api/v1/auth/tokens", json={"name": "x"}, headers=headers)
    assert mint.status_code == 403, mint.text
    assert mint.json()["code"] == "scope_forbidden"

    setup = await client.get("/api/v1/setup/status", headers=headers)
    assert setup.status_code == 403, setup.text
    assert setup.json()["code"] == "scope_forbidden"

    # Login and bootstrap are never CSRF-exempt, even with a valid token.
    login = await client.post(
        "/api/v1/auth/login",
        json={"username": "whoever", "password": "whatever"},
        headers=headers,
    )
    assert login.status_code == 403, login.text
    assert login.json()["code"] == "csrf_invalid"
    bootstrap = await client.post(
        "/api/v1/setup/bootstrap",
        json={
            "setup_token": "x",
            "username": "new-admin",
            "display_name": "New Admin",
            "password": "a-very-long-password",
        },
        headers=_bearer("dsp-never-issued-0000000000000000"),
    )
    assert bootstrap.status_code == 403, bootstrap.text
    assert bootstrap.json()["code"] == "csrf_invalid"


async def test_token_last_used_throttled_to_once_a_minute(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session)
    plaintext = "dsp-throttle-token-0000000000000000000"
    row = await _token_row(db_session, env["owner"], plaintext, ("read",))
    headers = _bearer(plaintext)
    first = await client.get("/api/v1/auth/me", headers=headers)
    assert first.status_code == 200, first.text
    await db_session.refresh(row)
    stamped = row.last_used_at
    assert stamped is not None
    second = await client.get("/api/v1/auth/me", headers=headers)
    assert second.status_code == 200, second.text
    await db_session.refresh(row)
    assert row.last_used_at == stamped  # within the minute: no rewrite
    row.last_used_at = utcnow() - timedelta(minutes=5)
    await db_session.commit()
    third = await client.get("/api/v1/auth/me", headers=headers)
    assert third.status_code == 200, third.text
    await db_session.refresh(row)
    assert row.last_used_at is not None and row.last_used_at > stamped


async def test_token_create_scope_validation_and_cross_user_revoke(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as alice:
        bad = await alice.post("/api/v1/auth/tokens", json={"name": "x", "scopes": ["admin"]})
        assert bad.status_code == 422, bad.text
        created = await alice.post("/api/v1/auth/tokens", json={"name": "alice-token"})
        assert created.status_code == 201, created.text
        assert created.json()["scopes"] == ["read"]  # default scope
        alice_token_id = created.json()["id"]
    async with authed_client(env["member"]) as bob:
        assert (await bob.delete(f"/api/v1/auth/tokens/{alice_token_id}")).status_code == 404
        assert (await bob.get("/api/v1/auth/tokens")).json()["items"] == []


# --- export --------------------------------------------------------------------


async def _export_env(authed_client, db_session):
    env = await _env(db_session, name="Export")
    owner, member = env["owner"], env["member"]
    async with authed_client(owner) as client:
        parent_resp = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={
                "title": "Parent task",
                "description_json": _doc("parent body"),
                "assignee_id": member.id,
            },
        )
        assert parent_resp.status_code == 201, parent_resp.text
        parent = parent_resp.json()
        sub_resp = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Child task", "parent_task_id": parent["id"]},
        )
        assert sub_resp.status_code == 201, sub_resp.text
        child = sub_resp.json()
        tag_resp = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/tags", json={"name": "export-tag"}
        )
        assert tag_resp.status_code == 201, tag_resp.text
        tag_id = tag_resp.json()["id"]
        assert (await client.put(f"/api/v1/tasks/{parent['id']}/tags/{tag_id}")).status_code == 204
        watched = await client.put(f"/api/v1/tasks/{parent['id']}/watchers/{member.id}")
        assert watched.status_code == 204, watched.text
        comment_resp = await client.post(
            f"/api/v1/tasks/{parent['id']}/comments", json={"body_json": _doc("exported comment")}
        )
        assert comment_resp.status_code == 201, comment_resp.text
        dead_comment = await client.post(
            f"/api/v1/tasks/{parent['id']}/comments", json={"body_json": _doc("deleted comment")}
        )
        assert dead_comment.status_code == 201, dead_comment.text
        assert (
            await client.delete(f"/api/v1/comments/{dead_comment.json()['id']}")
        ).status_code == 204
    # Direct rows: a soft-deleted task, a deleted parent with a live child,
    # and attachment metadata carrying a storage key that must never leak.
    dead = await create_task_row(
        db_session,
        env["project"],
        env["todo"],
        owner,
        number=90,
        title="Deleted task",
        deleted=True,
    )
    await create_task_row(
        db_session, env["project"], env["todo"], owner, number=91, title="Orphan child"
    )
    orphan_parent = await create_task_row(
        db_session,
        env["project"],
        env["todo"],
        owner,
        number=92,
        title="Deleted parent",
        deleted=True,
    )
    orphan = await db_session.get(Task, 91) or None
    _ = orphan
    child_row = await db_session.scalar(select(Task).where(Task.task_number == 91))
    assert child_row is not None
    child_row.parent_task_id = orphan_parent.id
    attachment = Attachment(
        task_id=parent["id"],
        uploaded_by=owner.id,
        filename="notes.txt",
        content_type="text/plain",
        size_bytes=12,
        sha256="a" * 64,
        storage_key="secret/uploads/notes.txt",
    )
    db_session.add(attachment)
    await db_session.commit()
    return env, parent, child, dead


async def test_export_json_shape_excludes_deleted_and_storage_keys(
    authed_client, db_session
) -> None:
    env, parent, child, dead = await _export_env(authed_client, db_session)
    async with authed_client(env["member"]) as client:
        response = await client.get(
            f"/api/v1/projects/{env['project'].id}/export", params={"format": "json"}
        )
        assert response.status_code == 200, response.text
        assert "secret/uploads" not in response.text
        assert "storage_key" not in response.text
        body = response.json()
        assert body["project"]["id"] == env["project"].id
        assert {status["name"] for status in body["statuses"]} == {"Todo", "In Progress", "Done"}
        assert len(body["boards"]) == 1
        titles = {task["title"] for task in body["tasks"]}
        assert {"Parent task", "Child task"} <= titles
        assert "Deleted task" not in titles
        assert "Deleted parent" not in titles
        assert "Orphan child" not in titles
        exported_parent = next(task for task in body["tasks"] if task["id"] == parent["id"])
        assert exported_parent["description_json"] is not None
        assert exported_parent["attachment_count"] == 1
        assert exported_parent["attachments"][0]["download_available"] is False
        assert exported_parent["attachments"][0]["filename"] == "notes.txt"
        assert [tag["name"] for tag in exported_parent["tags"]] == ["export-tag"]
        assert exported_parent["watcher_ids"] == [env["member"].id]
        exported_child = next(task for task in body["tasks"] if task["id"] == child["id"])
        assert exported_child["parent_task_id"] == parent["id"]
        comment_texts = {comment["body_text"] for comment in body["comments"]}
        assert comment_texts == {"exported comment"}
        assert body["comments"][0]["body_json"] is not None
        _ = dead


async def test_export_csv_shape_bom_and_deleted_exclusion(authed_client, db_session) -> None:
    env, parent, child, _dead = await _export_env(authed_client, db_session)
    async with authed_client(env["owner"]) as client:
        response = await client.get(
            f"/api/v1/projects/{env['project'].id}/export", params={"format": "csv"}
        )
        assert response.status_code == 200, response.text
        text = response.content.decode("utf-8")
        assert text.startswith("\ufeff")
        rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
        assert rows and rows[0].keys() == {
            "key",
            "title",
            "status",
            "priority",
            "assignee",
            "due",
            "created",
            "updated",
            "parent_key",
            "assignee_username",
            "approval_state",
            "approval_approvers",
        }
        by_title = {row["title"]: row for row in rows}
        assert by_title["Child task"]["parent_key"] == parent["key"]
        assert by_title["Parent task"]["status"] == "Todo"
        # The display name stays in assignee; the stable username is appended
        # so a re-import can identify the user when the two differ.
        assert by_title["Parent task"]["assignee_username"] == env["member"].username
        assert by_title["Child task"]["assignee_username"] == ""
        assert "Deleted task" not in by_title


async def test_export_authorization_and_format_validation(authed_client, db_session) -> None:
    env, _parent, _child, _dead = await _export_env(authed_client, db_session)
    async with authed_client(env["viewer"]) as viewer_client:
        response = await viewer_client.get(f"/api/v1/projects/{env['project'].id}/export")
        assert response.status_code == 403, response.text  # member+ only
    async with authed_client(env["outsider"]) as outsider_client:
        response = await outsider_client.get(f"/api/v1/projects/{env['project'].id}/export")
        assert response.status_code == 404, response.text  # invisible first
    async with authed_client(env["owner"]) as owner_client:
        bad = await owner_client.get(
            f"/api/v1/projects/{env['project'].id}/export", params={"format": "xml"}
        )
        assert bad.status_code == 422, bad.text


async def test_export_csv_neutralises_formula_injection(authed_client, db_session) -> None:
    """Fix round 1 (OWASP CSV injection): any cell whose first non-
    whitespace character is one of = + - @ | % is prefixed with a single
    quote when written, so spreadsheet apps cannot execute it; ordinary
    cells pass through unchanged with BOM/headers intact."""
    env = await _env(db_session, name="Csvguard")
    owner = env["owner"]
    hostile_status = await create_status(
        db_session, env["project"], name="=status-formula", category="todo"
    )
    hostile_assignee = await create_user(
        db_session, "hostile-assignee", display_name="\t@SUM(A1:A9)"
    )
    titles = {
        61: '=HYPERLINK("http://evil.example","click")',
        62: "  =2+5",
        63: "\t@SUM(A1:A9)",
        64: "+cmd|' /C calc'!A0",
        65: "-2+3+cmd|' /C calc'!A0",
        66: "Plain ordinary title",
    }
    for number, title in titles.items():
        row = await create_task_row(
            db_session, env["project"], hostile_status, owner, number=number, title=title
        )
        row.assignee_id = hostile_assignee.id
        await db_session.commit()
    async with authed_client(owner) as client:
        response = await client.get(
            f"/api/v1/projects/{env['project'].id}/export", params={"format": "csv"}
        )
        assert response.status_code == 200, response.text
        text = response.content.decode("utf-8")
        assert text.startswith("\ufeff")
        rows = {row["key"]: row for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff")))}
        expected_titles = {
            "TOK-61": "'" + titles[61],
            "TOK-62": "'" + titles[62],
            "TOK-63": "'" + titles[63],
            "TOK-64": "'" + titles[64],
            "TOK-65": "'" + titles[65],
            "TOK-66": titles[66],
        }
        for key, expected_title in expected_titles.items():
            assert rows[key]["title"] == expected_title, key
            assert rows[key]["status"] == "'=status-formula", key
            assert rows[key]["assignee"] == "'\t@SUM(A1:A9)", key
        assert rows["TOK-66"]["priority"] == "none"


# --- D9 rotation reminders (Task 22b): reminder-only, auth unchanged ---------


async def test_aged_due_token_still_authenticates_and_lists_due(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session, name="Aged")
    plaintext = "dsp-aged-due-token-000000000000000000"
    row = await _token_row(
        db_session,
        env["owner"],
        plaintext,
        ("read",),
        created_at=utcnow() - timedelta(days=365),
    )
    me = await client.get("/api/v1/auth/me", headers=_bearer(plaintext))
    assert me.status_code == 200, me.text  # due for rotation, still valid
    async with authed_client(env["owner"]) as session_client:
        listed = await session_client.get("/api/v1/auth/tokens")
        assert listed.status_code == 200, listed.text
        by_id = {item["id"]: item for item in listed.json()["items"]}
        assert by_id[row.id]["rotation_due"] is True
        assert by_id[row.id]["rotation_reasons"] == ["age_exceeded"]
        assert by_id[row.id]["age_days"] >= 365
        assert by_id[row.id]["days_until_expiry"] is None


async def test_expiring_soon_token_still_authenticates_and_lists_due(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session, name="Expiring")
    plaintext = "dsp-expiring-soon-token-00000000000"
    row = await _token_row(
        db_session,
        env["owner"],
        plaintext,
        ("read",),
        expires_at=utcnow() + timedelta(days=10, hours=1),
    )
    me = await client.get("/api/v1/auth/me", headers=_bearer(plaintext))
    assert me.status_code == 200, me.text  # inside 30d window, still valid
    async with authed_client(env["owner"]) as session_client:
        listed = await session_client.get("/api/v1/auth/tokens")
        by_id = {item["id"]: item for item in listed.json()["items"]}
        assert by_id[row.id]["rotation_due"] is True
        assert by_id[row.id]["rotation_reasons"] == ["expiring_soon"]
        assert by_id[row.id]["days_until_expiry"] == 10


async def test_expired_token_rejected_while_reminder_flags_expired(
    authed_client, client, override_get_session, db_session
) -> None:
    env = await _env(db_session, name="ExpiredFlag")
    plaintext = "dsp-expired-flag-token-00000000000"
    row = await _token_row(
        db_session,
        env["owner"],
        plaintext,
        ("read",),
        created_at=utcnow() - timedelta(days=10),
        expires_at=utcnow() - timedelta(hours=5),
    )
    # The reminder is informational only: validity is unchanged (401).
    me = await client.get("/api/v1/auth/me", headers=_bearer(plaintext))
    assert me.status_code == 401, me.text
    assert me.json()["code"] == "unauthorized"
    async with authed_client(env["owner"]) as session_client:
        listed = await session_client.get("/api/v1/auth/tokens")
        by_id = {item["id"]: item for item in listed.json()["items"]}
        assert by_id[row.id]["rotation_due"] is True
        assert by_id[row.id]["rotation_reasons"] == ["expired"]
        assert by_id[row.id]["days_until_expiry"] == -1


async def test_create_with_expires_at_round_trips_and_reminds(
    authed_client, override_get_session, db_session
) -> None:
    env = await _env(db_session, name="CreateExpiry")
    expires_at = utcnow() + timedelta(days=10, hours=1)
    async with authed_client(env["owner"]) as session_client:
        created = await session_client.post(
            "/api/v1/auth/tokens",
            json={"name": "expiring", "expires_at": expires_at.isoformat()},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["expires_at"] is not None
        assert body["days_until_expiry"] == 10
        assert body["rotation_due"] is True
        assert body["rotation_reasons"] == ["expiring_soon"]
        stored = await db_session.get(ApiToken, body["id"])
        assert stored is not None and stored.expires_at is not None
        # Omitting expiry keeps the pre-D9 shape valid: never expires.
        plain = await session_client.post("/api/v1/auth/tokens", json={"name": "forever"})
        assert plain.status_code == 201, plain.text
        plain_body = plain.json()
        assert plain_body["expires_at"] is None
        assert plain_body["days_until_expiry"] is None
        assert plain_body["rotation_due"] is False
        assert plain_body["age_days"] == 0


async def test_create_expires_at_validation(
    authed_client, override_get_session, db_session
) -> None:
    """Fix round 1: expires_at must be timezone-aware and in the future.

    Past/exactly-now/naive values are 422 (no born-expired tokens, no
    guessed instants); a valid future aware expiry round-trips by
    instant; omitted/None keeps the never-expires behavior.
    """
    env = await _env(db_session, name="ExpiryValidation")
    async with authed_client(env["owner"]) as session_client:
        past = await session_client.post(
            "/api/v1/auth/tokens",
            json={"name": "past", "expires_at": (utcnow() - timedelta(hours=1)).isoformat()},
        )
        assert past.status_code == 422, past.text
        assert past.json()["code"] == "validation_error"
        assert "expires_at" in error_fields(past.json())

        at_now = await session_client.post(
            "/api/v1/auth/tokens",
            json={"name": "now", "expires_at": utcnow().isoformat()},
        )
        assert at_now.status_code == 422, at_now.text
        assert "expires_at" in error_fields(at_now.json())

        naive = await session_client.post(
            "/api/v1/auth/tokens",
            json={
                "name": "naive",
                "expires_at": (utcnow() + timedelta(days=10)).replace(tzinfo=None).isoformat(),
            },
        )
        assert naive.status_code == 422, naive.text
        assert "expires_at" in error_fields(naive.json())

        # Valid future aware expiry (non-UTC offset): stored instant
        # equals the submitted instant.
        submitted = (utcnow() + timedelta(days=10, hours=1)).astimezone(
            timezone(timedelta(hours=2))
        )
        created = await session_client.post(
            "/api/v1/auth/tokens",
            json={"name": "future", "expires_at": submitted.isoformat()},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert datetime.fromisoformat(body["expires_at"]) == submitted
        stored = await db_session.get(ApiToken, body["id"])
        assert stored is not None and stored.expires_at == submitted

        # Nothing invalid was persisted: only the valid token exists.
        listed = await session_client.get("/api/v1/auth/tokens")
        assert [item["name"] for item in listed.json()["items"]] == ["future"]

        explicit_none = await session_client.post(
            "/api/v1/auth/tokens", json={"name": "forever", "expires_at": None}
        )
        assert explicit_none.status_code == 201, explicit_none.text
        assert explicit_none.json()["expires_at"] is None
        assert explicit_none.json()["days_until_expiry"] is None
        assert explicit_none.json()["rotation_due"] is False


async def test_rotation_by_recreate_resets_reminder_basis(
    authed_client, override_get_session, db_session
) -> None:
    """Dispatch rotation is create-new + revoke-old (no in-place rotate):
    the new row's created_at resets the reminder clock to zero."""
    env = await _env(db_session, name="RotateRecreate")
    old = await _token_row(
        db_session,
        env["owner"],
        "dsp-rotate-old-token-0000000000000",
        ("read",),
        created_at=utcnow() - timedelta(days=120),
    )
    async with authed_client(env["owner"]) as session_client:
        listed = await session_client.get("/api/v1/auth/tokens")
        by_id = {item["id"]: item for item in listed.json()["items"]}
        assert by_id[old.id]["rotation_due"] is True
        assert by_id[old.id]["age_days"] >= 120
        # Rotate the Dispatch way: mint a fresh token, revoke the old one.
        created = await session_client.post("/api/v1/auth/tokens", json={"name": "rotated"})
        assert created.status_code == 201, created.text
        new_body = created.json()
        assert new_body["age_days"] == 0
        assert new_body["rotation_due"] is False
        assert new_body["rotation_reasons"] == []
        assert new_body["id"] != old.id
        revoked = await session_client.delete(f"/api/v1/auth/tokens/{old.id}")
        assert revoked.status_code == 204, revoked.text
        listed = await session_client.get("/api/v1/auth/tokens")
        by_id = {item["id"]: item for item in listed.json()["items"]}
        assert by_id[new_body["id"]]["rotation_due"] is False
        assert by_id[new_body["id"]]["age_days"] == 0
