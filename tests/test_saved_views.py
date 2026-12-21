"""Saved views (EAB-83): layout/sort/group/columns, sharing, defaults, versions.

Extends the criteria-only saved-filter suite in test_api_discovery: these
tests cover the full view model, the per-user default overlay, sharing
authorization (404 vs 403) and the optimistic version counter, plus the
task-list grouping order contract.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.models import SavedViewDefault
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_seeded_project,
    create_user,
    create_workspace,
    error_identity,
)


async def _env(db_session, *, name: str = "Views"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (member, "member"),
        (viewer, "viewer"),
        (admin, "admin"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="DSP"
    )
    for user, role in (
        (owner, "owner"),
        (member, "member"),
        (viewer, "viewer"),
        (admin, "admin"),
    ):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "member": member,
        "viewer": viewer,
        "admin": admin,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "board": board,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create_view(client, env, **overrides) -> dict:
    body = {
        "name": "View",
        "project_id": env["project"].id,
        "criteria": {"q": "x"},
        **overrides,
    }
    response = await client.post("/api/v1/saved-filters", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _create_task(client, env, title: str, **fields) -> dict:
    fields.setdefault("title", title)
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


def _payload(body: dict) -> dict:
    """The SavedFilterRead fields that are stored on the row (no overlays)."""
    keys = (
        "name",
        "project_id",
        "criteria",
        "layout",
        "sort",
        "group_by",
        "visible_columns",
        "sharing",
        "version",
    )
    return {key: body[key] for key in keys}


# --- model defaults and backcompat ---------------------------------------------


async def test_saved_view_defaults_keep_old_payload_working(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            "/api/v1/saved-filters", json={"name": "Legacy", "criteria": {"q": "needle"}}
        )
        assert created.status_code == 201, created.text
        body = created.json()
        # The pre-view payload still creates a usable row with documented defaults.
        assert body["layout"] == "list"
        assert body["sharing"] == "private"
        assert body["sort"] is None
        assert body["group_by"] is None
        assert body["visible_columns"] == []
        assert body["version"] == 1
        assert body["owner_id"] == env["owner"].id
        assert body["owner_display_name"] == env["owner"].display_name
        assert body["is_default"] is False
        assert body["criteria"] == {"q": "needle"}
        # Old-shaped PATCH (no version, criteria only) still works.
        patched = await client.patch(
            f"/api/v1/saved-filters/{body['id']}", json={"criteria": {"due": "today"}}
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["criteria"] == {"due": "today"}
        assert patched.json()["version"] == 2


# --- full view fields -----------------------------------------------------------


async def test_saved_view_fields_round_trip_and_validation(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_view(
            client,
            env,
            layout="calendar",
            sort="priority:desc",
            group_by="field:5",
            visible_columns=["key", "title", "field:5", "key"],
        )
        assert created["visible_columns"] == ["key", "title", "field:5"]
        assert created["layout"] == "calendar"
        timeline = await _create_view(client, env, name="Timeline", layout="timeline")
        assert timeline["layout"] == "timeline"
        patched = await client.patch(
            f"/api/v1/saved-filters/{created['id']}",
            json={
                "layout": "board",
                "sort": "field:7:asc",
                "group_by": "status",
                "visible_columns": ["priority"],
                "version": created["version"],
            },
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert (body["layout"], body["sort"], body["group_by"]) == (
            "board",
            "field:7:asc",
            "status",
        )
        assert body["visible_columns"] == ["priority"]
        cleared = await client.patch(
            f"/api/v1/saved-filters/{created['id']}",
            json={"sort": None, "group_by": None, "visible_columns": []},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["sort"] is None
        assert cleared.json()["group_by"] is None
        assert cleared.json()["visible_columns"] == []

        for bad in (
            {"sort": "bogus:asc"},
            {"sort": "field:x:asc"},
            {"group_by": "nope"},
            {"visible_columns": ["bogus"]},
            {"layout": "gantt"},
            {"sharing": "team"},
        ):
            response = await client.post(
                "/api/v1/saved-filters",
                json={"name": "Bad", "project_id": env["project"].id, "criteria": {}, **bad},
            )
            assert response.status_code == 422, (bad, response.text)
        # A project-shared view must be project-scoped.
        unscoped = await client.post(
            "/api/v1/saved-filters",
            json={"name": "Shared", "criteria": {}, "sharing": "project"},
        )
        assert unscoped.status_code == 422, unscoped.text


# --- sharing and authorization ---------------------------------------------------


async def test_saved_view_sharing_reads_and_writes(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        shared = await _create_view(client, env, name="Shared", sharing="project")
        private = await _create_view(client, env, name="Private")
    async with authed_client(env["member"]) as member:
        # Shared: readable by every project member; writes need admin+.
        assert (await member.get(f"/api/v1/saved-filters/{shared['id']}")).status_code == 200
        listed = await member.get("/api/v1/saved-filters", params={"project_id": env["project"].id})
        assert {row["id"] for row in listed.json()["items"]} == {shared["id"]}
        assert (
            await member.patch(f"/api/v1/saved-filters/{shared['id']}", json={"name": "Mine now"})
        ).status_code == 403
        assert (await member.delete(f"/api/v1/saved-filters/{shared['id']}")).status_code == 403
        # Private: indistinguishable from missing.
        assert (await member.get(f"/api/v1/saved-filters/{private['id']}")).status_code == 404
        assert (
            await member.patch(f"/api/v1/saved-filters/{private['id']}", json={"name": "Hijack"})
        ).status_code == 404
        assert (await member.delete(f"/api/v1/saved-filters/{private['id']}")).status_code == 404
    async with authed_client(env["viewer"]) as viewer:
        assert (await viewer.get(f"/api/v1/saved-filters/{shared['id']}")).status_code == 200
        assert (
            await viewer.patch(f"/api/v1/saved-filters/{shared['id']}", json={"name": "No"})
        ).status_code == 403
    async with authed_client(env["admin"]) as admin:
        renamed = await admin.patch(
            f"/api/v1/saved-filters/{shared['id']}", json={"name": "Admin renamed"}
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["sharing"] == "project"
        deleted = await admin.delete(f"/api/v1/saved-filters/{shared['id']}")
        assert deleted.status_code == 204, deleted.text
    async with authed_client(env["outsider"]) as outsider:
        # Not a member of the project: the shared view is a 404, never a 403.
        assert (await outsider.get(f"/api/v1/saved-filters/{shared['id']}")).status_code == 404
        assert (
            await outsider.patch(f"/api/v1/saved-filters/{shared['id']}", json={"name": "x"})
        ).status_code == 404
        listed = await outsider.get(
            "/api/v1/saved-filters", params={"project_id": env["project"].id}
        )
        assert listed.json()["items"] == []


async def test_saved_view_scope_validation_matches_missing_project(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    other_workspace = await create_workspace(db_session, name="Elsewhere")
    invisible = await create_project(
        db_session, other_workspace, name="Elsewhere Project", key_prefix="ELS"
    )
    async with authed_client(env["owner"]) as client:
        missing = await client.post(
            "/api/v1/saved-filters",
            json={"name": "x", "project_id": 999999, "criteria": {}, "sharing": "project"},
        )
        hidden = await client.post(
            "/api/v1/saved-filters",
            json={
                "name": "x",
                "project_id": invisible.id,
                "criteria": {},
                "sharing": "project",
            },
        )
        assert missing.status_code == hidden.status_code == 422
        assert error_identity(hidden.json()) == error_identity(missing.json())


# --- per-user defaults ------------------------------------------------------------


async def test_saved_view_defaults_are_per_user_and_project(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        shared = await _create_view(client, env, name="Shared", sharing="project")
        other = await _create_view(client, env, name="Other")
        global_view = await client.post(
            "/api/v1/saved-filters", json={"name": "Global", "criteria": {}}
        )
        assert global_view.status_code == 201, global_view.text
        made_default = await client.put(f"/api/v1/saved-filters/{shared['id']}/default")
        assert made_default.status_code == 200, made_default.text
        assert made_default.json()["is_default"] is True
        replaced = await client.put(f"/api/v1/saved-filters/{other['id']}/default")
        assert replaced.status_code == 200, replaced.text
        listed = await client.get("/api/v1/saved-filters", params={"project_id": env["project"].id})
        defaults = {row["id"]: row["is_default"] for row in listed.json()["items"]}
        assert defaults == {shared["id"]: False, other["id"]: True}
        # A global view has no project to be the default of.
        bad = await client.put(f"/api/v1/saved-filters/{global_view.json()['id']}/default")
        assert bad.status_code == 422, bad.text

    async with authed_client(env["member"]) as member:
        # The shared view can be *this* user's default without touching the owner's.
        made_default = await member.put(f"/api/v1/saved-filters/{shared['id']}/default")
        assert made_default.status_code == 200, made_default.text
        assert made_default.json()["is_default"] is True
        cleared = await member.delete(f"/api/v1/saved-filters/{shared['id']}/default")
        assert cleared.status_code == 204, cleared.text
        after = await member.get(f"/api/v1/saved-filters/{shared['id']}")
        assert after.json()["is_default"] is False

    async with authed_client(env["owner"]) as client:
        # The owner's own default survived the member's changes.
        own = await client.get(f"/api/v1/saved-filters/{other['id']}")
        assert own.json()["is_default"] is True
        deleted = await client.delete(f"/api/v1/saved-filters/{other['id']}")
        assert deleted.status_code == 204, deleted.text
        remaining = await db_session.scalar(
            select(SavedViewDefault).where(SavedViewDefault.view_id == other["id"])
        )
        assert remaining is None  # the FK cascade removed the default row

    async with authed_client(env["outsider"]) as outsider:
        denied = await outsider.put(f"/api/v1/saved-filters/{shared['id']}/default")
        assert denied.status_code == 404, denied.text


# --- optimistic concurrency -------------------------------------------------------


async def test_saved_view_version_conflicts(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_view(client, env, name="Versioned")
        first = await client.patch(
            f"/api/v1/saved-filters/{created['id']}",
            json={"name": "First", "version": created["version"]},
        )
        assert first.status_code == 200, first.text
        assert first.json()["version"] == 2
        stale = await client.patch(
            f"/api/v1/saved-filters/{created['id']}",
            json={"name": "Stale", "version": created["version"]},
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "version_conflict"
        # Omitted version keeps the pre-view API behaviour (last write wins).
        legacy = await client.patch(
            f"/api/v1/saved-filters/{created['id']}", json={"name": "Legacy"}
        )
        assert legacy.status_code == 200, legacy.text
        assert legacy.json()["version"] == 3

        # Two simultaneous patches with the same expected version: the row
        # lock serialises them, one wins and the other is a 409, never lost.
        first_response, second_response = await asyncio.gather(
            client.patch(
                f"/api/v1/saved-filters/{created['id']}",
                json={"name": "Race A", "version": 3},
            ),
            client.patch(
                f"/api/v1/saved-filters/{created['id']}",
                json={"name": "Race B", "version": 3},
            ),
        )
        statuses = sorted([first_response.status_code, second_response.status_code])
        assert statuses == [200, 409], (first_response.text, second_response.text)
        final = await client.get(f"/api/v1/saved-filters/{created['id']}")
        assert final.json()["version"] == 4


# --- server-side grouping ----------------------------------------------------------


def _runs(values: list[str]) -> list[str]:
    """The group keys in first-appearance order, asserting contiguity."""
    seen: list[str] = []
    for value in values:
        if not seen or seen[-1] != value:
            assert value not in seen, f"group {value!r} is split: {values}"
            seen.append(value)
    return seen


async def test_task_list_group_by_orders_groups_contiguously(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        late = await _create_task(
            client,
            env,
            "Late",
            priority="high",
            due_date="2026-03-01",
            assignee_id=env["member"].id,
            status_id=env["doing"].id,
        )
        await _create_task(
            client,
            env,
            "Early",
            priority="urgent",
            due_date="2026-01-01",
            assignee_id=env["admin"].id,
            status_id=env["todo"].id,
        )
        await _create_task(client, env, "None", status_id=env["todo"].id)
        project_tasks = f"/api/v1/projects/{env['project'].id}/tasks"

        async def grouped(group_by: str) -> list[dict]:
            response = await client.get(project_tasks, params={"group_by": group_by})
            assert response.status_code == 200, response.text
            return response.json()["items"]

        by_priority = await grouped("priority")
        assert _runs([row["priority"] for row in by_priority]) == ["none", "high", "urgent"]
        by_status = await grouped("status")
        first_status = by_status[0]["status_id"]
        assert _runs([str(row["status_id"]) for row in by_status])[0] == str(first_status)
        # Status groups follow the status column order (todo before doing).
        assert [row["id"] for row in by_status if row["status_id"] == env["doing"].id] == [
            late["id"]
        ]
        by_due = await grouped("due_date")
        assert _runs([row["due_date"] or "none" for row in by_due]) == [
            "2026-01-01",
            "2026-03-01",
            "none",
        ]
        by_assignee = await grouped("assignee")
        keys = _runs([str(row["assignee_id"]) for row in by_assignee])
        assert keys[-1] == "None"
        assert set(keys[:2]) == {str(env["member"].id), str(env["admin"].id)}

        # Grouping composes with an explicit sort: groups stay contiguous.
        sorted_page = await client.get(
            project_tasks, params={"group_by": "priority", "sort": "title:asc"}
        )
        assert sorted_page.status_code == 200, sorted_page.text
        assert _runs([row["priority"] for row in sorted_page.json()["items"]]) == [
            "none",
            "high",
            "urgent",
        ]
        bad = await client.get(project_tasks, params={"group_by": "bogus"})
        assert bad.status_code == 422, bad.text

        # Custom-field grouping uses the typed projection (number: numeric order).
        field = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/custom-fields",
            json={"name": "Rank", "field_type": "number"},
        )
        assert field.status_code == 201, field.text
        field_id = field.json()["id"]
        enabled = await client.post(
            f"/api/v1/projects/{env['project'].id}/custom-fields", json={"field_id": field_id}
        )
        assert enabled.status_code == 201, enabled.text
        ten = await _create_task(
            client, env, "Ten", custom_field_values=[{"field_id": field_id, "value": 10}]
        )
        two = await _create_task(
            client, env, "Two", custom_field_values=[{"field_id": field_id, "value": 2}]
        )
        by_field = await grouped(f"field:{field_id}")
        field_ids = [row["id"] for row in by_field]
        assert field_ids.index(two["id"]) < field_ids.index(ten["id"])
        # Unset values sort last.
        unset = [row["id"] for row in by_field if not row["custom_field_values"]]
        assert unset and field_ids.index(ten["id"]) < field_ids.index(unset[0])

        # The saved view can carry the same grouping expression.
        view = await _create_view(client, env, group_by=f"field:{field_id}")
        assert view["group_by"] == f"field:{field_id}"


# --- review fixes ---------------------------------------------------------------

#: Every list column the web renders (web BASE_LIST_COLUMNS plus a field).
#: Kept literal on purpose: the server allowlist and the web list must agree.
WEB_LIST_COLUMNS = [
    "key",
    "title",
    "status",
    "flags",
    "priority",
    "assignee",
    "due_date",
    "start_date",
    "estimate",
    "created_at",
    "updated_at",
    "field:5",
]


async def test_visible_columns_accept_every_web_list_column(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await _create_view(client, env, visible_columns=WEB_LIST_COLUMNS)
        assert created["visible_columns"] == WEB_LIST_COLUMNS
        fetched = await client.get(f"/api/v1/saved-filters/{created['id']}")
        assert fetched.json()["visible_columns"] == WEB_LIST_COLUMNS
        patched = await client.patch(
            f"/api/v1/saved-filters/{created['id']}",
            json={"visible_columns": ["start_date"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["visible_columns"] == ["start_date"]
        bad = await client.patch(
            f"/api/v1/saved-filters/{created['id']}",
            json={"visible_columns": ["not_a_column"]},
        )
        assert bad.status_code == 422, bad.text


async def test_defaults_reconcile_on_rescope_and_privatise(authed_client, db_session) -> None:
    env = await _env(db_session)
    target = await create_project(db_session, env["workspace"], name="Second", key_prefix="SEC")
    await add_project_member(db_session, target, env["owner"], "owner")
    await add_project_member(db_session, target, env["member"], "member")
    async with authed_client(env["owner"]) as client:
        shared = await _create_view(client, env, sharing="project")
    async with authed_client(env["member"]) as member:
        assert (
            await member.put(f"/api/v1/saved-filters/{shared['id']}/default")
        ).status_code == 200
    assert (
        await db_session.scalar(
            select(SavedViewDefault).where(SavedViewDefault.user_id == env["member"].id)
        )
        is not None
    )
    async with authed_client(env["owner"]) as client:
        moved = await client.patch(
            f"/api/v1/saved-filters/{shared['id']}", json={"project_id": target.id}
        )
        assert moved.status_code == 200, moved.text
    # The member's default pointed at the old project; the rescope removed it.
    assert (
        await db_session.scalar(
            select(SavedViewDefault).where(SavedViewDefault.user_id == env["member"].id)
        )
        is None
    )
    async with authed_client(env["member"]) as member:
        assert (
            await member.put(f"/api/v1/saved-filters/{shared['id']}/default")
        ).status_code == 200
    async with authed_client(env["owner"]) as client:
        private = await client.patch(
            f"/api/v1/saved-filters/{shared['id']}", json={"sharing": "private"}
        )
        assert private.status_code == 200, private.text
    # Privatising keeps only the owner's default rows.
    assert (
        await db_session.scalar(
            select(SavedViewDefault).where(SavedViewDefault.user_id == env["member"].id)
        )
        is None
    )


async def test_concurrent_default_writes_upsert(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        view = await _create_view(client, env)
        first, second = await asyncio.gather(
            client.put(f"/api/v1/saved-filters/{view['id']}/default"),
            client.put(f"/api/v1/saved-filters/{view['id']}/default"),
        )
        assert (first.status_code, second.status_code) == (200, 200), (
            first.text,
            second.text,
        )
    rows = list((await db_session.scalars(select(SavedViewDefault))).all())
    assert len(rows) == 1
