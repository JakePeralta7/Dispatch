"""Forms hardening: required-field policy, executor fallback, token metadata,
soft-delete liveness, builder edge cases and attachment lifecycle."""

from __future__ import annotations

import base64
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from app.models import utcnow
from app.schemas.forms import FormAttachmentInput
from app.services.forms import FormSubmissionThrottle, _decode_attachments
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)
from tests.test_api_forms import _create_field, _create_form, _env, _public_form


async def _enable_required(client, project_id: int, field_id: int) -> None:
    response = await client.patch(
        f"/api/v1/projects/{project_id}/custom-fields/{field_id}",
        json={"is_required": True},
    )
    assert response.status_code == 200, response.text


async def _submit(client, token: str, values: list[dict]) -> httpx.Response:
    return await client.post(
        f"/api/v1/public/forms/{token}/submissions",
        data={"values": json.dumps(values)},
    )


# --- M1: required project fields -------------------------------------------


async def test_builder_rejects_a_required_project_field_missing_from_the_form(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        await _enable_required(client, env["project"].id, field["id"])
        rejected = await client.post(
            f"/api/v1/projects/{env['project'].id}/forms",
            json={
                "name": "Incomplete",
                "fields": [{"kind": "title", "label": "Title"}],
            },
        )
        assert rejected.status_code == 422, rejected.text
        body = rejected.json()
        assert body["code"] == "required_custom_field_missing"
        assert "Severity" in body["errors"][0]["detail"]

        accepted = await _create_form(client, env["project"].id, field["id"])
        assert accepted["id"] > 0


async def test_field_becoming_required_after_publish_is_a_sanitized_422(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        await _enable_required(client, env["project"].id, field["id"])

        response = await _submit(client, token, [{"field_id": title["id"], "value": "Hello"}])
        assert response.status_code == 422, response.text
        body = response.json()
        assert body["code"] == "form_submission_invalid"
        # No internal field name, project metadata or task-layer field path.
        assert "Severity" not in response.text
        assert "custom_field_values" not in response.text
        assert "required_custom_field" not in response.text

        tasks = await client.get(f"/api/v1/projects/{env['project'].id}/tasks")
        assert tasks.json()["items"] == []


async def test_public_custom_field_parse_errors_are_sanitized(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        created = await _create_form(client, env["project"].id, field["id"])
        public = await _public_form(client, created["public_token"])
        custom = next(item for item in public["fields"] if item["kind"] == "custom_field")
        title = next(item for item in public["fields"] if item["kind"] == "title")
        response = await _submit(
            client,
            created["public_token"],
            [
                {"field_id": title["id"], "value": "Has a title"},
                {"field_id": custom["id"], "value": "not-an-option"},
            ],
        )
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "invalid_answer"
        assert "Severity" not in response.text
        assert "not-an-option" not in response.text


# --- M2: executor policy ----------------------------------------------------


async def test_creator_demotion_or_removal_does_not_break_public_intake(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    creator = await create_user(db_session, "forms-creator")
    await add_workspace_member(db_session, env["workspace"], creator, "member")
    await add_project_member(db_session, env["project"], creator, "admin")
    async with authed_client(creator) as client:
        created = await _create_form(client, env["project"].id)
    token = created["public_token"]

    # Direct membership edits stand in for an owner-only member API: the
    # point is the form executor policy, not the membership rules.
    await db_session.execute(
        text("UPDATE project_member SET role = 'viewer' WHERE project_id = :p AND user_id = :u"),
        {"p": env["project"].id, "u": creator.id},
    )
    await db_session.commit()
    async with authed_client(env["viewer"]) as client:
        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        assert (
            await _submit(client, token, [{"field_id": title["id"], "value": "After demotion"}])
        ).status_code == 201

    await db_session.execute(
        text("DELETE FROM project_member WHERE project_id = :p AND user_id = :u"),
        {"p": env["project"].id, "u": creator.id},
    )
    await db_session.commit()
    async with authed_client(env["viewer"]) as client:
        assert (
            await _submit(client, token, [{"field_id": title["id"], "value": "After removal"}])
        ).status_code == 201


# --- M3: token last-used metadata -------------------------------------------


async def test_public_token_last_used_is_recorded_and_coalesced(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        token = created["public_token"]
        form_id = created["id"]
        assert created["public_token_last_used_at"] is None
        await _public_form(client, token)
        first = await db_session.scalar(
            text("SELECT public_token_last_used_at FROM form WHERE id = :id"), {"id": form_id}
        )
        assert first is not None
        # A second read inside the coalescing window does not write again.
        await _public_form(client, token)
        second = await db_session.scalar(
            text("SELECT public_token_last_used_at FROM form WHERE id = :id"), {"id": form_id}
        )
        assert second == first

        old = utcnow() - timedelta(minutes=2)
        await db_session.execute(
            text("UPDATE form SET public_token_last_used_at = :old WHERE id = :id"),
            {"old": old, "id": form_id},
        )
        await db_session.commit()
        await _public_form(client, token)
        third = await db_session.scalar(
            text("SELECT public_token_last_used_at FROM form WHERE id = :id"), {"id": form_id}
        )
        assert third > old

        public = await _public_form(client, token)
        title = next(item for item in public["fields"] if item["kind"] == "title")
        await db_session.execute(
            text("UPDATE form SET public_token_last_used_at = :old WHERE id = :id"),
            {"old": old, "id": form_id},
        )
        await db_session.commit()
        assert (
            await _submit(client, token, [{"field_id": title["id"], "value": "Used"}])
        ).status_code == 201
        fourth = await db_session.scalar(
            text("SELECT public_token_last_used_at FROM form WHERE id = :id"), {"id": form_id}
        )
        assert fourth > old
        read = await client.get(f"/api/v1/projects/{env['project'].id}/forms/{form_id}")
        assert read.json()["public_token_last_used_at"] == fourth.isoformat().replace("+00:00", "Z")


# --- M4: soft-deleted containers --------------------------------------------


async def test_public_form_is_404_after_project_or_workspace_soft_delete(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        deleted = await client.delete(f"/api/v1/projects/{env['project'].id}")
        assert deleted.status_code == 204, deleted.text
        assert (
            await client.get(f"/api/v1/public/forms/{created['public_token']}")
        ).status_code == 404

        workspace = await create_workspace(db_session, name="Second intake")
        await add_workspace_member(db_session, workspace, env["owner"], "owner")
        project, _board, _todo, _doing, _done = await create_seeded_project(
            db_session, workspace, name="Second requests", key_prefix="SEC"
        )
        await add_project_member(db_session, project, env["owner"], "admin")
        second = await _create_form(client, project.id)
        assert (
            await client.get(f"/api/v1/public/forms/{second['public_token']}")
        ).status_code == 200
        removed = await client.delete(f"/api/v1/workspaces/{workspace.id}")
        assert removed.status_code == 204, removed.text
        assert (
            await client.get(f"/api/v1/public/forms/{second['public_token']}")
        ).status_code == 404


# --- L1/L2: builder edge cases ----------------------------------------------


async def test_kind_and_source_changes_are_rejected_with_422(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        created = await _create_form(client, env["project"].id, field["id"])
        title, description, custom = created["fields"]
        swapped = await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={
                "fields": [
                    {"id": title["id"], "kind": "description", "label": "Now description"},
                    {"id": description["id"], "kind": "title", "label": "Now title"},
                    {"id": custom["id"], "kind": "custom_field", "custom_field_id": field["id"]},
                ]
            },
        )
        assert swapped.status_code == 422, swapped.text
        assert swapped.json()["code"] == "invalid_form_field_change"
        unchanged = await client.get(f"/api/v1/projects/{env['project'].id}/forms/{created['id']}")
        assert [item["kind"] for item in unchanged.json()["fields"]] == [
            "title",
            "description",
            "custom_field",
        ]


async def test_expires_at_requires_an_offset_and_normalizes_to_utc(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        naive = await client.post(
            f"/api/v1/projects/{env['project'].id}/forms",
            json={
                "name": "Naive",
                "fields": [{"kind": "title", "label": "Title"}],
                "expires_at": "2030-01-01T00:00:00",
            },
        )
        assert naive.status_code == 422, naive.text

        created = await _create_form(client, env["project"].id)
        patched = await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={"expires_at": "2030-01-01T00:00:00+02:00"},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["expires_at"].startswith("2029-12-31T22:00:00")
        read = await client.get(f"/api/v1/projects/{env['project'].id}/forms/{created['id']}")
        assert read.json()["expires_at"] == patched.json()["expires_at"]


# --- L4: builder activity is published --------------------------------------


async def test_builder_and_token_activities_are_published(authed_client, db_session, app) -> None:
    env = await _env(db_session)
    verbs: list[str] = []

    async def capture(event) -> None:
        verbs.append(event.verb)

    app.state.event_bus.subscribe(capture)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        path = f"/api/v1/projects/{env['project'].id}/forms/{created['id']}"
        assert (await client.patch(path, json={"name": "Renamed"})).status_code == 200
        assert (await client.post(f"{path}/token")).status_code == 200
        assert (await client.delete(f"{path}/token")).status_code == 204
        assert (await client.delete(path)).status_code == 204
    assert {
        "form.created",
        "form.updated",
        "form.token_regenerated",
        "form.token_revoked",
        "form.deleted",
    } <= set(verbs)


# --- L3: throttle bound ------------------------------------------------------


def test_throttle_evicts_the_oldest_key_at_capacity() -> None:
    clock = {"now": 0.0}
    throttle = FormSubmissionThrottle(
        now=lambda: clock["now"], limit=1000, window_seconds=300, max_keys=2
    )
    for index in range(10):
        assert throttle.allow(f"key-{index}") is True
    assert throttle.tracked_count() <= 2
    # The evicted key starts a fresh window rather than growing the map.
    assert throttle.allow("key-0") is True
    assert throttle.tracked_count() <= 2


# --- L5/L8: internal attachments and cleanup --------------------------------


async def test_internal_submission_carries_base64_attachments(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        form = await client.get(f"/api/v1/projects/{env['project'].id}/forms/{created['id']}")
        title = next(item for item in form.json()["fields"] if item["kind"] == "title")
    async with authed_client(env["member"]) as client:
        response = await client.post(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}/submissions",
            json={
                "values": [{"field_id": title["id"], "value": "With a file"}],
                "attachments": [
                    {
                        "filename": "notes.txt",
                        "content_type": "text/plain",
                        "data_base64": base64.b64encode(b"hello intake").decode(),
                    }
                ],
            },
        )
        assert response.status_code == 201, response.text
        task_id = response.json()["task_id"]
        attachments = await client.get(f"/api/v1/tasks/{task_id}/attachments")
        rows = attachments.json()["items"]
        assert len(rows) == 1
        assert rows[0]["filename"] == "notes.txt"

        invalid = await client.post(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}/submissions",
            json={
                "values": [{"field_id": title["id"], "value": "Bad file"}],
                "attachments": [{"filename": "x.bin", "data_base64": "not base64!!"}],
            },
        )
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["code"] == "invalid_attachment"


def test_decoded_attachment_size_cap() -> None:
    payload = [
        FormAttachmentInput(filename="big.bin", data_base64=base64.b64encode(b"12345").decode())
    ]
    with pytest.raises(Exception) as caught:
        _decode_attachments(payload, 4)
    assert getattr(caught.value, "code", None) == "file_too_large"


async def test_stored_files_are_removed_when_a_late_step_fails(
    authed_client, db_session, app, monkeypatch
) -> None:
    env = await _env(db_session)

    async def boom(*_args, **_kwargs):
        raise RuntimeError("notification failed")

    async with authed_client(env["owner"]) as client:
        created = await _create_form(client, env["project"].id)
        public = await _public_form(client, created["public_token"])
        title = next(item for item in public["fields"] if item["kind"] == "title")
        monkeypatch.setattr("app.services.forms.create_notification", boom)
        with pytest.raises(RuntimeError):
            await client.post(
                f"/api/v1/public/forms/{created['public_token']}/submissions",
                data={"values": json.dumps([{"field_id": title["id"], "value": "Doomed"}])},
                files={"files": ("orphan.txt", b"orphan bytes", "text/plain")},
            )
    root = app.state.storage.root
    assert [path for path in root.rglob("*") if path.is_file()] == []


# --- L7: custom-field references -------------------------------------------


async def test_form_reference_blocks_field_disable_archive_and_delete(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env["workspace"].id, env["project"].id)
        created = await _create_form(client, env["project"].id, field["id"])
        disabled = await client.delete(
            f"/api/v1/projects/{env['project'].id}/custom-fields/{field['id']}"
        )
        assert disabled.status_code == 409, disabled.text
        archived = await client.patch(
            f"/api/v1/workspaces/{env['workspace'].id}/custom-fields/{field['id']}",
            json={"is_archived": True},
        )
        assert archived.status_code == 409, archived.text
        deleted = await client.delete(
            f"/api/v1/workspaces/{env['workspace'].id}/custom-fields/{field['id']}"
        )
        assert deleted.status_code == 409, deleted.text

        kept = [item for item in created["fields"] if item["kind"] != "custom_field"]
        patched = await client.patch(
            f"/api/v1/projects/{env['project'].id}/forms/{created['id']}",
            json={
                "fields": [
                    {"id": item["id"], "kind": item["kind"], "label": item["label"]}
                    for item in kept
                ]
            },
        )
        assert patched.status_code == 200, patched.text
        assert (
            await client.delete(f"/api/v1/projects/{env['project'].id}/custom-fields/{field['id']}")
        ).status_code == 204
        assert (
            await client.delete(
                f"/api/v1/workspaces/{env['workspace'].id}/custom-fields/{field['id']}"
            )
        ).status_code == 204


# --- L10: submission IDOR ---------------------------------------------------


async def test_submission_detail_is_scoped_to_its_form_and_project(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        first = await _create_form(client, env["project"].id)
        second = await _create_form(client, env["project"].id, name="Second")
        public = await _public_form(client, first["public_token"])
        title = next(item for item in public["fields"] if item["kind"] == "title")
        submitted = await _submit(
            client, first["public_token"], [{"field_id": title["id"], "value": "One"}]
        )
        assert submitted.status_code == 201, submitted.text
        submission_id = (
            await client.get(
                f"/api/v1/projects/{env['project'].id}/forms/{first['id']}/submissions"
            )
        ).json()["items"][0]["id"]
        cross_form = await client.get(
            f"/api/v1/projects/{env['project'].id}/forms/{second['id']}/submissions/{submission_id}"
        )
        assert cross_form.status_code == 404

    async with authed_client(env["viewer"]) as client:
        assert (
            await client.get(
                f"/api/v1/projects/{env['project'].id}/forms/{first['id']}/submissions/{submission_id}"
            )
        ).status_code == 200
    async with authed_client(env["outsider"]) as client:
        assert (
            await client.get(
                f"/api/v1/projects/{env['project'].id}/forms/{first['id']}/submissions/{submission_id}"
            )
        ).status_code == 404
