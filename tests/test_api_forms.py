"""Forms/intake APIs: builder, public capability routes, mapping and authz."""

from __future__ import annotations

import json

from sqlalchemy import select, text

from app.models import Notification
from app.services.forms import FormSubmissionThrottle, sha256_hex
from app.services.webhooks import event_type_for_verb
from app.vocabularies import WEBHOOK_EVENT_TYPES
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)

TITLE = "Bug report"
DESCRIPTION = "What happened?"


async def _env(db_session):
    owner = await create_user(db_session, "forms-owner")
    member = await create_user(db_session, "forms-member")
    viewer = await create_user(db_session, "forms-viewer")
    outsider = await create_user(db_session, "forms-outsider")
    workspace = await create_workspace(db_session, name="Intake")
    for user, role in ((owner, "admin"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name="Requests", key_prefix="REQ"
    )
    for user, role in ((owner, "admin"), (member, "member"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
    }


async def _create_field(client, workspace_id: int, project_id: int) -> dict:
    response = await client.post(
        f"/api/v1/workspaces/{workspace_id}/custom-fields",
        json={
            "name": "Severity",
            "field_type": "single_select",
            "options": [
                {"id": "low", "label": "Low"},
                {"id": "high", "label": "High"},
            ],
        },
    )
    assert response.status_code == 201, response.text
    field = response.json()
    enabled = await client.post(
        f"/api/v1/projects/{project_id}/custom-fields",
        json={"field_id": field["id"]},
    )
    assert enabled.status_code == 201, enabled.text
    return field


async def _create_tag(client, workspace_id: int, name: str = "intake") -> dict:
    response = await client.post(f"/api/v1/workspaces/{workspace_id}/tags", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _form_body(field_id: int | None = None, **overrides) -> dict:
    fields = [
        {"kind": "title", "label": TITLE, "is_required": True},
        {"kind": "description", "label": DESCRIPTION},
    ]
    if field_id is not None:
        fields.append({"kind": "custom_field", "custom_field_id": field_id, "is_required": True})
    body = {"name": "Report a bug", "fields": fields, "confirmation_message": "Got it!"}
    body.update(overrides)
    return body


async def _create_form(client, project_id: int, field_id: int | None = None, **overrides) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project_id}/forms", json=_form_body(field_id, **overrides)
    )
    assert response.status_code == 201, response.text
    return response.json()


# --- builder ----------------------------------------------------------------


async def test_builder_crud_token_lifecycle_and_authz(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        created = await _create_form(client, env["project"].id, field["id"])
        assert created["public_token"]
        assert created["public_path"] == f"/forms/{created['public_token']}"
        assert created["has_public_token"] is True
        assert [item["kind"] for item in created["fields"]] == [
            "title",
            "description",
            "custom_field",
        ]
        assert created["fields"][2]["field_type"] == "single_select"
        form_id = created["id"]
        old_token = created["public_token"]

        read = await client.get(f"/api/v1/projects/{env['project'].id}/forms/{form_id}")
        assert read.status_code == 200, read.text
        # The plaintext token is returned exactly once, never on reads.
        assert "public_token" not in read.json()
        assert read.json()["public_token_prefix"] == old_token[:8]

        listed = await client.get(f"/api/v1/projects/{env['project'].id}/forms")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()["items"]] == [form_id]

        regenerated = await client.post(
            f"/api/v1/projects/{env['project'].id}/forms/{form_id}/token"
        )
        assert regenerated.status_code == 200, regenerated.text
        new_token = regenerated.json()["public_token"]
        assert new_token != old_token
        assert (await client.get(f"/api/v1/public/forms/{old_token}")).status_code == 404
        assert (await client.get(f"/api/v1/public/forms/{new_token}")).status_code == 200

        revoked = await client.delete(f"/api/v1/projects/{env['project'].id}/forms/{form_id}/token")
        assert revoked.status_code == 204
        assert (await client.get(f"/api/v1/public/forms/{new_token}")).status_code == 404
        # Idempotent revoke.
        assert (
            await client.delete(f"/api/v1/projects/{env['project'].id}/forms/{form_id}/token")
        ).status_code == 204

    async with authed_client(env["member"]) as client:
        denied = await client.post(f"/api/v1/projects/{env['project'].id}/forms", json=_form_body())
        assert denied.status_code == 403
        assert (
            await client.get(f"/api/v1/projects/{env['project'].id}/forms/{form_id}")
        ).status_code == 200

    async with authed_client(env["outsider"]) as client:
        hidden = await client.get(f"/api/v1/projects/{env['project'].id}/forms/{form_id}")
        assert hidden.status_code == 404


async def test_builder_field_replacement_and_defaults(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        tag = await _create_tag(client, env["workspace"].id)
        created = await _create_form(client, env["project"].id, field["id"])
        title_field = created["fields"][0]
        description_field = created["fields"][1]
        patched = await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={
                "name": "Triage",
                "default_priority": "high",
                "default_assignee_id": env["member"].id,
                "default_tag_ids": [tag["id"]],
                "default_due_days": 3,
                "fields": [
                    # Reorder and edit an existing field, keep description,
                    # drop the custom-field question.
                    {"id": description_field["id"], "kind": "description", "label": "Details"},
                    {
                        "id": title_field["id"],
                        "kind": "title",
                        "label": "Summary",
                        "is_required": True,
                    },
                ],
            },
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert body["name"] == "Triage"
        assert body["default_priority"] == "high"
        assert body["default_assignee_id"] == env["member"].id
        assert body["default_tag_ids"] == [tag["id"]]
        assert [item["label"] for item in body["fields"]] == ["Details", "Summary"]

        unknown = await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={"fields": [{"id": 999999, "kind": "title", "label": "X"}]},
        )
        assert unknown.status_code == 422

        bad_redirect = await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={"redirect_url": "javascript:alert(1)"},
        )
        assert bad_redirect.status_code == 422

        deleted = await client.delete(f"/api/v1/projects/{env['project'].id}/forms/{created['id']}")
        assert deleted.status_code == 204
        assert (
            await client.get(f"/api/v1/projects/{env['project'].id}/forms/{created['id']}")
        ).status_code == 404


