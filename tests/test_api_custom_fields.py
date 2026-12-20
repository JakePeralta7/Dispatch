"""Custom-field APIs: library CRUD, project enablement, typed task values, filters."""

from __future__ import annotations

from fastapi import FastAPI

from app.models import CustomField, ProjectCustomField, Task, TaskCustomFieldValue
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
    error_fields,
)


async def _env(db_session):
    owner = await create_user(db_session, "cf-owner")
    member = await create_user(db_session, "cf-member")
    viewer = await create_user(db_session, "cf-viewer")
    outsider = await create_user(db_session, "cf-outsider")
    workspace = await create_workspace(db_session, name="Fields")
    for user, role in ((owner, "admin"), (member, "member"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name="Fields Project", key_prefix="FLD"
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
        "board": board,
        "todo": todo,
        "doing": doing,
        "done": done,
    }


async def _create_field(client, env, **fields) -> dict:
    fields.setdefault("name", "Field")
    fields.setdefault("field_type", "text")
    response = await client.post(
        f"/api/v1/workspaces/{env['workspace'].id}/custom-fields", json=fields
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _enable(client, env, field_id: int, **settings) -> dict:
    response = await client.post(
        f"/api/v1/projects/{env['project'].id}/custom-fields",
        json={"field_id": field_id, **settings},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_task(client, env, **fields) -> dict:
    fields.setdefault("title", "Task")
    response = await client.post(f"/api/v1/projects/{env['project'].id}/tasks", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


def _values(task: dict) -> dict[int, object]:
    return {item["field_id"]: item["value"] for item in task["custom_field_values"]}


async def test_library_crud_and_authorization(authed_client, db_session) -> None:
    env = await _env(db_session)
    path = f"/api/v1/workspaces/{env['workspace'].id}/custom-fields"

    async with authed_client(env["owner"]) as client:
        created = await _create_field(
            client,
            env,
            name="  Client  ",
            field_type="single_select",
            options=[{"id": "acme", "label": "Acme", "color": "#112233"}],
        )
        assert created["name"] == "Client"
        assert created["options"] == [{"id": "acme", "label": "Acme", "color": "#112233"}]
        listed = (await client.get(path)).json()["items"]
        assert [item["id"] for item in listed] == [created["id"]]

        duplicate = await client.post(path, json={"name": "client", "field_type": "text"})
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "field_name_taken"

        no_options = await client.post(path, json={"name": "Bad", "field_type": "single_select"})
        assert no_options.status_code == 422
        assert no_options.json()["code"] == "invalid_custom_field_options"

        options_on_text = await client.post(
            path,
            json={
                "name": "Bad2",
                "field_type": "text",
                "options": [{"id": "x", "label": "X"}],
            },
        )
        assert options_on_text.status_code == 422

        patched = await client.patch(f"{path}/{created['id']}", json={"name": "Account"})
        assert patched.status_code == 200 and patched.json()["name"] == "Account"

        # The value type is not patchable: unknown members are ignored.
        retyped = await client.patch(f"{path}/{created['id']}", json={"field_type": "text"})
        assert retyped.status_code == 200
        assert retyped.json()["field_type"] == "single_select"

    async with authed_client(env["member"]) as client:
        assert (await client.get(path)).status_code == 200
        denied = await client.post(path, json={"name": "Nope", "field_type": "text"})
        assert denied.status_code == 403

    async with authed_client(env["viewer"]) as client:
        assert (await client.get(path)).status_code == 200
        assert (
            await client.post(path, json={"name": "Nope", "field_type": "text"})
        ).status_code == 403
        assert (
            await client.patch(f"{path}/{created['id']}", json={"name": "X"})
        ).status_code == 403
        assert (await client.delete(f"{path}/{created['id']}")).status_code == 403

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(path)).status_code == 404
        assert (
            await client.get(f"/api/v1/workspaces/{env['workspace'].id}/custom-fields/1")
        ).status_code == 404

    async with authed_client(env["owner"]) as client:
        assert (await client.delete(f"{path}/{created['id']}")).status_code == 204
        assert (await client.get(f"{path}/{created['id']}")).status_code == 404


async def test_project_enablement_cap_and_disable_rules(
    authed_client, db_session, app: FastAPI, monkeypatch
) -> None:
    env = await _env(db_session)
    project_path = f"/api/v1/projects/{env['project'].id}/custom-fields"

    async with authed_client(env["owner"]) as client:
        text = await _create_field(client, env, name="Notes", field_type="text")
        select_field = await _create_field(
            client,
            env,
            name="Stage",
            field_type="single_select",
            options=[{"id": "one", "label": "One"}, {"id": "two", "label": "Two"}],
        )
        enabled = await _enable(client, env, text["id"])
        assert enabled["field"]["id"] == text["id"]
        assert enabled["is_required"] is False and enabled["default_value"] is None
        assert [
            item["field"]["id"] for item in (await client.get(project_path)).json()["items"]
        ] == [text["id"]]

        again = await client.post(project_path, json={"field_id": text["id"]})
        assert again.status_code == 409
        assert again.json()["code"] == "field_already_enabled"

        monkeypatch.setattr(app.state.settings, "custom_fields_per_project_limit", 1)
        capped = await client.post(project_path, json={"field_id": select_field["id"]})
        assert capped.status_code == 409
        assert capped.json()["code"] == "custom_field_limit"

        monkeypatch.setattr(app.state.settings, "custom_fields_per_project_limit", 100)
        await _enable(client, env, select_field["id"], is_required=True, default_value="two")
        settings = {
            item["field"]["id"]: item for item in (await client.get(project_path)).json()["items"]
        }
        assert settings[select_field["id"]]["is_required"] is True
        assert settings[select_field["id"]]["default_value"] == "two"

        updated = await client.patch(
            f"{project_path}/{select_field['id']}",
            json={"is_required": False, "default_value": None},
        )
        assert updated.status_code == 200
        assert updated.json()["is_required"] is False and updated.json()["default_value"] is None

        reordered = await client.patch(
            f"{project_path}/{text['id']}", json={"after_field_id": select_field["id"]}
        )
        assert reordered.status_code == 200, reordered.text
        assert [
            item["field"]["id"] for item in (await client.get(project_path)).json()["items"]
        ] == [select_field["id"], text["id"]]
        unknown_anchor = await client.patch(
            f"{project_path}/{text['id']}", json={"before_field_id": 999999}
        )
        assert unknown_anchor.status_code == 422
        assert unknown_anchor.json()["code"] == "invalid_position"

        task = await _create_task(client, env)
        await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "custom_field_values": [
                    {"field_id": text["id"], "value": "hello"},
                    {"field_id": select_field["id"], "value": "one"},
                ],
                "version": task["version"],
            },
        )
        in_use = await client.delete(f"{project_path}/{text['id']}")
        assert in_use.status_code == 409
        assert in_use.json()["code"] == "field_in_use"

    async with authed_client(env["viewer"]) as client:
        assert (await client.get(project_path)).status_code == 200
        assert (await client.post(project_path, json={"field_id": text["id"]})).status_code == 403

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(project_path)).status_code == 404


