"""Characterization and ratchet tests for instance-admin user management.

The admin router must stay a thin HTTP translation layer. These tests pin
the pure last-admin decision and forbid SQL, locks, commits, password
policy/hashing, model construction, schema mapping, session revocation and
error construction from returning to `app/api/admin_users.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.errors import AppError
from app.schemas.admin_users import AdminUserCreate, AdminUserPatch
from app.services.admin_users import (
    create_user,
    effective_admin,
    patch_user,
    would_remove_last_admin,
)
from tests.api_helpers import create_user as seed_user
from tests.auth_helpers import STRONG_PASSWORD
from tests.conftest import database_url_configured

ROOT = Path(__file__).resolve().parents[1]
ROUTER = ROOT / "app" / "api" / "admin_users.py"
SERVICE = ROOT / "app" / "services" / "admin_users.py"

# --- pure last-admin decision matrix (no DB, no HTTP) ------------------------


def test_effective_admin_matrix() -> None:
    assert effective_admin(is_instance_admin=False, is_disabled=False) is False
    assert effective_admin(is_instance_admin=True, is_disabled=True) is False
    assert effective_admin(is_instance_admin=True, is_disabled=False) is True


def test_would_remove_last_admin_matrix() -> None:
    def decide(**overrides: object) -> bool:
        values: dict[str, object] = {
            "target_is_admin": True,
            "target_is_disabled": False,
            "new_is_admin": False,
            "new_is_disabled": False,
            "other_effective_admins": 0,
        }
        values.update(overrides)
        return would_remove_last_admin(**values)  # type: ignore[arg-type]

    assert decide() is True
    assert decide(other_effective_admins=1) is False
    assert decide(new_is_admin=True) is False
    assert decide(target_is_admin=False) is False
    assert decide(target_is_disabled=True) is False


# --- router ratchet (source scan) --------------------------------------------

FORBIDDEN_ROUTER_TOKENS = (
    "select(",
    "func.count",
    "db.commit",
    "db.rollback",
    "db.scalar",
    "db.get",
    "db.add",
    "with_for_update",
    "acquire_setup_lock",
    "load_user_locked",
    "validate_password_policy",
    "hash_password",
    "revoke_user_sessions",
    "IntegrityError",
    "User(",
    "user_read(",
    "conflict(",
    "not_found(",
)
REMOVED_HELPERS = ("_other_effective_admin_count", "_load_user", "_load_user_locked")


def test_admin_router_holds_no_user_management_logic() -> None:
    source = ROUTER.read_text(encoding="utf-8")
    assert [token for token in FORBIDDEN_ROUTER_TOKENS if token in source] == []
    assert [helper for helper in REMOVED_HELPERS if helper in source] == []


# --- single owner for the admin error codes ----------------------------------

#: `app/api/setup.py` is the separate first-access creation path and is not
#: part of this slice; the admin surface must never construct these codes.
CODE_OWNER_BASELINE = {SERVICE, ROOT / "app" / "api" / "setup.py"}
ADMIN_ERROR_CODES = ("last_admin", "username_taken", "email_taken")


def _files_quoting(code: str) -> set[Path]:
    quoted = f'"{code}"'
    return {
        path for path in (ROOT / "app").rglob("*.py") if quoted in path.read_text(encoding="utf-8")
    }


def test_admin_error_codes_have_a_single_owner() -> None:
    for code in ADMIN_ERROR_CODES:
        owners = _files_quoting(code)
        assert ROUTER not in owners, code
        assert SERVICE in owners, code
        assert owners <= CODE_OWNER_BASELINE, (code, sorted(str(path) for path in owners))


# --- DB-backed service behaviour ---------------------------------------------

needs_database = pytest.mark.skipif(
    not database_url_configured(),
    reason="DB-backed service checks run in CI, where DISPATCH_TEST_DATABASE_URL is set",
)


@needs_database
async def test_service_guards_last_admin_and_duplicate_username(db_session) -> None:
    admin_a = await seed_user(db_session, "admin-a", is_instance_admin=True)
    admin_b = await seed_user(db_session, "admin-b", is_instance_admin=True)
    await seed_user(db_session, "plain")

    created = await create_user(
        db_session,
        AdminUserCreate(username="new-user", display_name="New User", password=STRONG_PASSWORD),
    )
    assert created.username == "new-user"
    assert created.is_disabled is False

    with pytest.raises(AppError) as duplicate:
        await create_user(
            db_session,
            AdminUserCreate(username="new-user", display_name="Other", password=STRONG_PASSWORD),
        )
    assert duplicate.value.code == "username_taken"

    demoted = await patch_user(db_session, admin_a.id, AdminUserPatch(is_instance_admin=False))
    assert demoted.is_instance_admin is False

    with pytest.raises(AppError) as last_admin:
        await patch_user(db_session, admin_b.id, AdminUserPatch(is_instance_admin=False))
    assert last_admin.value.code == "last_admin"