# --- public intake ----------------------------------------------------------


async def _public_form(client, token: str) -> dict:
    response = await client.get(f"/api/v1/public/forms/{token}")
    assert response.status_code == 200, response.text
    return response.json()


async def test_public_form_is_sanitized_and_submission_maps_the_task(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        tag = await _create_tag(client, env["workspace"].id)
        created = await _create_form(
            client,
            env["project"].id,
            field["id"],
            default_priority="urgent",
            default_assignee_id=env["member"].id,
            default_tag_ids=[tag["id"]],
            default_due_days=2,
        )
        token = created["public_token"]
        public = await _public_form(client, token)
        assert set(public) == {"name", "description", "confirmation_message", "fields"}
        assert public["name"] == "Report a bug"
        # No project/member/default/task detail crosses the public boundary.
        assert "project_id" not in json.dumps(public)
        assert "REQ" not in json.dumps(public)
        assert "forms-member" not in json.dumps(public)
        by_kind = {item["kind"]: item for item in public["fields"]}
        assert by_kind["title"]["label"] == TITLE
        assert by_kind["custom_field"]["options"] == [
            {"id": "low", "label": "Low", "color": None},
            {"id": "high", "label": "High", "color": None},
        ]

        submitted = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={
                "values": json.dumps(
                    [
                        {"field_id": by_kind["title"]["id"], "value": "Export is broken"},
                        {"field_id": by_kind["description"]["id"], "value": "Steps..."},
                        {
                            "field_id": by_kind["custom_field"]["id"],
                            "value": "high",
                        },
                    ]
                )
            },
        )
        assert submitted.status_code == 201, submitted.text
        assert submitted.json() == {
            "submitted": True,
            "confirmation_message": "Got it!",
            "redirect_url": None,
        }

        tasks = await client.get(f"/api/v1/projects/{env['project'].id}/tasks")
        assert tasks.status_code == 200, tasks.text
        items = tasks.json()["items"]
        assert len(items) == 1
        task = items[0]
        assert task["title"] == "Export is broken"
        assert task["priority"] == "urgent"
        assert task["assignee_id"] == env["member"].id
        assert task["due_date"] is not None
        assert task["tag_ids"] == [tag["id"]]
        assert task["custom_field_values"] == [{"field_id": field["id"], "value": "high"}]

        history = await client.get(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}/submissions"
        )
        assert history.status_code == 200, history.text
        rows = history.json()["items"]
        assert len(rows) == 1
        assert rows[0]["task_id"] == task["id"]
        assert rows[0]["task_key"] == task["key"]
        assert rows[0]["source"] == "public"
        assert rows[0]["status"] == "accepted"
        assert rows[0]["values"][str(by_kind["custom_field"]["id"])] == "high"

        detail = await client.get(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}/submissions/"
            f"{rows[0]['id']}"
        )
        assert detail.status_code == 200
        assert detail.json()["task_key"] == task["key"]

    # The form owner is notified about a public submission (the anonymous
    # submitter is not the owner, even though the task records them as its
    # creator-of-record for access purposes).
    notifications = (
        await db_session.scalars(select(Notification).where(Notification.task_id == task["id"]))
    ).all()
    by_user = {row.user_id: row for row in notifications}
    assert env["owner"].id in by_user
    assert by_user[env["owner"].id].activity_id is not None


