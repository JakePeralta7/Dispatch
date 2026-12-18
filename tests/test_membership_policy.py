from __future__ import annotations

import pytest

from app.errors import AppError
from app.services.authz import authorize_membership_change


def _assert_error(exc: AppError, *, code: str, status: int, message: str) -> None:
    assert exc.code == code
    assert exc.status == status
    assert exc.message == message


def test_admin_may_add_member() -> None:
    authorize_membership_change("admin", None, "member", owner_count=0, scope="project")


def test_admin_may_not_add_owner() -> None:
    with pytest.raises(AppError) as excinfo:
        authorize_membership_change("admin", None, "owner", owner_count=0, scope="project")
    _assert_error(
        excinfo.value,
        code="forbidden",
        status=403,
        message="You do not have permission to perform this action.",
    )


def test_owner_may_add_owner() -> None:
    authorize_membership_change("owner", None, "owner", owner_count=0, scope="project")


def test_owner_may_demote_second_owner() -> None:
    authorize_membership_change("owner", "owner", "admin", owner_count=2, scope="project")


def test_owner_may_not_demote_sole_owner() -> None:
    with pytest.raises(AppError) as excinfo:
        authorize_membership_change("owner", "owner", "admin", owner_count=1, scope="project")
    _assert_error(
        excinfo.value,
        code="last_owner",
        status=409,
        message="A project must keep at least one owner.",
    )


def test_owner_may_not_remove_sole_owner() -> None:
    with pytest.raises(AppError) as excinfo:
        authorize_membership_change("owner", "owner", None, owner_count=1, scope="project")
    _assert_error(
        excinfo.value,
        code="last_owner",
        status=409,
        message="A project must keep at least one owner.",
    )


def test_owner_may_remove_owner_with_another_owner() -> None:
    authorize_membership_change("owner", "owner", None, owner_count=2, scope="project")


def test_admin_may_remove_plain_member() -> None:
    authorize_membership_change("admin", "member", None, owner_count=1, scope="project")


def test_admin_may_not_remove_owner_even_with_another_owner() -> None:
    with pytest.raises(AppError) as excinfo:
        authorize_membership_change("admin", "owner", None, owner_count=2, scope="project")
    _assert_error(
        excinfo.value,
        code="forbidden",
        status=403,
        message="You do not have permission to perform this action.",
    )


def test_workspace_scope_names_the_workspace() -> None:
    with pytest.raises(AppError) as excinfo:
        authorize_membership_change("owner", "owner", "admin", owner_count=1, scope="workspace")
    _assert_error(
        excinfo.value,
        code="last_owner",
        status=409,
        message="A workspace must keep at least one owner.",
    )


@pytest.mark.parametrize("actor_role", [None, "superuser"])
def test_unknown_actor_role_is_forbidden(actor_role: str | None) -> None:
    with pytest.raises(AppError) as excinfo:
        authorize_membership_change(actor_role, None, "member", owner_count=0, scope="project")
    _assert_error(
        excinfo.value,
        code="forbidden",
        status=403,
        message="You do not have permission to perform this action.",
    )


def test_owner_no_change_is_not_blocked_by_single_owner() -> None:
    authorize_membership_change("owner", "owner", "owner", owner_count=1, scope="project")
