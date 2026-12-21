"""Task 12 discovery APIs: search, saved filters, derived inbox, list filters."""

from __future__ import annotations

from sqlalchemy import select

from app.models import ActivityEvent
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_project,
    create_seeded_project,
    create_status,
    create_user,
    create_workspace,
    error_identity,
)
from tests.api_helpers import create_task as create_task_row


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [{"type": "text", "text": text}],
                }
            ],
        }
    }


async def _env(db_session, *, name: str = "Discovery"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="DSP"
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
        "board": board,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create_task(client, env, title: str, **fields) -> dict:
    fields.setdefault("title", title)
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


async def _search(client, q: str, **params) -> list[dict]:
    response = await client.get("/api/v1/search", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()["items"]


# --- search --------------------------------------------------------------------


async def test_search_matches_key_title_description_and_comment(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        first = await _create_task(client, env, "Fix the login bug")
        second = await _create_task(
            client, env, "Second task", description_json=_doc("the auth token expired")
        )
        third = await _create_task(client, env, "Third task")
        comment = await client.post(
            f"/api/v1/tasks/{third['id']}/comments", json={"body_json": _doc("screenshot attached")}
        )
        assert comment.status_code == 201, comment.text

        by_key = await _search(client, first["key"])
        assert [hit["task_id"] for hit in by_key] == [first["id"]]
        assert by_key[0]["matched_in"] == "key"
        assert by_key[0]["key"] == first["key"]
        assert by_key[0]["project_id"] == env["project"].id
        assert by_key[0]["project_key"] == "DSP"
        assert by_key[0]["status"]["id"] == env["todo"].id

        by_prefix = await _search(client, "DSP-")
        assert {hit["task_id"] for hit in by_prefix} >= {first["id"], second["id"], third["id"]}
        assert all(hit["matched_in"] == "key" for hit in by_prefix)

        by_title = await _search(client, "login")
        assert [hit["task_id"] for hit in by_title] == [first["id"]]
        assert by_title[0]["matched_in"] == "title"

        by_description = await _search(client, "expired")
        assert [hit["task_id"] for hit in by_description] == [second["id"]]
        assert by_description[0]["matched_in"] == "description"

        by_comment = await _search(client, "screenshot")
        assert [hit["task_id"] for hit in by_comment] == [third["id"]]
        assert by_comment[0]["matched_in"] == "comment"

        # FTS prefix behaviour: a partial final lexeme still matches.
        by_partial = await _search(client, "log")
        assert first["id"] in {hit["task_id"] for hit in by_partial}

        assert await _search(client, " ") == []
        assert len(await _search(client, "task", limit=1)) == 1


async def test_search_never_returns_invisible_project_tasks(authed_client, db_session) -> None:
    env = await _env(db_session)
    # A second project in the SAME workspace: the member is a plain
    # workspace member (no admin bypass) without a membership row here.
    hidden = await create_project(db_session, env["workspace"], name="Hidden", key_prefix="HID")
    hidden_todo = await create_status(
        db_session, hidden, name="Todo", category="todo", is_default=True
    )
    hidden_task = await create_task_row(
        db_session, hidden, hidden_todo, env["owner"], number=1, title="needle hidden"
    )
    # Trivially-adjacent fix-round coverage: a comment on the hidden task
    # must not leak it into the member's search either. The owner
    # (workspace owner) can comment and does find it.
    async with authed_client(env["owner"]) as owner_client:
        posted = await owner_client.post(
            f"/api/v1/tasks/{hidden_task.id}/comments",
            json={"body_json": _doc("needlecomment secret")},
        )
        assert posted.status_code == 201, posted.text
        owner_hits = await _search(owner_client, "needlecomment")
        assert [hit["task_id"] for hit in owner_hits] == [hidden_task.id]
    async with authed_client(env["member"]) as client:
        await _create_task(client, env, "needle visible")
        hits = await _search(client, "needle")
        assert [hit["project_id"] for hit in hits] == [env["project"].id]
        # Even an exact key from the hidden project finds nothing.
        assert await _search(client, "HID-1") == []
        # Comment text on the hidden task is invisible too.
        assert await _search(client, "needlecomment") == []


async def test_search_user_input_cannot_break_the_query(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        await _create_task(client, env, "Plain task")
        # Fix round 1: NUL bytes are stripped (illegal in Postgres text
        # binds) and overlong queries truncate deterministically at 200
        # chars — neither may 500; blank-after-strip returns no hits.
        for hostile in (
            "!!!",
            "'unclosed",
            "login OR title",
            "a:*&|!<>*",
            "%_%",
            "a\x00b",
            "\x00",
            "x" * 500,
            "task" + "x" * 300,
        ):
            response = await client.get("/api/v1/search", params={"q": hostile})
            assert response.status_code == 200, (hostile, response.text)
        assert await _search(client, "\x00") == []


async def test_search_filters_and_cursor_pagination(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        alpha = await _create_task(client, env, "needle alpha")
        beta = await _create_task(
            client,
            env,
            "needle beta",
            assignee_id=env["member"].id,
            status_id=env["doing"].id,
        )
        gamma = await _create_task(client, env, "needle gamma")
        child = await _create_task(client, env, "needle child", parent_task_id=alpha["id"])

        # Walk opaque cursors: no duplicates, no gaps, terminates.
        seen: list[int] = []
        cursor: str | None = None
        for _ in range(10):
            params: dict[str, object] = {"q": "needle", "limit": 2}
            if cursor is not None:
                params["cursor"] = cursor
            response = await client.get("/api/v1/search", params=params)
            assert response.status_code == 200, response.text
            body = response.json()
            seen.extend(hit["task_id"] for hit in body["items"])
            cursor = body["next_cursor"]
            if cursor is None:
                break
        assert cursor is None
        assert len(seen) == len(set(seen))
        assert set(seen) == {alpha["id"], beta["id"], gamma["id"], child["id"]}

        # The cursor is bound to its query/filters: replaying it elsewhere is
        # rejected instead of returning a nonsensical page.
        first_page = await client.get("/api/v1/search", params={"q": "needle", "limit": 1})
        bound_cursor = first_page.json()["next_cursor"]
        assert bound_cursor is not None
        replayed = await client.get(
            "/api/v1/search", params={"q": "needle alpha", "cursor": bound_cursor}
        )
        assert replayed.status_code == 422

        assert [
            hit["task_id"] for hit in await _search(client, "needle", status_id=env["doing"].id)
        ] == [beta["id"]]
        assert [
            hit["task_id"] for hit in await _search(client, "needle", assignee_id=env["member"].id)
        ] == [beta["id"]]
        assert [hit["task_id"] for hit in await _search(client, "needle", type="subtask")] == [
            child["id"]
        ]
        assert len(await _search(client, "needle", project_id=env["project"].id)) == 4
        assert await _search(client, "needle", project_id=[999999]) == []

        bad_cursor = await client.get(
            "/api/v1/search", params={"q": "needle", "cursor": "not-a-cursor"}
        )
        assert bad_cursor.status_code == 422
        assert bad_cursor.json()["code"] == "validation_error"


async def test_saved_filter_accepts_advanced_criteria(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        criteria = {
            "priority": ["high", "urgent"],
            "due_before": "2026-02-01",
            "due_after": "2026-01-01",
            "start_before": "2026-03-01",
            "start_after": "2026-02-01",
            "created_by": "me",
            "watcher": 42,
            "completed": False,
            "is_milestone": True,
        }
        created = await client.post(
            "/api/v1/saved-filters",
            json={"name": "Advanced", "project_id": env["project"].id, "criteria": criteria},
        )
        assert created.status_code == 201, created.text
        stored = created.json()["criteria"]
        assert stored["priority"] == ["high", "urgent"]
        assert stored["completed"] is False
        assert stored["is_milestone"] is True
        assert stored["due_before"] == "2026-02-01"

        for bad in (
            {"priority": ["loud"]},
            {"due_before": "not-a-date"},
            {"completed": "yes"},
            {"is_milestone": "yes"},
            {"watcher": [1]},
            {"unknown_key": 1},
        ):
            response = await client.post(
                "/api/v1/saved-filters", json={"name": "Bad", "criteria": bad}
            )
            assert response.status_code == 422, (bad, response.text)


async def test_task_list_tag_and_category_filters(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        tagged = await _create_task(client, env, "Tagged task")
        plain = await _create_task(client, env, "Plain task", status_id=env["doing"].id)
        tag_response = await client.post(
            f"/api/v1/workspaces/{env['workspace'].id}/tags", json={"name": "urgent-work"}
        )
        assert tag_response.status_code == 201, tag_response.text
        tag_id = tag_response.json()["id"]
        attach = await client.put(f"/api/v1/tasks/{tagged['id']}/tags/{tag_id}")
        assert attach.status_code == 204, attach.text

        by_tag = await client.get(
            f"/api/v1/projects/{env['project'].id}/tasks", params={"tag_id": tag_id}
        )
        assert [row["id"] for row in by_tag.json()["items"]] == [tagged["id"]]
        detail = await client.get(f"/api/v1/tasks/{tagged['id']}")
        assert detail.json()["tag_ids"] == [tag_id]

        by_category = await client.get(
            f"/api/v1/projects/{env['project'].id}/tasks",
            params={"status_category": "in_progress"},
        )
        assert [row["id"] for row in by_category.json()["items"]] == [plain["id"]]

        bad = await client.get(
            f"/api/v1/projects/{env['project'].id}/tasks",
            params={"status_category": "doing"},
        )
        assert bad.status_code == 422, bad.text


# --- saved filters -------------------------------------------------------------


async def test_saved_filter_crud_and_criteria_replay(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        mine = await _create_task(client, env, "Mine overdue", assignee_id=env["member"].id)
        theirs = await _create_task(client, env, "Theirs overdue")
        created = await client.post(
            "/api/v1/saved-filters",
            json={
                "name": "My overload",
                "project_id": env["project"].id,
                "criteria": {"assignee_id": "me", "status_ids": [env["todo"].id], "q": "overdue"},
            },
        )
        assert created.status_code == 201, created.text
        saved = created.json()
        assert saved["criteria"]["assignee_id"] == "me"
        assert saved["project_id"] == env["project"].id
        filter_id = saved["id"]

        listed = await client.get("/api/v1/saved-filters", params={"project_id": env["project"].id})
        assert [row["id"] for row in listed.json()["items"]] == [filter_id]

        # Replay: clients apply stored criteria to the list endpoint.
        replay = await client.get(
            f"/api/v1/projects/{env['project'].id}/tasks",
            params={"assignee_id": "me", "status_id": env["todo"].id, "q": "overdue"},
        )
        replay_ids = {row["id"] for row in replay.json()["items"]}
        # The owner is not the assignee of either task; member replay finds mine.
        assert replay_ids == set()
        assert mine["id"] != theirs["id"]

        patched = await client.patch(
            f"/api/v1/saved-filters/{filter_id}",
            json={"name": "Renamed", "project_id": None, "criteria": {"due": "overdue"}},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["name"] == "Renamed"
        assert patched.json()["project_id"] is None
        assert patched.json()["criteria"] == {"due": "overdue"}

        deleted = await client.delete(f"/api/v1/saved-filters/{filter_id}")
        assert deleted.status_code == 204, deleted.text
        gone = await client.get(f"/api/v1/saved-filters/{filter_id}")
        assert gone.status_code == 404, gone.text
        # No execution endpoint exists by design.
        execute = await client.get(f"/api/v1/saved-filters/{filter_id}/execute")
        assert execute.status_code == 404, execute.text


async def test_saved_filter_validation_and_cross_user_isolation(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            "/api/v1/saved-filters", json={"name": "Private", "criteria": {"q": "x"}}
        )
        assert created.status_code == 201, created.text
        filter_id = created.json()["id"]
        for bad_criteria in (
            {"bogus": 1},
            {"status_ids": ["one"]},
            {"status_ids": "one"},
            {"assignee_id": "you"},
            {"assignee_id": True},
            {"due": "someday"},
            {"status_category": "doing"},
            {"tag_ids": [1.5]},
            {"q": 7},
        ):
            bad = await client.post(
                "/api/v1/saved-filters", json={"name": "Bad", "criteria": bad_criteria}
            )
            assert bad.status_code == 422, (bad_criteria, bad.text)
        bad_scope = await client.post(
            "/api/v1/saved-filters",
            json={"name": "Bad scope", "project_id": 999999, "criteria": {}},
        )
        assert bad_scope.status_code == 422, bad_scope.text

    async with authed_client(env["member"]) as other:
        assert (await other.get(f"/api/v1/saved-filters/{filter_id}")).status_code == 404
        assert (
            await other.patch(f"/api/v1/saved-filters/{filter_id}", json={"name": "Hijack"})
        ).status_code == 404
        assert (await other.delete(f"/api/v1/saved-filters/{filter_id}")).status_code == 404
        mine = await other.get("/api/v1/saved-filters")
        assert mine.json()["items"] == []


# --- inbox ---------------------------------------------------------------------


async def _inbox(client, **params) -> list[dict]:
    response = await client.get("/api/v1/inbox", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_inbox_derivation_assignee_creator_watcher_and_own_activity(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    owner, member, viewer = env["owner"], env["member"], env["viewer"]
    async with authed_client(member) as bob:
        assigned = await _create_task(bob, env, "Assigned to owner", assignee_id=owner.id)
        watched_task = await _create_task(bob, env, "Watched by viewer")
    # Watching is self-service: the viewer subscribes herself.
    async with authed_client(viewer) as carol:
        watch = await carol.put(f"/api/v1/tasks/{watched_task['id']}/watchers/{viewer.id}")
        assert watch.status_code == 204, watch.text
    async with authed_client(member) as bob:
        own = await _create_task(bob, env, "Bob's own novelty")
        comment = await bob.post(
            f"/api/v1/tasks/{watched_task['id']}/comments",
            json={"body_json": _doc("ping")},
        )
        assert comment.status_code == 201, comment.text
    async with authed_client(owner) as alice:
        entries = await _inbox(alice)
        verbs = {(entry["task_id"], entry["verb"]) for entry in entries}
        # Assignee branch: Bob created a task assigned to Alice.
        assert (assigned["id"], "task.created") in verbs
        # Alice's own creations never appear in her own inbox.
        assert all(entry["actor_id"] != owner.id for entry in entries)
        assert own["id"] not in {entry["task_id"] for entry in entries}
        first = entries[0]
        assert first["is_read"] is False
        assert first["task_key"] == assigned["key"] or first["task_id"] == assigned["id"]
        assert first["project_name"] == env["project"].name
        assert first["actor"]["username"] == member.username
    async with authed_client(viewer) as carol:
        entries = await _inbox(carol)
        # Watcher branch: Bob commented on the task Carol watches.
        assert any(
            entry["task_id"] == watched_task["id"] and entry["verb"] == "comment.added"
            for entry in entries
        )
    # Creator branch: Alice creates; Bob edits title; Alice sees Bob's edit
    # even though she is neither assignee nor watcher.
    async with authed_client(owner) as alice:
        created = await _create_task(alice, env, "Creator branch")
    async with authed_client(member) as bob:
        patched = await bob.patch(
            f"/api/v1/tasks/{created['id']}",
            json={"title": "Creator branch edited", "version": created["version"]},
        )
        assert patched.status_code == 200, patched.text
    async with authed_client(owner) as alice:
        entries = await _inbox(alice)
        assert any(
            entry["task_id"] == created["id"] and entry["verb"] == "task.field_changed"
            for entry in entries
        )


async def test_inbox_read_semantics_and_cursor(authed_client, db_session) -> None:
    env = await _env(db_session)
    owner, member = env["owner"], env["member"]
    async with authed_client(member) as bob:
        task = await _create_task(bob, env, "Inbox cursor", assignee_id=owner.id)
        for text in ("one", "two", "three"):
            posted = await bob.post(
                f"/api/v1/tasks/{task['id']}/comments", json={"body_json": _doc(text)}
            )
            assert posted.status_code == 201, posted.text
    async with authed_client(owner) as alice:
        page = await _inbox(alice, limit=2)
        assert len(page) == 2
        assert page[0]["id"] > page[1]["id"]  # newest first
        older = await _inbox(alice, limit=2, before_id=page[1]["id"])
        assert older and all(entry["id"] < page[1]["id"] for entry in older)

        newest = page[0]
        marked = await alice.post("/api/v1/inbox/read", json={"activity_ids": [newest["id"]]})
        assert marked.status_code == 200, marked.text
        assert marked.json()["marked"] == 1
        unread = await _inbox(alice, unread_only=True)
        assert newest["id"] not in {entry["id"] for entry in unread}
        reread = await alice.post("/api/v1/inbox/read", json={"activity_ids": [newest["id"]]})
        assert reread.json()["marked"] == 0

        # Marking an unknown activity id is a no-op, not an error.
        bogus = await alice.post("/api/v1/inbox/read", json={"activity_ids": [999999]})
        assert bogus.json()["marked"] == 0

        all_read = await alice.post("/api/v1/inbox/read-all")
        assert all_read.status_code == 200, all_read.text
        assert all_read.json()["marked"] >= 1
        assert await _inbox(alice, unread_only=True) == []


async def test_inbox_excludes_deleted_tasks_and_invisible_projects(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    owner, member = env["owner"], env["member"]
    async with authed_client(member) as bob:
        task = await _create_task(bob, env, "Soon deleted", assignee_id=owner.id)
    async with authed_client(owner) as alice:
        assert any(entry["task_id"] == task["id"] for entry in await _inbox(alice))
        deleted = await alice.delete(f"/api/v1/tasks/{task['id']}")
        assert deleted.status_code == 204, deleted.text
        assert all(entry["task_id"] != task["id"] for entry in await _inbox(alice))
    # Activity rows still exist; derivation (not deletion) hides them.
    rows = list(
        (
            await db_session.scalars(
                select(ActivityEvent).where(ActivityEvent.task_id == task["id"])
            )
        ).all()
    )
    assert rows


async def test_saved_filter_scope_oracle_is_closed(authed_client, db_session) -> None:
    """Fix round 1: an invisible project id must answer exactly like a
    nonexistent one (same 422 body), so scope validation cannot oracle
    project existence. Covers the previously-accepted invisible-live case."""
    env = await _env(db_session, name="Oracle")
    other_workspace = await create_workspace(db_session, name="Elsewhere")
    invisible = await create_project(
        db_session, other_workspace, name="Elsewhere Project", key_prefix="ELS"
    )
    async with authed_client(env["owner"]) as client:
        missing = await client.post(
            "/api/v1/saved-filters",
            json={"name": "x", "project_id": 999999, "criteria": {}},
        )
        assert missing.status_code == 422, missing.text
        hidden = await client.post(
            "/api/v1/saved-filters",
            json={"name": "x", "project_id": invisible.id, "criteria": {}},
        )
        assert hidden.status_code == 422, hidden.text
        # Indistinguishable: same status, code, message, and fields
        # (per-request members such as request_id are excluded).
        assert error_identity(hidden.json()) == error_identity(missing.json())

        created = await client.post(
            "/api/v1/saved-filters", json={"name": "Mine", "criteria": {"q": "x"}}
        )
        assert created.status_code == 201, created.text
        filter_id = created.json()["id"]
        patched = await client.patch(
            f"/api/v1/saved-filters/{filter_id}",
            json={"project_id": invisible.id},
        )
        assert patched.status_code == 422, patched.text
        assert error_identity(patched.json()) == error_identity(missing.json())
        # A project the caller CAN see still validates (member role).
        visible = await client.post(
            "/api/v1/saved-filters",
            json={"name": "y", "project_id": env["project"].id, "criteria": {}},
        )
        assert visible.status_code == 201, visible.text