async def test_public_validation_errors_and_size_caps(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        missing = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={"values": json.dumps([{"field_id": title["id"], "value": "  "}])},
        )
        assert missing.status_code == 422, missing.text
        assert missing.json()["code"] == "required"

        unknown = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={"values": json.dumps([{"field_id": 999999, "value": "x"}])},
        )
        assert unknown.status_code == 422

        duplicate = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={
                "values": json.dumps(
                    [
                        {"field_id": title["id"], "value": "one"},
                        {"field_id": title["id"], "value": "two"},
                    ]
                )
            },
        )
        assert duplicate.status_code == 422

        bad_json = await client.post(
            f"/api/v1/public/forms/{token}/submissions", data={"values": "not-json"}
        )
        assert bad_json.status_code == 422

        oversized = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={"values": json.dumps([{"field_id": title["id"], "value": "x" * 65_000}])},
        )
        assert oversized.status_code == 422


async def test_public_honeypot_is_silently_spam(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        response = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={
                "values": json.dumps([{"field_id": title["id"], "value": "Buy now"}]),
                "website": "https://spam.example",
            },
        )
        assert response.status_code == 201, response.text
        assert response.json()["confirmation_message"] == "Got it!"
        tasks = await client.get(f"/api/v1/projects/{env['project'].id}/tasks")
        assert tasks.json()["items"] == []
        history = await client.get(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}/submissions"
        )
        rows = history.json()["items"]
        assert len(rows) == 1
        assert rows[0]["status"] == "spam"
        assert rows[0]["task_id"] is None


async def test_public_rate_limit_throttles_per_form(authed_client, db_session, app) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        app.state.form_submission_throttle = FormSubmissionThrottle(limit=2)
        body = {"values": json.dumps([{"field_id": title["id"], "value": "Spam"}])}
        for _ in range(2):
            assert (
                await client.post(f"/api/v1/public/forms/{token}/submissions", data=body)
            ).status_code == 201
        limited = await client.post(f"/api/v1/public/forms/{token}/submissions", data=body)
        assert limited.status_code == 429
        assert limited.json()["code"] == "rate_limited"


