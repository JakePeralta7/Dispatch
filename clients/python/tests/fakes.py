"""Shared helpers for the dispatch-client test suite."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from dispatch_client.testing import FakeTransport, make_response
from dispatch_client.transport import PreparedRequest, RawResponse, Timeout

__all__ = [
    "FakeTransport",
    "PreparedRequest",
    "RawResponse",
    "Timeout",
    "comment_read_payload",
    "items",
    "make_request",
    "make_response",
    "project_read_payload",
    "status_read_payload",
    "task_detail_payload",
    "task_read_payload",
    "user_read_payload",
    "user_ref",
]


def make_request(
    method: str = "GET",
    url: str = "https://dispatch.example.com/api/v1/healthz",
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    timeout: Timeout | None = None,
) -> PreparedRequest:
    """Build a prepared request with sensible defaults."""
    return PreparedRequest(
        method=method,
        url=url,
        headers=headers or {},
        content=content,
        timeout=timeout or Timeout(),
    )


def user_ref() -> dict[str, Any]:
    """A minimal serialized ``UserRef``."""
    return {"display_name": "Ada Lovelace", "id": 1, "username": "ada"}


def task_read_payload(**overrides: Any) -> dict[str, Any]:
    """A serialized ``TaskRead`` that validates, with optional overrides."""
    payload: dict[str, Any] = {
        "assignee": None,
        "assignee_id": None,
        "assignees": [],
        "approval_approver_ids": [],
        "approval_pending": False,
        "approval_state": "not_required",
        "my_approval_decision": None,
        "attachment_count": 0,
        "board_id": None,
        "completed_at": None,
        "created_at": "2026-12-17T10:00:00Z",
        "creator_id": 1,
        "custom_fields": None,
        "description_json": None,
        "description_text": "",
        "due_date": None,
        "estimate": None,
        "reminder_lead_minutes": None,
        "id": 1,
        "key": "DSP-1",
        "parent_task_id": None,
        "position_key": "n",
        "priority": "none",
        "project_id": 1,
        "start_date": None,
        "status": {
            "category": "todo",
            "color": None,
            "id": 1,
            "is_default": True,
            "name": "To do",
            "position_key": "n",
            "wip_limit": None,
        },
        "status_id": 1,
        "subtask_done": 0,
        "subtask_total": 0,
        "tag_ids": [],
        "task_number": 1,
        "title": "A task",
        "updated_at": "2026-12-17T10:00:00Z",
        "version": 1,
        "watching": False,
        "workspace_id": 1,
    }
    payload.update(overrides)
    return payload


def task_detail_payload(**overrides: Any) -> dict[str, Any]:
    """A serialized ``TaskDetailRead`` that validates."""
    payload = task_read_payload(**overrides)
    payload.update(
        {
            "approval": {
                "task_id": 1,
                "state": "not_required",
                "policy": None,
                "round": 0,
                "requested_by": None,
                "requested_at": None,
                "decided_by": None,
                "decided_at": None,
                "decision_note": None,
                "approvers": [],
                "my_decision": None,
                "can_decide": False,
                "can_cancel": False,
                "version": 1,
                "history": [],
            },
            "relations": [],
            "subtasks": [],
            "tags": [],
            "watcher_ids": [],
            "watchers": [],
        }
    )
    return payload


def project_read_payload(**overrides: Any) -> dict[str, Any]:
    """A serialized ``ProjectRead`` that validates."""
    payload: dict[str, Any] = {
        "created_at": "2026-12-17T10:00:00Z",
        "description": None,
        "id": 1,
        "is_archived": False,
        "key_prefix": "DSP",
        "name": "Dispatch",
        "role": "member",
        "slug": "dispatch",
        "updated_at": "2026-12-17T10:00:00Z",
        "workspace_id": 1,
    }
    payload.update(overrides)
    return payload


def status_read_payload(**overrides: Any) -> dict[str, Any]:
    """A serialized ``StatusRead`` that validates."""
    payload: dict[str, Any] = {
        "category": "todo",
        "color": None,
        "created_at": "2026-12-17T10:00:00Z",
        "id": 1,
        "is_default": True,
        "name": "To do",
        "position_key": "n",
        "project_id": 1,
        "updated_at": "2026-12-17T10:00:00Z",
        "wip_limit": None,
    }
    payload.update(overrides)
    return payload


def user_read_payload(**overrides: Any) -> dict[str, Any]:
    """A serialized ``UserRead`` that validates."""
    payload: dict[str, Any] = {
        "created_at": "2026-12-17T10:00:00Z",
        "display_name": "Ada Lovelace",
        "email": "ada@example.com",
        "has_password": True,
        "id": 1,
        "is_disabled": False,
        "is_instance_admin": False,
        "last_login_at": None,
        "updated_at": "2026-12-17T10:00:00Z",
        "username": "ada",
    }
    payload.update(overrides)
    return payload


def comment_read_payload(**overrides: Any) -> dict[str, Any]:
    """A serialized ``CommentRead`` that validates."""
    payload: dict[str, Any] = {
        "author": user_ref(),
        "author_id": 1,
        "body_json": None,
        "body_text": "Looks good",
        "created_at": "2026-12-17T10:00:00Z",
        "edited_at": None,
        "id": 1,
        "task_id": 1,
        "parent_comment_id": None,
        "reactions": [],
        "resolved_at": None,
        "resolved_by": None,
        "resolved_by_id": None,
        "updated_at": "2026-12-17T10:00:00Z",
    }
    payload.update(overrides)
    return payload


def items(*rows: Any) -> dict[str, Any]:
    """An ``Items[...]`` envelope around ``rows``."""
    return {"items": list(rows)}
