"""External sharing (E19): share links, public portal API, guests and IDOR.

Covers the capability-token lifecycle (create/read/revoke/expiry/password),
public payload sanitization and uniform 404s, rate limiting, audit events,
and the guest access matrix (project-scoped only, no workspace admin surface,
comment grant, privilege-escalation rejection).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.models import ProjectMember, SecurityEvent, WorkspaceMember, utcnow
from app.services.sharing import ShareAccessThrottle
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_task,
    create_user,
    create_workspace,
    error_identity,
)

PUBLIC = "/api/v1/public/shares"


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": [{"type": "text", "text": text}]}],
        }
    }


async def _env(db_session):
    owner = await create_user(db_session, "share-owner")
    admin = await create_user(db_session, "share-admin")
    viewer = await create_user(db_session, "share-viewer")
    guest = await create_user(db_session, "share-guest")
    outsider = await create_user(db_session, "share-outsider")
    workspace = await create_workspace(db_session, name="Sharing")
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (viewer, "viewer"),
        (guest, "guest"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project_a, board_a, todo_a, _doing_a, _done_a = await create_seeded_project(
        db_session, workspace, name="Alpha", key_prefix="ALP"
    )
    project_b, board_b, todo_b, _doing_b, _done_b = await create_seeded_project(
        db_session, workspace, name="Beta", key_prefix="BET"
    )
    for user, role in ((owner, "owner"), (guest, "viewer"), (viewer, "viewer")):
        await add_project_member(db_session, project_a, user, role)
    await add_project_member(db_session, project_b, owner, "owner")
    task_a = await create_task(
        db_session, project_a, todo_a, owner, number=1, title="Alpha visible"
    )
    task_b = await create_task(db_session, project_b, todo_b, owner, number=1, title="Beta secret")
    return {
        "owner": owner,
        "admin": admin,
        "viewer": viewer,
        "guest": guest,
        "outsider": outsider,
        "workspace": workspace,
        "project_a": project_a,
        "project_b": project_b,
        "board_a": board_a,
        "board_b": board_b,
        "task_a": task_a,
        "task_b": task_b,
    }


async def _audit_types(db_session) -> set[str]:
    rows = (await db_session.scalars(select(SecurityEvent.event_type))).all()
    return set(rows)


async def _create_link(client, project_id: int, **body) -> dict:
    payload = {"scope": "project", **body}
    response = await client.post(f"/api/v1/projects/{project_id}/share-links", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --- share links -------------------------------------------------------------


async def test_share_link_lifecycle_public_sanitized_read_and_audit(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_link(client, env["project_a"].id, label="Client")
        token = created["token"]
        assert created["public_path"] == f"/share/{token}"
        assert created["has_password"] is False and created["scope"] == "project"

        listed = (await client.get(f"/api/v1/projects/{env['project_a'].id}/share-links")).json()
        assert [item["id"] for item in listed["items"]] == [created["id"]]
        assert "token" not in listed["items"][0]
        assert "token_hash" not in listed["items"][0]
        assert listed["items"][0]["token_prefix"] == token[:12]

        public = await client.get(f"{PUBLIC}/{token}")
        assert public.status_code == 200, public.text
        body = public.json()
        assert body["scope"] == "project"
        assert body["project"] == {
            "name": "Alpha",
            "key": "ALP",
            "description": None,
        }
        assert [task["key"] for task in body["tasks"]] == ["ALP-1"]
        assert body["tasks"][0]["title"] == "Alpha visible"
        # Nothing from the other project, and no private fields.
        assert "Beta secret" not in public.text
        for leaked in ("email", "username", "comment", "attachment", "token"):
            assert leaked not in public.text

        revoked = await client.delete(
            f"/api/v1/projects/{env['project_a'].id}/share-links/{created['id']}"
        )
        assert revoked.status_code == 204
        gone = await client.get(f"{PUBLIC}/{token}")
        unknown = await client.get(f"{PUBLIC}/{'x' * 43}")
        assert gone.status_code == unknown.status_code == 404
        assert error_identity(gone.json()) == error_identity(unknown.json())

    types = await _audit_types(db_session)
    assert {"share.create", "share.view", "share.revoke", "share.denied"} <= types
    detail_rows = (await db_session.scalars(select(SecurityEvent.detail))).all()
    assert all(token not in str(detail) for detail in detail_rows)


async def test_share_scope_is_strictly_single_target(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        board = await _create_link(
            client, env["project_a"].id, scope="board", board_id=env["board_a"].id
        )
        public = await client.get(f"{PUBLIC}/{board['token']}")
        assert public.status_code == 200, public.text
        body = public.json()
        assert body["scope"] == "board"
        assert body["board"] == {"name": "Board"}
        assert {task["key"] for task in body["tasks"]} == {"ALP-1"}
        assert [status["name"] for status in body["statuses"]] == ["Todo", "In Progress", "Done"]

        task = await _create_link(
            client, env["project_a"].id, scope="task", task_id=env["task_a"].id
        )
        task_body = (await client.get(f"{PUBLIC}/{task['token']}")).json()
        assert task_body["scope"] == "task"
        assert task_body["task"]["key"] == "ALP-1"
        assert task_body["tasks"] == []

        # A board/task from another project is rejected, never silently scoped.
        cross = await client.post(
            f"/api/v1/projects/{env['project_a'].id}/share-links",
            json={"scope": "task", "task_id": env["task_b"].id},
        )
        assert cross.status_code == 422
        assert cross.json()["code"] == "invalid_share_target"
        cross_board = await client.post(
            f"/api/v1/projects/{env['project_a'].id}/share-links",
            json={"scope": "board", "board_id": env["board_b"].id},
        )
        assert cross_board.status_code == 422
        both = await client.post(
            f"/api/v1/projects/{env['project_a'].id}/share-links",
            json={"scope": "project", "board_id": env["board_a"].id},
        )
        assert both.status_code == 422


async def test_share_password_expiry_uniform_404_and_audit(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        protected = await _create_link(client, env["project_a"].id, password="open sesame 42")
        token = protected["token"]
        assert (await client.get(f"{PUBLIC}/{token}")).status_code == 401
        assert (await client.get(f"{PUBLIC}/{token}")).json()["code"] == "share_password_required"
        wrong = await client.post(f"{PUBLIC}/{token}/unlock", json={"password": "wrong password"})
        assert wrong.status_code == 403
        assert wrong.json()["code"] == "share_password_invalid"
        ok = await client.post(f"{PUBLIC}/{token}/unlock", json={"password": "open sesame 42"})
        assert ok.status_code == 200, ok.text
        unlocked = await client.get(
            f"{PUBLIC}/{token}", headers={"X-Share-Unlock": ok.json()["unlock_token"]}
        )
        assert unlocked.status_code == 200, unlocked.text
        # A foreign unlock token does not open another link.
        other = await _create_link(client, env["project_a"].id, password="another pass 42")
        denied = await client.get(
            f"{PUBLIC}/{other['token']}", headers={"X-Share-Unlock": ok.json()["unlock_token"]}
        )
        assert denied.status_code == 401

        expired = await _create_link(
            client,
            env["project_a"].id,
            expires_at=(utcnow() - timedelta(minutes=1)).isoformat(),
        )
        expired_read = await client.get(f"{PUBLIC}/{expired['token']}")
        assert expired_read.status_code == 404

        revoked = await _create_link(client, env["project_a"].id)
        await client.delete(f"/api/v1/projects/{env['project_a'].id}/share-links/{revoked['id']}")
        assert (await client.get(f"{PUBLIC}/{revoked['token']}")).status_code == 404

    types = await _audit_types(db_session)
    assert "share.password_failure" in types
    assert "share.expired_access" in types
    details = (await db_session.scalars(select(SecurityEvent.detail))).all()
    assert all("open sesame" not in str(detail) for detail in details)


async def test_share_rate_limits_reads_and_password_attempts(
    authed_client, db_session, app
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        link = await _create_link(client, env["project_a"].id, password="rate limit pass")
        app.state.share_access_throttle = ShareAccessThrottle(limit=2, window_seconds=60.0)
        for _ in range(2):
            assert (await client.get(f"{PUBLIC}/{link['token']}")).status_code == 401
        throttled = await client.get(f"{PUBLIC}/{link['token']}")
        assert throttled.status_code == 429
        assert throttled.json()["code"] == "rate_limited"

        app.state.share_access_throttle = ShareAccessThrottle(limit=2, window_seconds=60.0)
        for _ in range(2):
            assert (
                await client.post(
                    f"{PUBLIC}/{link['token']}/unlock", json={"password": "nope-nope"}
                )
            ).status_code == 403
        blocked = await client.post(
            f"{PUBLIC}/{link['token']}/unlock", json={"password": "rate limit pass"}
        )
        assert blocked.status_code == 429


async def test_share_link_idor_archived_and_deleted_targets(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        link = await _create_link(client, env["project_a"].id)
        token = link["token"]
    async with authed_client(env["outsider"]) as client:
        assert (
            await client.get(f"/api/v1/projects/{env['project_a'].id}/share-links")
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/projects/{env['project_a'].id}/share-links/{link['id']}")
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/projects/{env['project_a'].id}/share-links/{link['id']}")
        ).status_code == 404
    async with authed_client(env["viewer"]) as client:
        assert (
            await client.get(f"/api/v1/projects/{env['project_a'].id}/share-links")
        ).status_code == 200
        assert (
            await client.post(
                f"/api/v1/projects/{env['project_a'].id}/share-links", json={"scope": "project"}
            )
        ).status_code == 403
        assert (
            await client.delete(f"/api/v1/projects/{env['project_a'].id}/share-links/{link['id']}")
        ).status_code == 403
    async with authed_client(env["owner"]) as client:
        assert (await client.get(f"{PUBLIC}/{token}")).status_code == 200
        archived = await client.patch(
            f"/api/v1/projects/{env['project_a'].id}", json={"is_archived": True}
        )
        assert archived.status_code == 200
        assert (await client.get(f"{PUBLIC}/{token}")).status_code == 404
        await client.patch(f"/api/v1/projects/{env['project_a'].id}", json={"is_archived": False})
        task_link = await _create_link(
            client, env["project_a"].id, scope="task", task_id=env["task_a"].id
        )
        assert (await client.delete(f"/api/v1/tasks/{env['task_a'].id}")).status_code == 204
        assert (await client.get(f"{PUBLIC}/{task_link['token']}")).status_code == 404


# --- guests ------------------------------------------------------------------


async def test_guest_is_project_scoped_with_no_workspace_admin_surface(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["guest"]) as client:
        ws = await client.get(f"/api/v1/workspaces/{env['workspace'].id}")
        assert ws.status_code == 200, ws.text
        assert ws.json()["role"] == "guest"

        projects = (await client.get("/api/v1/projects")).json()["items"]
        assert [project["id"] for project in projects] == [env["project_a"].id]
        scoped = (await client.get(f"/api/v1/workspaces/{env['workspace'].id}/projects")).json()
        assert [project["id"] for project in scoped["items"]] == [env["project_a"].id]

        assert (await client.get(f"/api/v1/projects/{env['project_b'].id}")).status_code == 404
        assert (await client.get(f"/api/v1/tasks/{env['task_b'].id}")).status_code == 404
        assert (
            await client.get(f"/api/v1/tasks/{env['task_a'].id}/attachments")
        ).status_code == 200
        assert (await client.get(f"/api/v1/tasks/{env['task_a'].id}/activity")).status_code == 200

        assert (
            await client.get(f"/api/v1/workspaces/{env['workspace'].id}/members")
        ).status_code == 403
        assert (
            await client.get(f"/api/v1/workspaces/{env['workspace'].id}/guests")
        ).status_code == 403
        assert (
            await client.get(f"/api/v1/workspaces/{env['workspace'].id}/dashboards")
        ).status_code == 403
        assert (
            await client.get(f"/api/v1/workspaces/{env['workspace'].id}/custom-fields")
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/projects/{env['project_a'].id}/share-links", json={"scope": "project"}
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/projects/{env['project_a'].id}/members",
                json={"user_id": env["viewer"].id, "role": "viewer"},
            )
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/workspaces/{env['workspace'].id}/projects",
                json={"name": "Sneaky", "key_prefix": "SNK"},
            )
        ).status_code == 403
        assert (await client.get("/api/v1/admin/users")).status_code == 403

        search = await client.get("/api/v1/search", params={"q": "Alpha"})
        assert search.status_code == 200, search.text
        assert {item["project_id"] for item in search.json()["items"]} <= {env["project_a"].id}
        hidden = await client.get("/api/v1/search", params={"q": "Beta"})
        assert hidden.status_code == 200
        assert hidden.json()["items"] == []

    # A guest's project access is capped: an admin may grant comment, never write.
    async with authed_client(env["owner"]) as client:
        escalated = await client.patch(
            f"/api/v1/projects/{env['project_a'].id}/members/{env['guest'].id}",
            json={"role": "member"},
        )
        assert escalated.status_code == 422
        assert escalated.json()["code"] == "guest_role_limited"
        promoted = await client.patch(
            f"/api/v1/projects/{env['project_a'].id}/members/{env['guest'].id}",
            json={"role": "commenter"},
        )
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["role"] == "commenter"

    async with authed_client(env["guest"]) as client:
        commented = await client.post(
            f"/api/v1/tasks/{env['task_a'].id}/comments", json={"body_json": _doc("Question")}
        )
        assert commented.status_code == 201, commented.text
        assert (
            await client.patch(f"/api/v1/tasks/{env['task_a'].id}", json={"title": "hijacked"})
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/projects/{env['project_a'].id}/members/{env['guest'].id}",
                json={"role": "admin"},
            )
        ).status_code == 403

    types = await _audit_types(db_session)
    assert "guest.access_denied" in types


async def test_guest_invite_list_update_grant_revoke(authed_client, db_session) -> None:
    env = await _env(db_session)
    invited = await create_user(db_session, "guest-invitee")
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/guests",
            json={
                "user_id": invited.id,
                "project_grants": [{"project_id": env["project_a"].id, "access": "read"}],
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["user_id"] == invited.id
        assert body["project_grants"][0]["access"] == "read"
        assert body["project_grants"][0]["role"] == "viewer"

        listed = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/guests")
        assert listed.status_code == 200
        assert {item["user_id"] for item in listed.json()["items"]} >= {invited.id}
        detail = await client.get(f"/api/v1/workspaces/{env['workspace'].id}/guests/{invited.id}")
        assert detail.status_code == 200

        granted = await client.put(
            f"/api/v1/workspaces/{env['workspace'].id}/guests/{invited.id}"
            f"/projects/{env['project_a'].id}",
            params={"access": "comment"},
        )
        assert granted.status_code == 200, granted.text
        assert granted.json()["project_grants"][0]["access"] == "comment"

        replaced = await client.patch(
            f"/api/v1/workspaces/{env['workspace'].id}/guests/{invited.id}",
            json={"project_grants": [{"project_id": env["project_b"].id, "access": "read"}]},
        )
        assert replaced.status_code == 200, replaced.text
        assert [grant["project_id"] for grant in replaced.json()["project_grants"]] == [
            env["project_b"].id
        ]

        removed_grant = await client.delete(
            f"/api/v1/workspaces/{env['workspace'].id}/guests/{invited.id}"
            f"/projects/{env['project_b'].id}"
        )
        assert removed_grant.status_code == 204

        revoked = await client.delete(
            f"/api/v1/workspaces/{env['workspace'].id}/guests/{invited.id}"
        )
        assert revoked.status_code == 204
        assert (
            await client.get(f"/api/v1/workspaces/{env['workspace'].id}/guests/{invited.id}")
        ).status_code == 404

        # A normal member cannot be silently re-invited as a guest.
        conflict = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/guests",
            json={"user_id": env["viewer"].id},
        )
        assert conflict.status_code == 409

    assert await db_session.get(WorkspaceMember, (env["workspace"].id, invited.id)) is None
    types = await _audit_types(db_session)
    assert {"guest.invite", "guest.update", "guest.revoke"} <= types


async def test_guest_conversion_caps_project_roles_and_new_projects_stay_hidden(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    contractor = await create_user(db_session, "contractor")
    await add_workspace_member(db_session, env["workspace"], contractor, "viewer")
    await add_project_member(db_session, env["project_a"], contractor, "admin")
    async with authed_client(env["owner"]) as client:
        converted = await client.patch(
            f"/api/v1/workspaces/{env['workspace'].id}/members/{contractor.id}",
            json={"role": "guest"},
        )
        assert converted.status_code == 200, converted.text
        assert converted.json()["role"] == "guest"
        created_project = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/projects",
            json={"name": "Gamma", "key_prefix": "GAM"},
        )
        assert created_project.status_code == 201, created_project.text
    row = await db_session.get(ProjectMember, (env["project_a"].id, contractor.id))
    assert row is not None and row.role == "commenter"
    async with authed_client(contractor) as client:
        scoped = await client.get(f"/api/v1/projects/{env['project_a'].id}")
        assert scoped.status_code == 200
        assert scoped.json()["role"] == "commenter"
        assert (await client.get(f"/api/v1/projects/{env['project_b'].id}")).status_code == 404
        assert (
            await client.get(f"/api/v1/projects/{created_project.json()['id']}")
        ).status_code == 404
