"""Structural contracts: registry, read-only gate, annotations, confirm."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from dispatch_mcp import helpers, runtime, server
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, call_tool, make_response

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8", errors="replace")

READ_TOOLS = {
    "get_tool_details",
    "export_project",
    "dry_run_automation_rule",
    "get_automation_catalog",
    "get_automation_rule",
    "get_automation_run",
    "get_workspace_automation_rule",
    "export_workspace",
    "get_inbox_unread_count",
    "get_me",
    "get_notification_preferences",
    "get_form",
    "get_form_submission",
    "get_project",
    "get_project_overview",
    "get_project_status_update",
    "get_project_template",
    "get_saved_filter",
    "get_task",
    "get_task_approval",
    "get_task_by_key",
    "get_task_recurrence",
    "get_task_template",
    "get_webhook",
    "get_webhook_delivery",
    "get_workspace",
    "get_workspace_custom_field",
    "get_guest",
    "get_share_link",
    "list_guests",
    "list_share_links",
    "export_dashboard_csv",
    "export_project_time_csv",
    "export_timesheet_csv",
    "get_running_timer",
    "get_task_time_summary",
    "get_time_entry",
    "get_timesheet",
    "list_time_entries",
    "list_timesheets",
    "get_dashboard",
    "get_goal",
    "get_portfolio",
    "get_strategy_map",
    "list_goals",
    "list_portfolios",
    "get_dashboard_data",
    "get_project_dashboard",
    "get_project_workload",
    "get_workload_settings",
    "get_workspace_workload",
    "list_automation_rules",
    "list_automation_runs",
    "list_approvals",
    "list_boards",
    "list_dashboards",
    "list_form_submissions",
    "list_forms",
    "list_workload_capacities",
    "list_inbox",
    "list_notification_mutes",
    "list_project_activity",
    "list_project_custom_fields",
    "list_project_members",
    "list_project_status_updates",
    "list_project_templates",
    "list_projects",
    "list_saved_filters",
    "list_statuses",
    "list_status_update_comments",
    "list_tags",
    "list_task_activity",
    "list_task_attachments",
    "list_task_comments",
    "list_task_templates",
    "list_tasks",
    "list_webhook_deliveries",
    "list_webhooks",
    "list_workspace_automation_rules",
    "list_workspace_custom_fields",
    "list_workspace_members",
    "list_workspaces",
    "search",
    "search_tools",
}

WRITE_TOOLS = {
    "add_comment_reaction",
    "add_project_member",
    "add_project_resource",
    "add_status_update_comment",
    "add_task_assignee",
    "add_task_tag",
    "add_task_watcher",
    "add_workspace_member",
    "archive_project",
    "cancel_task_approval",
    "decide_task_approval",
    "request_task_approval",
    "bulk_delete_tasks",
    "bulk_update_tasks",
    "create_automation_rule",
    "create_board",
    "create_comment",
    "create_form",
    "create_notification_mute",
    "create_dashboard",
    "create_dashboard_widget",
    "create_time_entry",
    "delete_time_entry",
    "start_timer",
    "stop_time_entry",
    "stop_timer",
    "submit_timesheet",
    "withdraw_timesheet",
    "approve_timesheet",
    "reject_timesheet",
    "update_time_entry",
    "create_goal",
    "create_portfolio",
    "create_project",
    "create_project_status_update",
    "clear_default_saved_filter",
    "create_project_template",
    "create_saved_filter",
    "create_status",
    "create_task",
    "create_task_relation",
    "create_task_template",
    "create_webhook",
    "create_workspace",
    "create_workspace_automation_rule",
    "create_workspace_custom_field",
    "delete_attachment",
    "delete_automation_rule",
    "delete_board",
    "delete_comment",
    "delete_form",
    "delete_notification_mute",
    "delete_dashboard",
    "delete_dashboard_widget",
    "delete_goal",
    "delete_portfolio",
    "delete_project",
    "delete_project_resource",
    "delete_project_status_update",
    "delete_project_template",
    "delete_saved_filter",
    "delete_status",
    "delete_status_update_comment",
    "delete_task",
    "delete_task_recurrence",
    "delete_task_relation",
    "delete_task_template",
    "delete_webhook",
    "delete_workspace",
    "delete_workspace_automation_rule",
    "delete_workspace_custom_field",
    "disable_project_custom_field",
    "duplicate_automation_rule",
    "duplicate_task",
    "enable_project_custom_field",
    "import_project",
    "import_tasks",
    "instantiate_project_template",
    "instantiate_task_template",
    "mark_all_inbox_read",
    "mark_inbox_read",
    "move_task",
    "remove_project_member",
    "remove_task_assignee",
    "remove_task_tag",
    "remove_task_watcher",
    "remove_workspace_member",
    "regenerate_form_token",
    "remove_comment_reaction",
    "reorder_project_resources",
    "replay_webhook_delivery",
    "restore_task",
    "resolve_comment",
    "retry_automation_run",
    "revoke_form_token",
    "rotate_webhook_secret",
    "run_automation_rule",
    "set_primary_assignee",
    "set_task_recurrence",
    "submit_form",
    "test_webhook",
    "unresolve_comment",
    "update_automation_rule",
    "update_board",
    "update_workspace_automation_rule",
    "update_comment",
    "update_form",
    "update_notification_preferences",
    "update_project",
    "update_project_custom_field",
    "update_project_member",
    "update_project_overview",
    "update_project_resource",
    "update_project_status_update",
    "set_default_saved_filter",
    "set_default_dashboard",
    "clear_default_dashboard",
    "update_project_template",
    "update_dashboard",
    "update_dashboard_widget",
    "update_goal",
    "update_portfolio",
    "link_goal_project",
    "unlink_goal_project",
    "link_goal_task",
    "unlink_goal_task",
    "link_portfolio_project",
    "unlink_portfolio_project",
    "update_saved_filter",
    "update_status",
    "update_status_update_comment",
    "update_task",
    "update_task_template",
    "update_webhook",
    "update_workspace",
    "update_workspace_custom_field",
    "update_workspace_member",
    "update_workload_settings",
    "set_workload_capacity",
    "clear_workload_capacity",
    "create_share_link",
    "revoke_share_link",
    "invite_guest",
    "update_guest",
    "revoke_guest",
}

EXPECTED_TOOLS = READ_TOOLS | WRITE_TOOLS

# Every DELETE-based tool: WRITE_DESTRUCTIVE annotation plus a confirm gate.
DESTRUCTIVE_TOOLS = {
    "bulk_delete_tasks",
    "clear_workload_capacity",
    "revoke_share_link",
    "revoke_guest",
    "delete_attachment",
    "delete_automation_rule",
    "delete_board",
    "delete_comment",
    "delete_form",
    "delete_notification_mute",
    "delete_dashboard",
    "delete_dashboard_widget",
    "delete_time_entry",
    "delete_goal",
    "delete_portfolio",
    "delete_project",
    "delete_project_resource",
    "delete_project_status_update",
    "delete_project_template",
    "delete_saved_filter",
    "delete_status",
    "delete_status_update_comment",
    "delete_task",
    "delete_task_recurrence",
    "delete_task_relation",
    "delete_task_template",
    "delete_webhook",
    "delete_workspace",
    "delete_workspace_automation_rule",
    "delete_workspace_custom_field",
    "disable_project_custom_field",
    "unlink_goal_project",
    "unlink_goal_task",
    "unlink_portfolio_project",
    "remove_project_member",
    "remove_task_assignee",
    "remove_task_tag",
    "remove_task_watcher",
    "remove_workspace_member",
    "rotate_webhook_secret",
}

# Minimal valid arguments (sans confirm) for each destructive tool.
DESTRUCTIVE_ARGS = {
    "bulk_delete_tasks": {"project_id": 11, "task_ids": [5]},
    "delete_attachment": {"attachment_id": 44},
    "delete_automation_rule": {"project_id": 11, "rule_id": 3},
    "delete_board": {"project_id": 11, "board_id": 22},
    "delete_comment": {"comment_id": 7},
    "delete_form": {"project_id": 11, "form_id": 5},
    "delete_notification_mute": {"mute_id": 1},
    "delete_dashboard": {"dashboard_id": 5},
    "delete_dashboard_widget": {"dashboard_id": 5, "widget_id": 8},
    "clear_workload_capacity": {"workspace_id": 7, "user_id": 3},
    "revoke_share_link": {"project_id": 11, "share_link_id": 2},
    "revoke_guest": {"workspace_id": 7, "user_id": 3},
    "delete_time_entry": {"entry_id": 9},
    "delete_goal": {"goal_id": 3},
    "delete_portfolio": {"portfolio_id": 4},
    "unlink_goal_project": {"goal_id": 3, "project_id": 11},
    "unlink_goal_task": {"goal_id": 3, "task_id": 5},
    "unlink_portfolio_project": {"portfolio_id": 4, "project_id": 11},
    "delete_project": {"project_id": 11},
    "delete_project_resource": {"project_id": 11, "resource_id": 3},
    "delete_project_status_update": {"project_id": 11, "update_id": 4},
    "delete_project_template": {"workspace_id": 7, "template_id": 2},
    "delete_saved_filter": {"filter_id": 3},
    "delete_status": {"project_id": 11, "status_id": 31},
    "delete_status_update_comment": {"project_id": 11, "update_id": 4, "comment_id": 7},
    "delete_task": {"task_id": 5},
    "delete_task_recurrence": {"task_id": 5},
    "delete_task_relation": {"task_id": 5, "relation_id": 1},
    "delete_task_template": {"workspace_id": 7, "template_id": 2},
    "delete_webhook": {"project_id": 11, "webhook_id": 4},
    "delete_workspace": {"workspace_id": 7},
    "delete_workspace_automation_rule": {"workspace_id": 7, "rule_id": 3},
    "delete_workspace_custom_field": {"workspace_id": 7, "field_id": 4},
    "disable_project_custom_field": {"project_id": 11, "field_id": 4},
    "rotate_webhook_secret": {"project_id": 11, "webhook_id": 4},
    "remove_project_member": {"project_id": 11, "user_id": 3},
    "remove_task_assignee": {"task_id": 5, "user_id": 3},
    "remove_task_tag": {"task_id": 5, "tag_id": 9},
    "remove_task_watcher": {"task_id": 5, "user_id": 3},
    "remove_workspace_member": {"workspace_id": 7, "user_id": 3},
}


def _tools():
    helpers.register_writes()
    return asyncio.run(runtime.mcp.list_tools())


def test_read_tools_are_exactly_the_pre_write_set() -> None:
    # Merged main (EAB-91 automations + EAB-103 approvals) plus EAB-107's two
    # read-only discovery meta-tools, plus EAB-102's 5 read/12 write goals tools,
    # plus EAB-100's four read/three write workload tools.
    assert len(READ_TOOLS) == 84
    assert len(WRITE_TOOLS) == 145
    assert len(READ_TOOLS | WRITE_TOOLS) == 229
    assert not READ_TOOLS & WRITE_TOOLS
    assert set(DESTRUCTIVE_ARGS) == DESTRUCTIVE_TOOLS <= WRITE_TOOLS


def test_read_only_import_registers_only_read_tools() -> None:
    # Fresh process with DISPATCH_READ_ONLY unset (D20 secure-by-default):
    # load_settings() must default to read-only and register_helpers must
    # therefore register only the read tools.
    code = (
        "import asyncio\n"
        "from dispatch_mcp import runtime, server\n"
        "settings = server.load_settings()\n"
        "print(f'READ_ONLY={settings.read_only}')\n"
        "server.register_helpers(settings.read_only)\n"
        "tools = asyncio.run(runtime.mcp.list_tools())\n"
        "print(chr(10).join(sorted(t.name for t in tools)))\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "DISPATCH_READ_ONLY"}
    env["DISPATCH_URL"] = "https://dispatch.invalid"
    env["DISPATCH_API_TOKEN"] = "secret"
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert lines[0] == "READ_ONLY=True"
    assert set(lines[1:]) == READ_TOOLS


def test_registered_tool_names_match_the_full_set() -> None:
    names = {tool.name for tool in _tools()}
    assert names == EXPECTED_TOOLS
    assert len(names) == 229
    assert helpers.writes_registered() is True


def test_write_registration_is_idempotent_at_package_level() -> None:
    # Pinned behaviour: helpers.register_writes() is guarded centrally
    # (helpers._writes_registered), so repeat calls are no-ops. Per-module
    # register_writes() follows forgejo and relies on that central guard.
    before = {tool.name for tool in _tools()}
    helpers.register_writes()
    helpers.register_writes()
    after = {tool.name for tool in _tools()}
    assert after == before == EXPECTED_TOOLS


def test_read_only_mode_skips_write_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[bool] = []
    monkeypatch.setattr(helpers, "register_writes", lambda: called.append(True))

    server.register_helpers(read_only=True)
    assert called == []
    assert runtime.READ_ONLY_MODE is True

    server.register_helpers(read_only=False)
    assert called == [True]
    assert runtime.READ_ONLY_MODE is False


IDEMPOTENT_WRITES = {
    "add_comment_reaction",
    "remove_comment_reaction",
    "add_task_assignee",
    "add_task_tag",
    "add_task_watcher",
    "create_notification_mute",
    "mark_all_inbox_read",
    "mark_inbox_read",
    "set_default_dashboard",
    "clear_default_dashboard",
    "set_primary_assignee",
    "set_task_recurrence",
    "link_goal_project",
    "link_goal_task",
    "link_portfolio_project",
}
IDEMPOTENT_DESTRUCTIVE = {
    "clear_workload_capacity",
    "remove_task_assignee",
    "remove_task_tag",
    "remove_task_watcher",
    "unlink_goal_project",
    "unlink_goal_task",
    "unlink_portfolio_project",
}


def test_tool_annotations_match_their_category() -> None:
    for tool in _tools():
        annotations = tool.annotations
        assert annotations is not None, tool.name
        # Dispatch is a closed instance, never an open world.
        assert annotations.open_world_hint is False, tool.name
        if tool.name in READ_TOOLS:
            assert annotations.read_only_hint is True, tool.name
            assert annotations.destructive_hint is False, tool.name
            assert annotations.idempotent_hint is True, tool.name
        elif tool.name in DESTRUCTIVE_TOOLS:
            assert annotations.read_only_hint is False, tool.name
            assert annotations.destructive_hint is True, tool.name
            assert annotations.idempotent_hint is (tool.name in IDEMPOTENT_DESTRUCTIVE), tool.name
        else:
            assert tool.name in WRITE_TOOLS, tool.name
            assert annotations.read_only_hint is False, tool.name
            assert annotations.destructive_hint is False, tool.name
            assert annotations.idempotent_hint is (tool.name in IDEMPOTENT_WRITES), tool.name


def test_destructive_tools_require_confirm_parameter() -> None:
    for tool in _tools():
        properties = (tool.input_schema or {}).get("properties", {})
        if tool.name in DESTRUCTIVE_TOOLS:
            assert "confirm" in properties, tool.name
        else:
            assert "confirm" not in properties, tool.name


def _object_schemas(schema: object):
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield schema
        for value in schema.values():
            yield from _object_schemas(value)
    elif isinstance(schema, list):
        for item in schema:
            yield from _object_schemas(item)


def test_input_schemas_are_strict_json_schema_objects() -> None:
    for tool in _tools():
        schema = tool.input_schema or {}
        assert schema.get("type") == "object", tool.name
        assert isinstance(schema.get("properties"), dict), tool.name
        assert schema.get("additionalProperties") is False, tool.name
        for nested in _object_schemas(schema):
            # Only closed shapes are strict; free-form dict arguments have
            # no properties and keep their open additionalProperties.
            if "properties" in nested:
                assert nested.get("additionalProperties") is False, tool.name


def test_every_tool_has_a_unique_human_title() -> None:
    titles = [tool.title for tool in _tools()]
    assert all(isinstance(title, str) and title for title in titles)
    assert len(set(titles)) == len(titles)
    assert "delete_task" in {tool.name for tool in _tools()}
    by_name = {tool.name: tool.title for tool in _tools()}
    assert by_name["delete_task"] == "Delete task"


def test_destructive_tools_require_dry_run_and_plan_token_parameters() -> None:
    for tool in _tools():
        properties = (tool.input_schema or {}).get("properties", {})
        if tool.name in DESTRUCTIVE_TOOLS:
            assert "dry_run" in properties, tool.name
            assert "plan_token" in properties, tool.name


UPDATE_TOOLS_WITH_ONLY_IDS = {
    "update_board": {"project_id": 11, "board_id": 22},
    "update_comment": {"comment_id": 7},
    "update_project": {"project_id": 11},
    "update_saved_filter": {"filter_id": 3},
    "update_status": {"project_id": 11, "status_id": 31},
    "update_task": {"task_id": 5},
    "update_workspace": {"workspace_id": 7},
}


@pytest.mark.parametrize("tool_name", sorted(UPDATE_TOOLS_WITH_ONLY_IDS))
def test_update_tool_requires_at_least_one_mutable_field(tool_name: str) -> None:
    _tools()
    client = FakeClient()
    runtime.set_client(client)  # type: ignore[arg-type]
    with pytest.raises(Exception) as caught:  # noqa: B017 - ToolError text is the contract
        call_tool(tool_name, dict(UPDATE_TOOLS_WITH_ONLY_IDS[tool_name]))
    assert "INVALID_INPUT" in str(caught.value)
    assert "at least one mutable field" in str(caught.value)
    assert client.calls == []


def test_tool_descriptions_are_one_line() -> None:
    for tool in _tools():
        assert tool.description, tool.name
        assert "\n" not in tool.description, tool.name


def test_no_tool_exposes_a_kwargs_string() -> None:
    for tool in _tools():
        properties = (tool.input_schema or {}).get("properties", {})
        assert "kwargs" not in properties, tool.name


@pytest.mark.parametrize("tool_name", sorted(DESTRUCTIVE_TOOLS))
def test_destructive_tool_without_confirm_makes_no_http_call(tool_name: str) -> None:
    _tools()
    client = FakeClient()
    runtime.set_client(client)  # type: ignore[arg-type]
    with pytest.raises(Exception) as caught:  # noqa: B017 - ToolError text is the contract
        call_tool(tool_name, dict(DESTRUCTIVE_ARGS[tool_name]))
    message = str(caught.value)
    assert "CONFIRMATION_REQUIRED" in message
    assert "confirm=true" in message
    assert client.calls == []


def test_destructive_tool_with_confirm_calls_http_once() -> None:
    _tools()
    client = FakeClient([make_response(None, status=204)])
    runtime.set_client(client)  # type: ignore[arg-type]
    result = call_tool("delete_task", {"task_id": 5, "confirm": True})
    assert client.calls[0].method == "DELETE"
    assert client.calls[0].path == "/tasks/5"
    assert getattr(result, "structured_content", None) == {"deleted": True, "status": 204}


def test_fake_client_mirrors_client_write_gate() -> None:
    runtime.set_read_only(True)
    client = FakeClient([make_response({"ok": True}), make_response({"ok": True})])
    with pytest.raises(DispatchMcpError) as caught:
        client.request("POST", "/workspaces", json={"name": "Ops"})
    assert caught.value.code == "READ_ONLY"
    assert client.calls == []
    # GET remains allowed in read-only mode.
    assert client.request("GET", "/workspaces") == {"ok": True}


def test_readme_documents_every_tool() -> None:
    backtick = chr(96)
    pattern = r"^\|\s+" + backtick + r"([a-z0-9_]+)" + backtick + r"\s*\|"
    documented = set(re.findall(pattern, README, re.MULTILINE))
    assert documented == EXPECTED_TOOLS
