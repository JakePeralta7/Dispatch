"""Project/workspace service extraction: thin routers, DB-backed services.

The routers are ratcheted to pure HTTP translation (no SQL, commits, model
construction or authorization), and the services are exercised directly
against Postgres when DISPATCH_TEST_DATABASE_URL is set.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.errors import AppError
from app.models import Workspace
from app.schemas.projects import ProjectCreate
from app.schemas.workspaces import WorkspaceCreate
from app.services import projects as project_service
from app.services import workspaces as workspace_service
from tests.api_helpers import add_workspace_member, create_user
from tests.conftest import database_url_configured

ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROUTER = ROOT / "app" / "api" / "projects.py"
WORKSPACE_ROUTER = ROOT / "app" / "api" / "workspaces.py"
PROJECT_SERVICE = ROOT / "app" / "services" / "projects.py"
WORKSPACE_SERVICE = ROOT / "app" / "services" / "workspaces.py"

FORBIDDEN_ROUTER_TOKENS = (
    "select(",
    "db.commit",
    "db.rollback",
    "db.scalar",
    "db.get",
    "db.add",
    "db.execute",
    "with_for_update",
    "IntegrityError",
    "Project(",
    "ProjectMember(",
    "Workspace(",
    "WorkspaceMember(",
    "require_",
    "authorize_membership_change",
    "visible_project",
    "project_read(",
    "workspace_read(",
)


def test_routers_are_thin_adapters() -> None:
    for router, service_module in (
        (PROJECT_ROUTER, "project_service"),
        (WORKSPACE_ROUTER, "workspace_service"),
    ):
        source = router.read_text(encoding="utf-8")
        assert [token for token in FORBIDDEN_ROUTER_TOKENS if token in source] == [], router
        assert f"await {service_module}." in source, router


def test_services_import_no_http_types() -> None:
    for service in (PROJECT_SERVICE, WORKSPACE_SERVICE):
        source = service.read_text(encoding="utf-8")
        for token in ("fastapi", "starlette", "app.api"):
            assert token not in source, (service, token)


needs_database = pytest.mark.skipif(
    not database_url_configured(),
    reason="DB-backed service checks run in CI, where DISPATCH_TEST_DATABASE_URL is set",
)


@needs_database
async def test_workspace_service_creates_owner_and_scopes_reads(db_session) -> None:
    creator = await create_user(db_session, "ws-creator")
    outsider = await create_user(db_session, "ws-outsider")

    created = await workspace_service.create_workspace(
        db_session, creator, WorkspaceCreate(name="Service WS")
    )
    assert created.role == "owner"
    assert created.slug == "service-ws"

    listed = await workspace_service.list_workspaces(db_session, creator)
    assert [item.id for item in listed.items] == [created.id]
    assert (await workspace_service.get_workspace(db_session, creator, created.id)).id == created.id

    with pytest.raises(AppError) as hidden:
        await workspace_service.get_workspace(db_session, outsider, created.id)
    assert hidden.value.status == 404


@needs_database
async def test_project_service_seeds_creation_and_enforces_visibility(db_session) -> None:
    owner = await create_user(db_session, "prj-owner")
    member = await create_user(db_session, "prj-member")
    workspace = await workspace_service.create_workspace(
        db_session, owner, WorkspaceCreate(name="Project WS")
    )
    workspace_row = await db_session.get(Workspace, workspace.id)
    assert workspace_row is not None
    await add_workspace_member(db_session, workspace_row, member, "member")

    created = await project_service.create_project(
        db_session, owner, workspace.id, ProjectCreate(name="Seeded", key_prefix="seed")
    )
    assert created.key_prefix == "SEED"
    # A workspace owner is an effective project admin, never project owner.
    assert created.role == "admin"

    visible = await project_service.list_workspace_projects(db_session, owner, workspace.id)
    assert [item.id for item in visible.items] == [created.id]
    mine = await project_service.list_my_projects(db_session, owner)
    assert [item.id for item in mine.items] == [created.id]

    # A plain workspace member sees nothing until a project membership exists.
    assert (
        await project_service.list_workspace_projects(db_session, member, workspace.id)
    ).items == []
    with pytest.raises(AppError) as hidden:
        await project_service.get_project(db_session, member, created.id)
    assert hidden.value.status == 404