async def test_typed_values_validation_defaults_and_required(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        text = await _create_field(client, env, name="Notes", field_type="text")
        number = await _create_field(client, env, name="Budget", field_type="number")
        day = await _create_field(client, env, name="Due", field_type="date")
        stage = await _create_field(
            client,
            env,
            name="Stage",
            field_type="single_select",
            options=[{"id": "todo", "label": "To do"}, {"id": "done", "label": "Done"}],
        )
        labels = await _create_field(
            client,
            env,
            name="Labels",
            field_type="multi_select",
            options=[{"id": "red", "label": "Red"}, {"id": "blue", "label": "Blue"}],
        )
        flag = await _create_field(client, env, name="Flag", field_type="checkbox")
        required = await _create_field(client, env, name="Owner Team", field_type="text")
        await _enable(client, env, text["id"])
        await _enable(client, env, number["id"])
        await _enable(client, env, day["id"])
        await _enable(client, env, stage["id"], default_value="todo")
        await _enable(client, env, labels["id"])
        await _enable(client, env, flag["id"])
        await _enable(client, env, required["id"], is_required=True)

        missing_required = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks", json={"title": "No required"}
        )
        assert missing_required.status_code == 422
        assert missing_required.json()["code"] == "required_custom_field"
        assert error_fields(missing_required.json()) == {f"custom_field_values.{required['id']}"}

        task = await _create_task(
            client,
            env,
            custom_field_values=[
                {"field_id": text["id"], "value": "  hello  "},
                {"field_id": number["id"], "value": 12.5},
                {"field_id": day["id"], "value": "2026-12-20"},
                {"field_id": labels["id"], "value": ["Red", "red", "blue"]},
                {"field_id": flag["id"], "value": False},
                {"field_id": required["id"], "value": "Platform"},
            ],
        )
        values = _values(task)
        assert values[text["id"]] == "hello"
        assert values[number["id"]] == 12.5
        assert values[day["id"]] == "2026-12-20"
        assert values[labels["id"]] == ["red", "blue"]
        assert values[flag["id"]] is False
        # The default applied to the omitted select field.
        assert values[stage["id"]] == "todo"
        # The legacy mirror carries rendered labels for select types.
        assert task["custom_fields"]["Stage"] == "To do"
        assert task["custom_fields"]["Labels"] == ["Red", "Blue"]
        assert task["custom_fields"]["Notes"] == "hello"

        async def bad_value(field_id: int, value: object) -> dict:
            response = await client.post(
                f"/api/v1/projects/{env['project'].id}/tasks",
                json={
                    "title": "Bad",
                    "custom_field_values": [
                        {"field_id": required["id"], "value": "ok"},
                        {"field_id": field_id, "value": value},
                    ],
                },
            )
            assert response.status_code == 422, response.text
            return response.json()

        assert (await bad_value(number["id"], "12"))["code"] == "invalid_custom_field_value"
        assert (await bad_value(number["id"], True))["code"] == "invalid_custom_field_value"
        assert (await bad_value(day["id"], "2026-13-01"))["code"] == "invalid_custom_field_value"
        assert (await bad_value(stage["id"], "nope"))["code"] == "invalid_custom_field_option"
        assert (await bad_value(flag["id"], "true"))["code"] == "invalid_custom_field_value"
        duplicate = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={
                "title": "Dup",
                "custom_field_values": [
                    {"field_id": required["id"], "value": "ok"},
                    {"field_id": required["id"], "value": "again"},
                ],
            },
        )
        assert duplicate.status_code == 422
        assert duplicate.json()["code"] == "duplicate_custom_field_value"

        cleared = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "custom_field_values": [{"field_id": required["id"], "value": None}],
                "version": task["version"],
            },
        )
        assert cleared.status_code == 422
        assert cleared.json()["code"] == "required_custom_field"

        updated = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "custom_field_values": [{"field_id": number["id"], "value": 99}],
                "version": task["version"],
            },
        )
        assert updated.status_code == 200
        assert _values(updated.json())[number["id"]] == 99
        assert updated.json()["version"] == task["version"] + 1

        cleared = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={
                "custom_field_values": [{"field_id": number["id"], "value": None}],
                "version": updated.json()["version"],
            },
        )
        assert cleared.status_code == 200
        assert number["id"] not in _values(cleared.json())
        assert "Budget" not in (cleared.json()["custom_fields"] or {})


