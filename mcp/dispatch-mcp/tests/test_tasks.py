"""Task read tools (offset list, get/by-key, cursor activity, tags, attachments)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.tasks import (
    do_add_task_assignee,
    do_add_task_tag,
    do_add_task_watcher,
    do_bulk_delete_tasks,
    do_bulk_update_tasks,
    do_create_task,
    do_create_task_relation,
    do_delete_attachment,
    do_delete_task,
    do_delete_task_recurrence,
    do_delete_task_relation,
    do_duplicate_task,
    do_get_task,
    do_get_task_by_key,
    do_get_task_recurrence,
    do_list_project_activity,
    do_list_tags,
    do_list_task_activity,
    do_list_task_attachments,
    do_list_tasks,
    do_move_task,
    do_remove_task_assignee,
    do_remove_task_tag,
    do_remove_task_watcher,
    do_restore_task,
    do_set_primary_assignee,
    do_set_task_recurrence,
    do_update_task,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

TASKS = [
    {"id": 1, "key": "DSP-1", "title": "First"},
    {"id": 2, "key": "DSP-2", "title": "Second"},
    {"id": 3, "key": "DSP-3", "title": "Third"},
]


class TestListTasks:
    def test_maps_page_to_offset_and_probes_one_extra_row(self):
        client = FakeClient([make_response({"items": TASKS})])
        result = do_list_tasks(client, 11, page=2, limit=2)
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/tasks")
        # The API takes limit/offset, never a page param.
        assert call.params == {"offset": 2, "limit": 3}
        # The probe row is trimmed from the returned page.
        assert result["items"] == TASKS[:2]
        assert result["total_count"] is None
        assert result["has_more"] is True
        assert result["next_page"] == 3

    def test_filters_pass_through(self):
        client = FakeClient([make_response({"items": TASKS[:1]})])
        result = do_list_tasks(
            client,
            11,
            page=1,
            limit=10,
            status_id=[4, 5],
            status_category="todo",
            assignee_me=True,
            due="overdue",
            tag_id=[9],
            q="fix",
            custom_field_id=[12],
            custom_field_value=["prod"],
            custom_field_empty=[13],
            custom_sort="12:asc",
        )
        assert result["items"] == TASKS[:1]
        assert client.calls[0].params == {
            "status_id": [4, 5],
            "status_category": "todo",
            "assignee_id": "me",
            "due": "overdue",
            "tag_id": [9],
            "q": "fix",
            "custom_field_id": [12],
            "custom_field_value": ["prod"],
            "custom_field_empty": [13],
            "custom_sort": "12:asc",
            "offset": 0,
            "limit": 11,
        }

    def test_advanced_filters_and_sort_pass_through(self):
        client = FakeClient([make_response({"items": []})])
        do_list_tasks(
            client,
            11,
            priority=["high", "urgent"],
            due_before="2026-02-01",
            due_after="2026-01-01",
            start_before="2026-03-01",
            start_after="2026-02-01",
            created_me=True,
            watcher_id=7,
            completed=False,
            is_milestone=True,
            sort="priority:desc",
        )
        assert client.calls[0].params == {
            "priority": ["high", "urgent"],
            "due_before": "2026-02-01",
            "due_after": "2026-01-01",
            "start_before": "2026-03-01",
            "start_after": "2026-02-01",
            "created_by": "me",
            "watcher": "7",
            "completed": False,
            "is_milestone": True,
            "sort": "priority:desc",
            "offset": 0,
            "limit": 51,
        }

    def test_conflicting_creator_and_watcher_filters_fail_before_any_request(self):
        client = FakeClient()
        for kwargs in (
            {"created_by": 1, "created_me": True},
            {"watcher_id": 1, "watcher_me": True},
        ):
            with pytest.raises(DispatchMcpError) as caught:
                do_list_tasks(client, 11, **kwargs)
            assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_assignee_and_parent_ids_are_stringified(self):
        client = FakeClient([make_response({"items": []})])
        do_list_tasks(client, 11, assignee_id=7, parent_task_id=8)
        params = client.calls[0].params
        assert params is not None
        assert params["assignee_id"] == "7"
        assert params["parent_task_id"] == "8"

    def test_top_level_only_maps_to_parent_none(self):
        client = FakeClient([make_response({"items": []})])
        do_list_tasks(client, 11, top_level_only=True)
        params = client.calls[0].params
        assert params is not None
        assert params["parent_task_id"] == "none"

    def test_conflicting_assignee_filters_fail_before_any_request(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_list_tasks(client, 11, assignee_id=7, assignee_me=True)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []


class TestGetTask:
    def test_by_id_path(self):
        payload = {"id": 5, "key": "DSP-5", "subtasks": [], "tags": []}
        client = FakeClient([make_response(payload)])
        assert do_get_task(client, 5) == payload
        assert (client.calls[0].method, client.calls[0].path) == ("GET", "/tasks/5")

    def test_by_key_path(self):
        payload = {"id": 5, "key": "DSP-5", "title": "T", "status_id": 1}
        client = FakeClient([make_response(payload)])
        assert do_get_task_by_key(client, 11, "DSP-5") == payload
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/tasks/key/DSP-5")


class TestListTaskActivity:
    def test_first_page_sends_after_id_cursor_and_limit_probe(self):
        rows = [{"id": 1, "verb": "task.created"}]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_task_activity(client, 5)
        assert result["items"] == rows
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/tasks/5/activity")
        assert call.params == {"after_id": 0, "limit": 51}

    def test_second_page_walks_cursor_to_last_returned_id(self):
        page1 = [{"id": 10}, {"id": 11}, {"id": 12}]
        page2 = [{"id": 13}, {"id": 14}]
        client = FakeClient([make_response({"items": page1}), make_response({"items": page2})])
        result = do_list_task_activity(client, 5, page=2, limit=2)
        assert result["items"] == page2
        assert result["has_more"] is False
        assert client.calls[0].params == {"after_id": 0, "limit": 3}
        # Cursor advances past the last item returned on page 1 (id 11).
        assert client.calls[1].params == {"after_id": 11, "limit": 3}

    def test_page_beyond_exhausted_cursor_returns_empty(self):
        client = FakeClient([make_response({"items": [{"id": 1}]})])
        result = do_list_task_activity(client, 5, page=3, limit=2)
        assert result["items"] == []
        assert result["has_more"] is False
        assert result["next_page"] is None
        assert len(client.calls) == 1


class TestListProjectActivity:
    def test_path_and_cursor_seed(self):
        rows = [{"id": 42, "verb": "comment.added"}]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_project_activity(client, 11, after_id=40)
        assert result["items"] == rows
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/activity")
        assert call.params == {"after_id": 40, "limit": 51}


class TestListTags:
    def test_unpaginated_sliced_locally(self):
        tags = [{"id": 1, "name": "bug"}, {"id": 2, "name": "feat"}]
        client = FakeClient([make_response({"items": tags})])
        result = do_list_tags(client, 7, page=2, limit=1)
        assert result["items"] == tags[1:]
        assert result["total_count"] == 2
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/tags")
        assert call.params is None


class TestListTaskAttachments:
    def test_metadata_only_unpaginated(self):
        rows = [{"id": 3, "filename": "a.txt", "size_bytes": 12}]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_task_attachments(client, 5)
        assert result["items"] == rows
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/tasks/5/attachments")
        assert call.params is None


class TestBulkTasks:
    def test_bulk_update_builds_items_fields_and_expected_version(self):
        payload = {
            "operation": "update",
            "results": [],
            "succeeded": 0,
            "conflicts": 0,
            "failed": 0,
        }
        client = FakeClient([make_response(payload)])
        assert do_bulk_update_tasks(client, 11, [1, 2], status_id=4, expected_version=3) == payload
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/tasks/bulk")
        assert call.json == {
            "operation": "update",
            "items": [
                {"task_id": 1, "expected_version": 3},
                {"task_id": 2, "expected_version": 3},
            ],
            "fields": {"status_id": 4},
        }

    def test_bulk_update_rejects_an_empty_field_set(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_bulk_update_tasks(client, 11, [1])
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_bulk_delete_requires_confirm_then_sends_items(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_bulk_delete_tasks(client, 11, [1], confirm=False)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []

        payload = {
            "operation": "delete",
            "results": [],
            "succeeded": 0,
            "conflicts": 0,
            "failed": 0,
        }
        preview_client = FakeClient()
        preview = do_bulk_delete_tasks(preview_client, 11, [1, 2], dry_run=True)
        assert preview_client.calls == []
        assert preview["dry_run"] is True
        assert preview["plan"]["affected_count"] == 2
        token = preview["plan"]["plan_token"]

        with pytest.raises(DispatchMcpError) as mismatched:
            do_bulk_delete_tasks(FakeClient(), 11, [1], confirm=True, plan_token=token)
        assert mismatched.value.code == "CONFLICT"

        confirmed = FakeClient([make_response(payload)])
        assert (
            do_bulk_delete_tasks(confirmed, 11, [1, 2], confirm=True, plan_token=token) == payload
        )
        assert confirmed.calls[0].json == {
            "operation": "delete",
            "items": [{"task_id": 1}, {"task_id": 2}],
        }


class TestCreateTask:
    def test_posts_title_only_by_default(self):
        client = FakeClient([make_response({"id": 5, "title": "Fix"})])
        do_create_task(client, 11, "Fix")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/tasks")
        assert call.json == {"title": "Fix"}

    def test_includes_given_optionals(self):
        client = FakeClient([make_response({"id": 5})])
        do_create_task(
            client,
            11,
            "Fix",
            status_id=31,
            priority="high",
            assignee_id=3,
            assignees=[3, 4],
            due_date="2026-12-20",
            estimate=0,
            custom_fields={"k": "v"},
        )
        assert client.calls[0].json == {
            "title": "Fix",
            "status_id": 31,
            "priority": "high",
            "assignee_id": 3,
            "assignees": [3, 4],
            "due_date": "2026-12-20",
            "estimate": 0,
            "custom_fields": {"k": "v"},
        }

    def test_milestone_flag_is_sent(self):
        client = FakeClient([make_response({"id": 5})])
        do_create_task(client, 11, "Launch", due_date="2026-12-31", is_milestone=True)
        assert client.calls[0].json == {
            "title": "Launch",
            "due_date": "2026-12-31",
            "is_milestone": True,
        }

    def test_custom_field_values_map_is_converted_to_rows(self):
        client = FakeClient([make_response({"id": 5})])
        do_create_task(
            client,
            11,
            "Fix",
            custom_field_values={"12": "Critical", "13": None},
        )
        assert client.calls[0].json == {
            "title": "Fix",
            "custom_field_values": [
                {"field_id": 12, "value": "Critical"},
                {"field_id": 13, "value": None},
            ],
        }

    def test_non_integer_custom_field_key_is_rejected_before_request(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_create_task(client, 11, "Fix", custom_field_values={"severity": "high"})
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_duplicate_custom_field_id_is_rejected(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_create_task(client, 11, "Fix", custom_field_values={"1": "a", "01": "b"})
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []


class TestUpdateTask:
    def test_patches_only_given_fields(self):
        client = FakeClient([make_response({"id": 5, "title": "New"})])
        do_update_task(client, 5, title="New", version=2)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/tasks/5")
        assert call.json == {"title": "New", "version": 2}

    def test_custom_field_values_map_is_converted_with_explicit_version(self):
        client = FakeClient([make_response({"id": 5})])
        do_update_task(client, 5, custom_field_values={"12": "Critical"}, version=2)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/tasks/5")
        assert call.json == {
            "custom_field_values": [{"field_id": 12, "value": "Critical"}],
            "version": 2,
        }

    def test_milestone_and_blocker_acknowledgement_are_sent(self):
        client = FakeClient([make_response({"id": 5})])
        do_update_task(
            client,
            5,
            status_id=32,
            is_milestone=True,
            acknowledge_blockers=True,
            version=2,
        )
        assert client.calls[0].json == {
            "status_id": 32,
            "is_milestone": True,
            "acknowledge_blockers": True,
            "version": 2,
        }

    def test_assignees_are_forwarded_as_the_full_set(self):
        client = FakeClient([make_response({"id": 5})])
        do_update_task(client, 5, assignees=[3, 4], version=2)
        assert client.calls[0].json == {"assignees": [3, 4], "version": 2}

    def test_fetches_current_version_when_omitted(self):
        client = FakeClient(
            [
                make_response({"id": 5, "version": 7}),
                make_response({"id": 5, "title": "New"}),
            ]
        )
        do_update_task(client, 5, title="New")
        assert [(c.method, c.path) for c in client.calls] == [
            ("GET", "/tasks/5"),
            ("PATCH", "/tasks/5"),
        ]
        assert client.calls[1].json == {"title": "New", "version": 7}


class TestMoveTask:
    def test_posts_status_and_anchors(self):
        client = FakeClient(
            [
                make_response({"id": 5, "version": 3}),
                make_response({"id": 5, "status_id": 32}),
            ]
        )
        do_move_task(client, 5, 32, after_task_id=6)
        assert [(c.method, c.path) for c in client.calls] == [
            ("GET", "/tasks/5"),
            ("POST", "/tasks/5/move"),
        ]
        assert client.calls[1].json == {"status_id": 32, "after_task_id": 6, "version": 3}

    def test_explicit_version_skips_the_fetch(self):
        client = FakeClient([make_response({"id": 5, "status_id": 32})])
        do_move_task(client, 5, 32, after_task_id=6, version=4)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/tasks/5/move")
        assert call.json == {"status_id": 32, "after_task_id": 6, "version": 4}

    def test_blocker_acknowledgement_is_sent(self):
        client = FakeClient([make_response({"id": 5, "status_id": 32})])
        do_move_task(client, 5, 32, acknowledge_blockers=True, version=4)
        assert client.calls[0].json == {
            "status_id": 32,
            "acknowledge_blockers": True,
            "version": 4,
        }


class TestRestoreDuplicateTask:
    def test_restore_posts_no_body(self):
        client = FakeClient([make_response({"id": 5})])
        do_restore_task(client, 5)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/tasks/5/restore")
        assert call.json is None

    def test_duplicate_posts_no_body(self):
        client = FakeClient([make_response({"id": 6})])
        do_duplicate_task(client, 5)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/tasks/5/duplicate")
        assert call.json is None


class TestDeleteTask:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_task(client, 5)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        assert do_delete_task(client, 5, confirm=True) == {"deleted": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/tasks/5")


class TestTaskTags:
    def test_add_tag_puts(self):
        client = FakeClient([make_response(None, status=204)])
        assert do_add_task_tag(client, 5, 9) == {"success": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == ("PUT", "/tasks/5/tags/9")

    def test_remove_tag_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_remove_task_tag(client, 5, 9)
        assert client.calls == []
        do_remove_task_tag(client, 5, 9, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/tasks/5/tags/9")


class TestTaskAssignees:
    def test_add_assignee_puts(self):
        client = FakeClient([make_response(None, status=204)])
        assert do_add_task_assignee(client, 5, 3) == {"success": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == (
            "PUT",
            "/tasks/5/assignees/3",
        )

    def test_remove_assignee_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_remove_task_assignee(client, 5, 3)
        assert client.calls == []
        do_remove_task_assignee(client, 5, 3, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/tasks/5/assignees/3",
        )

    def test_set_primary_assignee_posts(self):
        client = FakeClient([make_response(None, status=204)])
        assert do_set_primary_assignee(client, 5, 3) == {"success": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == (
            "POST",
            "/tasks/5/assignees/3/primary",
        )


class TestTaskWatchers:
    def test_add_watcher_puts(self):
        client = FakeClient([make_response(None, status=204)])
        assert do_add_task_watcher(client, 5, 3) == {"success": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == (
            "PUT",
            "/tasks/5/watchers/3",
        )

    def test_remove_watcher_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_remove_task_watcher(client, 5, 3)
        assert client.calls == []
        do_remove_task_watcher(client, 5, 3, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/tasks/5/watchers/3",
        )


class TestTaskRelations:
    def test_create_relation_posts(self):
        client = FakeClient([make_response({"id": 1, "direction": "blocked_by"})])
        do_create_task_relation(client, 5, 6, "blocks")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/tasks/5/relations")
        assert call.json == {"related_task_id": 6, "relation": "blocks"}

    def test_delete_relation_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_delete_task_relation(client, 5, 1)
        assert client.calls == []
        do_delete_task_relation(client, 5, 1, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/tasks/5/relations/1",
        )


class TestDeleteAttachment:
    def test_requires_confirm_then_deletes_by_attachment_id(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_delete_attachment(client, 44)
        assert client.calls == []
        do_delete_attachment(client, 44, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/attachments/44")


class TestTaskRecurrence:
    def test_get_by_task_path(self):
        payload = {"id": 1, "task_id": 5, "freq": "weekly", "rrule": "FREQ=WEEKLY"}
        client = FakeClient([make_response(payload)])
        assert do_get_task_recurrence(client, 5) == payload
        assert (client.calls[0].method, client.calls[0].path) == ("GET", "/tasks/5/recurrence")

    def test_set_sends_version_and_structured_parts(self):
        client = FakeClient([make_response({"id": 1, "task_id": 5})])
        do_set_task_recurrence(
            client,
            5,
            freq="weekly",
            weekdays=[1, 3],
            timezone="Europe/Berlin",
            version=4,
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("PUT", "/tasks/5/recurrence")
        assert call.json == {
            "version": 4,
            "freq": "weekly",
            "weekdays": [1, 3],
            "timezone": "Europe/Berlin",
        }

    def test_set_rrule_fetches_version_when_omitted(self):
        client = FakeClient([make_response({"id": 5, "version": 9}), make_response({"id": 1})])
        do_set_task_recurrence(client, 5, rrule="FREQ=DAILY;INTERVAL=2")
        assert (client.calls[0].method, client.calls[0].path) == ("GET", "/tasks/5")
        assert client.calls[1].json == {"version": 9, "rrule": "FREQ=DAILY;INTERVAL=2"}

    def test_delete_requires_confirm_and_sends_version(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_delete_task_recurrence(client, 5, 3)
        assert client.calls == []
        do_delete_task_recurrence(client, 5, 3, confirm=True)
        call = client.calls[0]
        assert (call.method, call.path) == ("DELETE", "/tasks/5/recurrence")
        assert call.params == {"version": 3}

    def test_update_can_clear_reminder_lead(self):
        client = FakeClient([make_response({"id": 5})])
        do_update_task(client, 5, clear_reminder_lead=True, version=2)
        assert client.calls[0].json == {"reminder_lead_minutes": None, "version": 2}

    def test_create_and_update_forward_reminder_lead(self):
        client = FakeClient([make_response({"id": 5}), make_response({"id": 5})])
        do_create_task(client, 11, "T", reminder_lead_minutes=60)
        assert client.calls[0].json["reminder_lead_minutes"] == 60
        do_update_task(client, 5, reminder_lead_minutes=0, version=2)
        assert client.calls[1].json["reminder_lead_minutes"] == 0
