"""Toolset catalog for allow-list filtering and `search_tools`.

Every registered tool belongs to one domain toolset (the helper module that
owns it). Operators can narrow the published surface with
`DISPATCH_TOOLSETS` and/or `DISPATCH_TOOLS`; the discovery meta-tools
(`search_tools`, `get_tool_details`) always stay available and only report
tools that are actually exposed in the configured scope.
"""

from __future__ import annotations

from collections.abc import Iterable
from difflib import get_close_matches

TOOL_TOOLSET: dict[str, str] = {
    # boards
    "create_board": "boards",
    "delete_board": "boards",
    "list_boards": "boards",
    "update_board": "boards",
    # comments
    "add_comment_reaction": "comments",
    "create_comment": "comments",
    "delete_comment": "comments",
    "list_task_comments": "comments",
    "remove_comment_reaction": "comments",
    "resolve_comment": "comments",
    "unresolve_comment": "comments",
    "update_comment": "comments",
    # custom_fields
    "create_workspace_custom_field": "custom_fields",
    "delete_workspace_custom_field": "custom_fields",
    "disable_project_custom_field": "custom_fields",
    "enable_project_custom_field": "custom_fields",
    "get_workspace_custom_field": "custom_fields",
    "list_project_custom_fields": "custom_fields",
    "list_workspace_custom_fields": "custom_fields",
    "update_project_custom_field": "custom_fields",
    "update_workspace_custom_field": "custom_fields",
    # dashboards
    "clear_default_dashboard": "dashboards",
    "create_dashboard": "dashboards",
    "create_dashboard_widget": "dashboards",
    "delete_dashboard": "dashboards",
    "delete_dashboard_widget": "dashboards",
    "export_dashboard_csv": "dashboards",
    "get_dashboard": "dashboards",
    "get_dashboard_data": "dashboards",
    "get_project_dashboard": "dashboards",
    "list_dashboards": "dashboards",
    "set_default_dashboard": "dashboards",
    "update_dashboard": "dashboards",
    "update_dashboard_widget": "dashboards",
    # export
    "export_project": "export",
    "export_workspace": "export",
    "import_project": "export",
    "import_tasks": "export",
    # forms
    "create_form": "forms",
    "delete_form": "forms",
    "get_form": "forms",
    "get_form_submission": "forms",
    "list_form_submissions": "forms",
    "list_forms": "forms",
    "regenerate_form_token": "forms",
    "revoke_form_token": "forms",
    "submit_form": "forms",
    "update_form": "forms",
    # goals
    "create_goal": "goals",
    "create_portfolio": "goals",
    "delete_goal": "goals",
    "delete_portfolio": "goals",
    "get_goal": "goals",
    "get_portfolio": "goals",
    "get_strategy_map": "goals",
    "link_goal_project": "goals",
    "link_goal_task": "goals",
    "link_portfolio_project": "goals",
    "list_goals": "goals",
    "list_portfolios": "goals",
    "unlink_goal_project": "goals",
    "unlink_goal_task": "goals",
    "unlink_portfolio_project": "goals",
    "update_goal": "goals",
    "update_portfolio": "goals",
    # inbox
    "get_inbox_unread_count": "inbox",
    "list_inbox": "inbox",
    "mark_all_inbox_read": "inbox",
    "mark_inbox_read": "inbox",
    # notifications
    "create_notification_mute": "notifications",
    "delete_notification_mute": "notifications",
    "get_notification_preferences": "notifications",
    "list_notification_mutes": "notifications",
    "update_notification_preferences": "notifications",
    # overview
    "add_project_resource": "overview",
    "add_status_update_comment": "overview",
    "create_project_status_update": "overview",
    "delete_project_resource": "overview",
    "delete_project_status_update": "overview",
    "delete_status_update_comment": "overview",
    "get_project_overview": "overview",
    "get_project_status_update": "overview",
    "list_project_status_updates": "overview",
    "list_status_update_comments": "overview",
    "reorder_project_resources": "overview",
    "update_project_overview": "overview",
    "update_project_resource": "overview",
    "update_project_status_update": "overview",
    "update_status_update_comment": "overview",
    # projects
    "add_project_member": "projects",
    "archive_project": "projects",
    "create_project": "projects",
    "delete_project": "projects",
    "get_project": "projects",
    "list_project_members": "projects",
    "list_projects": "projects",
    "remove_project_member": "projects",
    "update_project": "projects",
    "update_project_member": "projects",
    # saved_filters
    "clear_default_saved_filter": "saved_filters",
    "create_saved_filter": "saved_filters",
    "delete_saved_filter": "saved_filters",
    "get_saved_filter": "saved_filters",
    "list_saved_filters": "saved_filters",
    "set_default_saved_filter": "saved_filters",
    "update_saved_filter": "saved_filters",
    # search
    "search": "search",
    # statuses
    "create_status": "statuses",
    "delete_status": "statuses",
    "list_statuses": "statuses",
    "update_status": "statuses",
    # tasks
    "add_task_assignee": "tasks",
    "add_task_tag": "tasks",
    "add_task_watcher": "tasks",
    "bulk_delete_tasks": "tasks",
    "bulk_update_tasks": "tasks",
    "create_task": "tasks",
    "create_task_relation": "tasks",
    "delete_attachment": "tasks",
    "delete_task": "tasks",
    "delete_task_recurrence": "tasks",
    "delete_task_relation": "tasks",
    "duplicate_task": "tasks",
    "get_task": "tasks",
    "get_task_by_key": "tasks",
    "get_task_recurrence": "tasks",
    "list_project_activity": "tasks",
    "list_tags": "tasks",
    "list_task_activity": "tasks",
    "list_task_attachments": "tasks",
    "list_tasks": "tasks",
    "move_task": "tasks",
    "remove_task_assignee": "tasks",
    "remove_task_tag": "tasks",
    "remove_task_watcher": "tasks",
    "restore_task": "tasks",
    "set_primary_assignee": "tasks",
    "set_task_recurrence": "tasks",
    "update_task": "tasks",
    # templates
    "create_project_template": "templates",
    "create_task_template": "templates",
    "delete_project_template": "templates",
    "delete_task_template": "templates",
    "get_project_template": "templates",
    "get_task_template": "templates",
    "instantiate_project_template": "templates",
    "instantiate_task_template": "templates",
    "list_project_templates": "templates",
    "list_task_templates": "templates",
    "update_project_template": "templates",
    "update_task_template": "templates",
    # approvals
    "cancel_task_approval": "approvals",
    "decide_task_approval": "approvals",
    "get_task_approval": "approvals",
    "list_approvals": "approvals",
    "request_task_approval": "approvals",
    # automations
    "create_automation_rule": "automations",
    "create_workspace_automation_rule": "automations",
    "delete_automation_rule": "automations",
    "delete_workspace_automation_rule": "automations",
    "dry_run_automation_rule": "automations",
    "duplicate_automation_rule": "automations",
    "get_automation_catalog": "automations",
    "get_automation_rule": "automations",
    "get_automation_run": "automations",
    "get_workspace_automation_rule": "automations",
    "list_automation_rules": "automations",
    "list_automation_runs": "automations",
    "list_workspace_automation_rules": "automations",
    "retry_automation_run": "automations",
    "run_automation_rule": "automations",
    "update_automation_rule": "automations",
    "update_workspace_automation_rule": "automations",
    # time tracking
    "approve_timesheet": "time_tracking",
    "create_time_entry": "time_tracking",
    "delete_time_entry": "time_tracking",
    "export_project_time_csv": "time_tracking",
    "export_timesheet_csv": "time_tracking",
    "get_running_timer": "time_tracking",
    "get_task_time_summary": "time_tracking",
    "get_time_entry": "time_tracking",
    "get_timesheet": "time_tracking",
    "list_time_entries": "time_tracking",
    "list_timesheets": "time_tracking",
    "reject_timesheet": "time_tracking",
    "start_timer": "time_tracking",
    "stop_time_entry": "time_tracking",
    "stop_timer": "time_tracking",
    "submit_timesheet": "time_tracking",
    "update_time_entry": "time_tracking",
    "withdraw_timesheet": "time_tracking",
    # workload
    "clear_workload_capacity": "workload",
    "get_project_workload": "workload",
    "get_workload_settings": "workload",
    "get_workspace_workload": "workload",
    "list_workload_capacities": "workload",
    "set_workload_capacity": "workload",
    "update_workload_settings": "workload",
    # core / user
    "get_me": "core",
    "search_tools": "core",
    "get_tool_details": "core",
    # webhooks
    "create_webhook": "webhooks",
    "delete_webhook": "webhooks",
    "get_webhook": "webhooks",
    "get_webhook_delivery": "webhooks",
    "list_webhook_deliveries": "webhooks",
    "list_webhooks": "webhooks",
    "replay_webhook_delivery": "webhooks",
    "rotate_webhook_secret": "webhooks",
    "test_webhook": "webhooks",
    "update_webhook": "webhooks",
    # sharing
    "create_share_link": "sharing",
    "get_guest": "sharing",
    "get_share_link": "sharing",
    "invite_guest": "sharing",
    "list_guests": "sharing",
    "list_share_links": "sharing",
    "revoke_guest": "sharing",
    "revoke_share_link": "sharing",
    "update_guest": "sharing",
    # workspaces
    "add_workspace_member": "workspaces",
    "create_workspace": "workspaces",
    "delete_workspace": "workspaces",
    "get_workspace": "workspaces",
    "list_workspace_members": "workspaces",
    "list_workspaces": "workspaces",
    "remove_workspace_member": "workspaces",
    "update_workspace": "workspaces",
    "update_workspace_member": "workspaces",
}