async def test_legacy_custom_fields_are_validated_and_preserved(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        stage = await _create_field(
            client,
            env,
            name="Stage",
            field_type="single_select",
            options=[{"id": "one", "label": "One"}],
        )
        await _enable(client, env, stage["id"])
        task = await _create_task(
            client, env, custom_fields={"Stage": "One", "legacy": {"nested": [1, 2]}}
        )
        assert task["custom_fields"]["Stage"] == "One"
        assert task["custom_fields"]["legacy"] == {"nested": [1, 2]}
        assert _values(task)[stage["id"]] == "one"

        invalid = await client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Bad legacy", "custom_fields": {"Stage": "nope"}},
        )
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "invalid_custom_field_option"

        patched = await client.patch(
            f"/api/v1/tasks/{task['id']}",
            json={"custom_fields": {"legacy": 1}, "version": task["version"]},
        )
        assert patched.status_code == 200
        assert patched.json()["custom_fields"] == {"legacy": 1}
        # A legacy object is a full replacement, exactly as before; the typed
        # row for the defined field survives until explicitly cleared.
        assert _values(patched.json())[stage["id"]] == "one"


async def test_list_filters_empty_and_sort(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        stage = await _create_field(
            client,
            env,
            name="Stage",
            field_type="single_select",
            options=[{"id": "a", "label": "Alpha"}, {"id": "b", "label": "Beta"}],
        )
        budget = await _create_field(client, env, name="Budget", field_type="number")
        note = await _create_field(client, env, name="Note", field_type="text")
        await _enable(client, env, stage["id"])
        await _enable(client, env, budget["id"])
        await _enable(client, env, note["id"])

        first = await _create_task(
            client,
            env,
            title="First",
            custom_field_values=[
                {"field_id": stage["id"], "value": "a"},
                {"field_id": budget["id"], "value": 10},
                {"field_id": note["id"], "value": "alpha"},
            ],
        )
        second = await _create_task(
            client,
            env,
            title="Second",
            custom_field_values=[
                {"field_id": stage["id"], "value": "b"},
                {"field_id": budget["id"], "value": 5},
            ],
        )
        unset = await _create_task(client, env, title="Unset")

        base = f"/api/v1/projects/{env['project'].id}/tasks?parent_task_id=none"
        filtered = (
            await client.get(f"{base}&custom_field_id={stage['id']}&custom_field_value=a")
        ).json()["items"]
        assert [item["id"] for item in filtered] == [first["id"]]

        filtered = (
            await client.get(f"{base}&custom_field_id={budget['id']}&custom_field_value=5")
        ).json()["items"]
        assert [item["id"] for item in filtered] == [second["id"]]

        empty = (await client.get(f"{base}&custom_field_empty={budget['id']}")).json()["items"]
        assert [item["id"] for item in empty] == [unset["id"]]

        sorted_items = (await client.get(f"{base}&custom_sort={budget['id']}:desc")).json()["items"]
        assert [item["id"] for item in sorted_items] == [
            first["id"],
            second["id"],
            unset["id"],
        ]

        contains = (
            await client.get(f"{base}&custom_field_id={note['id']}&custom_field_value=~alp")
        ).json()["items"]
        assert [item["id"] for item in contains] == [first["id"]]

        mismatched = await client.get(f"{base}&custom_field_id={stage['id']}")
        assert mismatched.status_code == 422
        unknown = await client.get(f"{base}&custom_field_id=999999&custom_field_value=x")
        assert unknown.status_code == 422
        bad_sort = await client.get(f"{base}&custom_sort={budget['id']}:sideways")
        assert bad_sort.status_code == 422


async def test_option_removal_in_use_is_rejected(authed_client, db_session) -> None:
    env = await _env(db_session)
    path = f"/api/v1/workspaces/{env['workspace'].id}/custom-fields"
    async with authed_client(env["owner"]) as client:
        stage = await _create_field(
            client,
            env,
            name="Stage",
            field_type="single_select",
            options=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        )
        await _enable(client, env, stage["id"])
        task = await _create_task(
            client,
            env,
            custom_field_values=[{"field_id": stage["id"], "value": "a"}],
        )
        assert task["id"] > 0
        rejected = await client.patch(
            f"{path}/{stage['id']}", json={"options": [{"id": "b", "label": "B"}]}
        )
        assert rejected.status_code == 409
        assert rejected.json()["code"] == "option_in_use"
        relabelled = await client.patch(
            f"{path}/{stage['id']}",
            json={
                "options": [
                    {"id": "a", "label": "Alpha"},
                    {"id": "b", "label": "B"},
                ]
            },
        )
        assert relabelled.status_code == 200


async def test_task_read_board_and_duplicate_carry_values(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        stage = await _create_field(
            client,
            env,
            name="Stage",
            field_type="single_select",
            options=[{"id": "a", "label": "A"}],
        )
        await _enable(client, env, stage["id"])
        task = await _create_task(
            client,
            env,
            custom_field_values=[{"field_id": stage["id"], "value": "a"}],
        )
        detail = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert _values(detail)[stage["id"]] == "a"

        columns = (
            await client.get(
                f"/api/v1/projects/{env['project'].id}/boards/{env['board'].id}/columns"
            )
        ).json()
        column_task = next(
            item
            for column in columns["columns"]
            for item in column["tasks"]
            if item["id"] == task["id"]
        )
        assert _values(column_task)[stage["id"]] == "a"

        duplicate = (await client.post(f"/api/v1/tasks/{task['id']}/duplicate")).json()
        assert _values(duplicate)[stage["id"]] == "a"

    rows = (await db_session.execute(TaskCustomFieldValue.__table__.select())).all()
    assert len(rows) == 2
    settings = (await db_session.execute(ProjectCustomField.__table__.select())).all()
    assert len(settings) == 1
    fields = (await db_session.execute(CustomField.__table__.select())).all()
    assert len(fields) == 1
    tasks = (await db_session.execute(Task.__table__.select())).all()
    assert len(tasks) == 2


async def test_saved_filter_criteria_accepts_field_filters(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        criteria = {
            "custom_field_id": [1, 2],
            "custom_field_value": ["a", "b"],
            "custom_field_empty": [3],
            "custom_sort": "1:desc",
        }
        saved = await client.post(
            "/api/v1/saved-filters",
            json={"name": "Fields", "project_id": env["project"].id, "criteria": criteria},
        )
        assert saved.status_code == 201, saved.text
        assert saved.json()["criteria"] == criteria

        unpaired = await client.post(
            "/api/v1/saved-filters",
            json={"name": "Broken", "criteria": {"custom_field_id": [1]}},
        )
        assert unpaired.status_code == 422
        assert unpaired.json()["code"] == "validation_error"

        bad_sort = await client.post(
            "/api/v1/saved-filters",
            json={"name": "Broken sort", "criteria": {"custom_sort": "1:sideways"}},
        )
        assert bad_sort.status_code == 422


async def test_number_precision_contract(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        budget = await _create_field(client, env, name="Budget", field_type="number")
        await _enable(client, env, budget["id"])
        path = f"/api/v1/projects/{env['project'].id}/tasks"

        def body(value: object) -> dict:
            return {
                "title": "Number",
                "custom_field_values": [{"field_id": budget["id"], "value": value}],
            }

        for bad in (1.1234567, 0.0000004, 10**16, True, "12"):
            response = await client.post(path, json=body(bad))
            assert response.status_code == 422, (bad, response.text)
            assert response.json()["code"] == "invalid_custom_field_value"

        exact = await client.post(path, json=body(1.123456))
        assert exact.status_code == 201, exact.text
        assert _values(exact.json())[budget["id"]] == 1.123456
        largest = await client.post(path, json=body(10**15))
        assert largest.status_code == 201, largest.text

        listed = (
            await client.get(
                f"{path}?parent_task_id=none&custom_field_id={budget['id']}"
                "&custom_field_value=1.123456"
            )
        ).json()["items"]
        assert [item["id"] for item in listed] == [exact.json()["id"]]
        over_precise = await client.get(
            f"{path}?parent_task_id=none&custom_field_id={budget['id']}"
            "&custom_field_value=1.1234567"
        )
        assert over_precise.status_code == 422
        nan_filter = await client.get(
            f"{path}?parent_task_id=none&custom_field_id={budget['id']}&custom_field_value=NaN"
        )
        assert nan_filter.status_code == 422


async def test_filters_cover_every_type_and_sort_ascending(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        color = await _create_field(
            client,
            env,
            name="Color",
            field_type="multi_select",
            options=[{"id": "red", "label": "Red"}, {"id": "blue", "label": "Blue"}],
        )
        when = await _create_field(client, env, name="When", field_type="date")
        done = await _create_field(client, env, name="Done", field_type="checkbox")
        label = await _create_field(client, env, name="Label", field_type="text")
        for field in (color, when, done, label):
            await _enable(client, env, field["id"])

        first = await _create_task(
            client,
            env,
            title="First",
            custom_field_values=[
                {"field_id": color["id"], "value": ["red", "blue"]},
                {"field_id": when["id"], "value": "2026-01-01"},
                {"field_id": done["id"], "value": False},
                {"field_id": label["id"], "value": "Alpha"},
            ],
        )
        second = await _create_task(
            client,
            env,
            title="Second",
            custom_field_values=[
                {"field_id": color["id"], "value": ["blue"]},
                {"field_id": when["id"], "value": "2026-01-02"},
                {"field_id": done["id"], "value": True},
                {"field_id": label["id"], "value": "alpha beta"},
            ],
        )
        unset = await _create_task(client, env, title="Unset")
        base = f"/api/v1/projects/{env['project'].id}/tasks?parent_task_id=none"

        async def ids(query: str) -> list[int]:
            response = await client.get(base + query)
            assert response.status_code == 200, response.text
            return [item["id"] for item in response.json()["items"]]

        assert await ids(f"&custom_field_id={color['id']}&custom_field_value=red") == [first["id"]]
        # Option labels resolve like ids; multi-select is containment.
        assert await ids(f"&custom_field_id={color['id']}&custom_field_value=Blue") == [
            first["id"],
            second["id"],
        ]
        assert await ids(f"&custom_field_id={when['id']}&custom_field_value=2026-01-02") == [
            second["id"]
        ]
        assert await ids(f"&custom_field_id={done['id']}&custom_field_value=false") == [first["id"]]
        assert await ids(f"&custom_field_empty={done['id']}") == [unset["id"]]
        assert await ids(f"&custom_field_id={label['id']}&custom_field_value=Alpha") == [
            first["id"]
        ]
        assert await ids(f"&custom_field_id={label['id']}&custom_field_value=~alpha") == [
            first["id"],
            second["id"],
        ]
        assert await ids(f"&custom_field_id={label['id']}&custom_field_value=alpha") == []
        assert await ids(f"&custom_sort={when['id']}:asc") == [
            first["id"],
            second["id"],
            unset["id"],
        ]


async def test_enablement_guards_and_cross_workspace_field(authed_client, db_session) -> None:
    env = await _env(db_session)
    other_workspace = await create_workspace(db_session, name="Other")
    await add_workspace_member(db_session, other_workspace, env["owner"], "admin")
    other_project, *_ = await create_seeded_project(
        db_session, other_workspace, name="Other Project", key_prefix="OTH"
    )
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env, name="Notes", field_type="text")
        enabled = await _enable(client, env, field["id"])
        assert enabled["field"]["id"] == field["id"]

        cross = await client.post(
            f"/api/v1/projects/{other_project.id}/custom-fields", json={"field_id": field["id"]}
        )
        assert cross.status_code == 404

        delete_enabled = await client.delete(
            f"/api/v1/workspaces/{env['workspace'].id}/custom-fields/{field['id']}"
        )
        assert delete_enabled.status_code == 409
        assert delete_enabled.json()["code"] == "field_in_use"

        archived = await _create_field(client, env, name="Old", field_type="text")
        assert (
            await client.patch(
                f"/api/v1/workspaces/{env['workspace'].id}/custom-fields/{archived['id']}",
                json={"is_archived": True},
            )
        ).status_code == 200
        rejected = await client.post(
            f"/api/v1/projects/{env['project'].id}/custom-fields",
            json={"field_id": archived["id"]},
        )
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "field_archived"


async def test_required_is_enforced_across_legacy_and_typed_paths(
    authed_client, db_session
) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        team = await _create_field(client, env, name="Team", field_type="text")
        await _enable(client, env, team["id"], is_required=True)
        task = await _create_task(
            client,
            env,
            custom_field_values=[{"field_id": team["id"], "value": "Platform"}],
        )
        path = f"/api/v1/tasks/{task['id']}"
        version = task["version"]

        # An existing typed row satisfies the required check even when a legacy
        # full replacement omits the name: no value is lost.
        omitted = await client.patch(path, json={"custom_fields": {"other": 1}, "version": version})
        assert omitted.status_code == 200, omitted.text
        assert _values(omitted.json())[team["id"]] == "Platform"

        typed_clear = await client.patch(
            path,
            json={
                "custom_field_values": [{"field_id": team["id"], "value": None}],
                "version": omitted.json()["version"],
            },
        )
        assert typed_clear.status_code == 422
        assert typed_clear.json()["code"] == "required_custom_field"

        unrelated = await client.patch(
            path, json={"title": "Renamed", "version": omitted.json()["version"]}
        )
        assert unrelated.status_code == 200

        # A required field represented only by the legacy object cannot be
        # emptied by a replacement that omits it. Owner is defined but not
        # enabled when the task stores its value, so no typed row exists.
        owner = await _create_field(client, env, name="Owner", field_type="text")
        legacy_only = await _create_task(
            client,
            env,
            title="Legacy only",
            custom_fields={"Owner": "Someone", "Team": "Platform"},
        )
        await _enable(client, env, owner["id"])
        assert (
            await client.patch(
                f"/api/v1/projects/{env['project'].id}/custom-fields/{owner['id']}",
                json={"is_required": True},
            )
        ).status_code == 200

        legacy_path = f"/api/v1/tasks/{legacy_only['id']}"
        dropped = await client.patch(
            legacy_path,
            json={
                "custom_fields": {"Team": "Platform", "x": 1},
                "version": legacy_only["version"],
            },
        )
        assert dropped.status_code == 422
        assert dropped.json()["code"] == "required_custom_field"
        nulled = await client.patch(
            legacy_path, json={"custom_fields": None, "version": legacy_only["version"]}
        )
        assert nulled.status_code == 422
        supplied = await client.patch(
            legacy_path,
            json={
                "custom_fields": {"Owner": "Someone", "Team": "Platform", "x": 1},
                "version": legacy_only["version"],
            },
        )
        assert supplied.status_code == 200
        assert _values(supplied.json())[owner["id"]] == "Someone"

        # Unrelated patches never trip the required check.
        assert (
            await client.patch(
                legacy_path, json={"title": "Still fine", "version": supplied.json()["version"]}
            )
        ).status_code == 200


async def test_idempotent_create_replays_custom_field_values(authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        stage = await _create_field(
            client,
            env,
            name="Stage",
            field_type="single_select",
            options=[{"id": "one", "label": "One"}, {"id": "two", "label": "Two"}],
        )
        await _enable(client, env, stage["id"])
        path = f"/api/v1/projects/{env['project'].id}/tasks"
        payload = {
            "title": "Replay",
            "custom_field_values": [{"field_id": stage["id"], "value": "one"}],
        }
        headers = {"Idempotency-Key": "custom-fields-replay"}
        first = await client.post(path, json=payload, headers=headers)
        assert first.status_code == 201, first.text
        replay = await client.post(path, json=payload, headers=headers)
        assert replay.status_code == 201
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json()["id"] == first.json()["id"]
        reused = await client.post(
            path,
            json={
                "title": "Replay",
                "custom_field_values": [{"field_id": stage["id"], "value": "two"}],
            },
            headers=headers,
        )
        assert reused.status_code == 422
        assert reused.json()["code"] == "idempotency_key_reused"
        listed = (await client.get(f"{path}?parent_task_id=none")).json()["items"]
        assert [item["id"] for item in listed] == [first.json()["id"]]


async def test_disable_is_scoped_to_live_tasks_of_the_project(authed_client, db_session) -> None:
    env = await _env(db_session)
    other, *_ = await create_seeded_project(
        db_session, env["workspace"], name="Other Project", key_prefix="OTH"
    )
    async with authed_client(env["owner"]) as client:
        field = await _create_field(client, env, name="Scoped", field_type="text")
        await _enable(client, env, field["id"])
        assert (
            await client.post(
                f"/api/v1/projects/{other.id}/custom-fields", json={"field_id": field["id"]}
            )
        ).status_code == 201
        task = await _create_task(
            client,
            env,
            custom_field_values=[{"field_id": field["id"], "value": "x"}],
        )

        blocked = await client.delete(
            f"/api/v1/projects/{env['project'].id}/custom-fields/{field['id']}"
        )
        assert blocked.status_code == 409

        # Another project's value does not block disabling it here.
        assert (
            await client.delete(f"/api/v1/projects/{other.id}/custom-fields/{field['id']}")
        ).status_code == 204

        # A soft-deleted task's value does not block it either.
        assert (await client.delete(f"/api/v1/tasks/{task['id']}")).status_code == 204
        assert (
            await client.delete(f"/api/v1/projects/{env['project'].id}/custom-fields/{field['id']}")
        ).status_code == 204
