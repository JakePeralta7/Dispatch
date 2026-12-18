"""By-key task lookup: uniform 404s, subtasks included, viewer access."""

from __future__ import annotations

from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


async def _env(db_session, *, name: str = "KeyLookup", prefix: str = "DSP"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix=prefix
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
        "todo": todo,
    }


async def _create(client, env, title: str, **fields) -> dict:
    fields.setdefault("title", title)
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _lookup(client, project_id: int, key: str):
    return await client.get(f"/api/v1/projects/{project_id}/tasks/key/{key}")


async def test_resolves_top_level_and_subtask_keys_case_insensitively(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    pid = env["project"].id
    async with authed_client(env["member"]) as client:
        parent = await _create(client, env, "Parent")
        subtask = await _create(client, env, "Child", parent_task_id=parent["id"])
        assert parent["key"] == "DSP-1" and subtask["key"] == "DSP-2"

        top = await _lookup(client, pid, "DSP-1")
        assert top.status_code == 200, top.text
        assert top.json() == {
            "id": parent["id"],
            "key": "DSP-1",
            "title": "Parent",
            "status_id": env["todo"].id,
        }

        # Subtasks are included, not just the top-level fetched list.
        child = await _lookup(client, pid, "dsp-2")
        assert child.status_code == 200, child.text
        assert child.json()["id"] == subtask["id"]
        assert child.json()["key"] == "DSP-2"
        assert child.json()["title"] == "Child"


async def test_viewer_can_resolve_but_outsider_gets_uniform_404(authed_client, db_session) -> None:
    env = await _env(db_session, name="KeyViewer")
    pid = env["project"].id
    async with authed_client(env["member"]) as client:
        await _create(client, env, "Readable")

    async with authed_client(env["viewer"]) as client:
        assert (await _lookup(client, pid, "DSP-1")).status_code == 200

    async with authed_client(env["outsider"]) as client:
        denied = await _lookup(client, pid, "DSP-1")
        assert denied.status_code == 404, denied.text
        assert denied.json()["code"] == "task_not_found"

        missing = await _lookup(client, pid, "DSP-999")
        assert missing.status_code == 404
        # Invisible project and nonexistent key are indistinguishable.
        assert denied.json() == missing.json()


async def test_deleted_malformed_and_other_project_keys_share_one_404(
    authed_client, db_session
) -> None:
    env = await _env(db_session, name="KeyUniform")
    pid = env["project"].id
    other_project, _b, _t, _d, _d2 = await create_seeded_project(
        db_session, env["workspace"], name="Other Key Project", key_prefix="OTH"
    )
    async with authed_client(env["member"]) as client:
        kept = await _create(client, env, "Kept")
        doomed = await _create(client, env, "Doomed")
        assert doomed["key"] == "DSP-2"
        assert (await client.delete(f"/api/v1/tasks/{doomed['id']}")).status_code == 204

        baseline = await _lookup(client, pid, "DSP-999")
        assert baseline.status_code == 404
        baseline_body = baseline.json()
        assert baseline_body["code"] == "task_not_found"
        assert baseline_body["message"] == "Task not found."

        def _same_error(body: dict) -> bool:
            # request_id is per request; the error identity is the rest.
            return (
                body["code"],
                body["message"],
                body.get("fields"),
            ) == (
                baseline_body["code"],
                baseline_body["message"],
                baseline_body.get("fields"),
            )

        deleted = await _lookup(client, pid, "DSP-2")
        assert deleted.status_code == 404
        assert _same_error(deleted.json())

        # A key that exists in another project must not leak here (and the
        # reverse lookup under the other prefix resolves only its own).
        assert _same_error((await _lookup(client, pid, "OTH-1")).json())
        assert _same_error((await _lookup(client, other_project.id, "DSP-1")).json())
        assert (await _lookup(client, pid, kept["key"])).status_code == 200

        for malformed in ("garbage", "DSP-", "DSP-0", "DSP-abc", "XX-1", "DSP-1-extra"):
            response = await _lookup(client, pid, malformed)
            assert response.status_code == 404, malformed
            assert response.json() == baseline.json(), malformed


async def test_orphan_subtask_key_is_404_while_parent_deleted(authed_client, db_session) -> None:
    env = await _env(db_session, name="KeyOrphan")
    pid = env["project"].id
    async with authed_client(env["member"]) as client:
        parent = await _create(client, env, "Parent")
        subtask = await _create(client, env, "Child", parent_task_id=parent["id"])
        assert (await _lookup(client, pid, subtask["key"])).status_code == 200

        assert (await client.delete(f"/api/v1/tasks/{parent['id']}")).status_code == 204
        orphaned = await _lookup(client, pid, subtask["key"])
        assert orphaned.status_code == 404
        assert orphaned.json()["code"] == "task_not_found"


async def test_malformed_digit_tails_are_uniform_404_not_500(authed_client, db_session) -> None:
    """M3: overlong and non-ASCII digit tails must not reach int()."""
    env = await _env(db_session, name="KeyDigits")
    pid = env["project"].id
    baseline = {"code": "task_not_found", "message": "Task not found."}
    async with authed_client(env["member"]) as client:
        await _create(client, env, "Kept")
        malformed = (
            "DSP-" + "9" * 5000,
            "DSP-" + "12345678901",
            "DSP-١٢٣",
            "DSP-1²",
            "DSP-²",
        )
        for key in malformed:
            response = await _lookup(client, pid, key)
            assert response.status_code == 404, (key[:40], response.text)
            assert response.json() == baseline, key[:40]