KNOWN_TOOLS: frozenset[str] = frozenset(TOOL_TOOLSET)
KNOWN_TOOLSETS: frozenset[str] = frozenset(TOOL_TOOLSET.values())
# Canonical deterministic order for discovery output, docs and error text.
TOOLSETS: tuple[str, ...] = tuple(sorted(KNOWN_TOOLSETS))
META_TOOLS: frozenset[str] = frozenset({"search_tools", "get_tool_details"})


def toolset_for(name: str) -> str:
    """Return the owning toolset for a tool name, or `"unknown"`."""
    return TOOL_TOOLSET.get(name, "unknown")


def parse_toolset_filter(raw: str | None) -> tuple[str, ...] | None:
    """Parse a comma-separated DISPATCH_TOOLSETS value with validation."""
    if raw is None or not raw.strip():
        return None
    values: list[str] = []
    all_flag = False
    for part in raw.split(","):
        item = part.strip().lower()
        if not item:
            continue
        if item == "all":
            all_flag = True
            continue
        if item not in KNOWN_TOOLSETS:
            valid = ", ".join((*TOOLSETS, "all"))
            raise RuntimeError(f"Invalid DISPATCH_TOOLSETS entry {item!r} (valid: {valid})")
        if item not in values:
            values.append(item)
    if all_flag:
        return None
    return tuple(values) or None


