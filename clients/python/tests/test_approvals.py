"""Approval operations (EAB-103): registry entries and required payloads."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from dispatch_client import default_registry
from dispatch_client.models import ApprovalRequestCreate

APPROVAL_OPERATIONS = (
    "approvals.list",
    "tasks.approval.get",
    "tasks.approval.request",
    "tasks.approval.decide",
    "tasks.approval.cancel",
)


def test_approval_operations_are_in_the_default_registry() -> None:
    registered = set(default_registry().ids())
    assert set(APPROVAL_OPERATIONS) <= registered


def test_approval_operations_have_the_expected_scopes() -> None:
    registry = default_registry()
    assert registry.get("approvals.list").required_scope.value == "read"
    assert registry.get("tasks.approval.get").required_scope.value == "read"
    for operation_id in (
        "tasks.approval.request",
        "tasks.approval.decide",
        "tasks.approval.cancel",
    ):
        assert registry.get(operation_id).required_scope.value == "write"


def test_approval_request_requires_a_version_and_an_approver() -> None:
    with pytest.raises(ValidationError):
        ApprovalRequestCreate(approver_ids=[1])
    with pytest.raises(ValidationError):
        ApprovalRequestCreate(expected_version=1)
    request = ApprovalRequestCreate(approver_ids=[1], expected_version=2)
    assert request.policy == "any"