def test_throttle_window_expires() -> None:
    clock = {"now": 100.0}
    throttle = FormSubmissionThrottle(now=lambda: clock["now"], limit=1, window_seconds=10)
    assert throttle.allow("k") is True
    assert throttle.allow("k") is False
    clock["now"] += 10
    assert throttle.allow("k") is True


async def test_public_token_states_are_indistinguishable_404s(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        assert (await client.get("/api/v1/public/forms/unknown-token-value-123")).status_code == 404
        assert (await client.get("/api/v1/public/forms/short")).status_code == 404

        inactive = await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={"is_active": False},
        )
        assert inactive.status_code == 200
        assert (await client.get(f"/api/v1/public/forms/{token}")).status_code == 404

        await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={"is_active": True, "expires_at": "2000-01-01T00:00:00Z"},
        )
        assert (await client.get(f"/api/v1/public/forms/{token}")).status_code == 404

        await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={"expires_at": None, "submission_limit": 1},
        )
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        body = {"values": json.dumps([{"field_id": title["id"], "value": "One"}])}
        assert (
            await client.post(f"/api/v1/public/forms/{token}/submissions", data=body)
        ).status_code == 201
        assert (await client.get(f"/api/v1/public/forms/{token}")).status_code == 404
        assert (
            await client.post(f"/api/v1/public/forms/{token}/submissions", data=body)
        ).status_code == 404


async def test_public_route_needs_no_csrf(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        # Drop the helper's CSRF cookie: the capability endpoint must pass
        # the middleware without any session or double-submit token.
        client.cookies.clear()
        response = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={"values": json.dumps([{"field_id": title["id"], "value": "No CSRF"}])},
        )
        assert response.status_code == 201, response.text


async def test_public_attachment_lands_on_the_created_task(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        response = await client.post(
            f"/api/v1/public/forms/{token}/submissions",
            data={"values": json.dumps([{"field_id": title["id"], "value": "With a file"}])},
            files={"files": ("notes.txt", b"hello intake", "text/plain")},
        )
        assert response.status_code == 201, response.text
        tasks = await client.get(f"/api/v1/projects/{env['project'].id}/tasks")
        task = tasks.json()["items"][0]
        attachments = await client.get(f"/api/v1/tasks/{task['id']}/attachments")
        assert attachments.status_code == 200, attachments.text
        rows = attachments.json()["items"]
        assert len(rows) == 1
        assert rows[0]["filename"] == "notes.txt"
        assert rows[0]["size_bytes"] == len(b"hello intake")
        download = await client.get(f"/api/v1/attachments/{rows[0]['id']}/download")
        assert download.status_code == 200
        assert download.content == b"hello intake"


async def test_internal_submission_and_webhook_mapping(authed_client, db_session) -> None:
    env = await _env(db_session)
    assert "form.submitted" in WEBHOOK_EVENT_TYPES
    assert event_type_for_verb("form.submitted") == "form.submitted"
    async with authed_client(env["owner"]) as owner_client:
        created = await _create_form(owner_client, env["project"].id)
    async with authed_client(env["member"]) as client:
        form_id = created["id"]
        read = await client.get(f"/api/v1/projects/{env['project'].id}/forms/{form_id}")
        assert read.status_code == 200
        title = next(item for item in read.json()["fields"] if item["kind"] == "title")
        response = await client.post(
            f"/api/v1/projects/{env['project'].id}/forms/{form_id}/submissions",
            json={"values": [{"field_id": title["id"], "value": "Internal request"}]},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["source"] == "internal"
        assert body["submitted_by_id"] == env["member"].id
        assert body["task_key"] is not None
        task = await client.get(f"/api/v1/tasks/{body['task_id']}")
        assert task.status_code == 200
        assert task.json()["title"] == "Internal request"


async def test_token_hash_is_all_that_is_stored(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
    stored = await db_session.execute(
        text("SELECT public_token_hash FROM form WHERE id = :id"), {"id": created["id"]}
    )
    assert stored.scalar_one() == sha256_hex(token)