def _tool_suggestions(item: str) -> list[str]:
    """Return a bounded list of close/substring matches for a typo."""
    suggestions = [name for name in sorted(KNOWN_TOOLS) if item in name or name in item]
    close = get_close_matches(item, sorted(KNOWN_TOOLS), n=5, cutoff=0.45)
    for name in close:
        if name not in suggestions:
            suggestions.append(name)
    return suggestions[:5]


def parse_tool_filter(raw: str | None) -> tuple[str, ...] | None:
    """Parse a comma-separated DISPATCH_TOOLS allow-list with validation."""
    if raw is None or not raw.strip():
        return None
    values: list[str] = []
    for part in raw.split(","):
        item = part.strip().lower()
        if not item:
            continue
        if item not in KNOWN_TOOLS:
            suggestions = _tool_suggestions(item)
            hint = (
                "did you mean " + ", ".join(repr(name) for name in suggestions) + "? "
                if suggestions
                else ""
            )
            raise RuntimeError(
                f"Invalid DISPATCH_TOOLS entry {item!r} (unknown tool; "
                f"{hint}use search_tools to discover valid names)"
            )
        if item not in values:
            values.append(item)
    return tuple(values) or None


def is_tool_in_scope(
    name: str,
    *,
    toolsets: Iterable[str] | None,
    tools: Iterable[str] | None,
) -> bool:
    """Return whether `name` passes the configured allow-lists."""
    if name in META_TOOLS:
        return True
    if tools is not None:
        allowed_tools = set(tools)
        if name not in allowed_tools:
            return False
    if toolsets is not None:
        allowed_toolsets = set(toolsets)
        if toolset_for(name) not in allowed_toolsets:
            return False
    return True


__all__ = [
    "KNOWN_TOOLS",
    "KNOWN_TOOLSETS",
    "META_TOOLS",
    "TOOL_TOOLSET",
    "TOOLSETS",
    "is_tool_in_scope",
    "parse_tool_filter",
    "parse_toolset_filter",
    "toolset_for",
]
