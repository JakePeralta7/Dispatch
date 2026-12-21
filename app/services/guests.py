"""Workspace guests (E19): invite, grant, list and revoke external collaborators.

A guest is a WorkspaceMember with role "guest" -- a real membership row, so
the existing invite/accept/remove plumbing applies -- but the role ranks below
viewer at the workspace and the authz cap keeps their project role at
commenter. Data access is therefore exactly the explicit ProjectMember grants:
viewer for read-only, commenter for read plus commenting. Grants are only
created, changed or removed through these admin-only functions; creating a
project or changing membership never adds a guest.

Every lifecycle step writes a security audit event (invite, update, revoke,
accept) with no credential material.
"""

from __future__ import annotations

from urllib.parse import quote

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import load_user_locked
from app.config import Settings
from app.errors import AppError, conflict, not_found, validation_error
from app.models import (
    Project,
    ProjectMember,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.schemas.common import Items
from app.schemas.workspaces import (
    GuestAccess,
    GuestCreate,
    GuestPatch,
    GuestProjectGrantRead,
    GuestRead,
)
from app.services import security_audit
from app.services.authz import GUEST_ROLE, cap_guest_project_role, require_workspace_role
from app.services.email import EmailSendError, enqueue_email
from app.services.email_templates import render_email
from app.services.notification_preferences import INVITATION_TTL, issue_action_token
from app.services.pagination import paginate

#: A guest may hold at most this many project grants (bounded invite payloads).
MAX_GUEST_PROJECT_GRANTS = 100


def _access_for_role(role: str) -> GuestAccess:
    return "comment" if role == "commenter" else "read"


def _role_for_access(access: GuestAccess) -> str:
    return "commenter" if access == "comment" else "viewer"


async def _guest_membership(
    db: AsyncSession, workspace: Workspace, user_id: int
) -> WorkspaceMember:
    """The guest membership row, or a uniform 404 for absent/non-guest users."""
    member = await db.get(WorkspaceMember, (workspace.id, user_id))
    if member is None or member.role != GUEST_ROLE:
        raise not_found("Guest")
    return member


async def _grant_rows(
    db: AsyncSession, workspace_id: int, user_ids: list[int]
) -> dict[int, list[GuestProjectGrantRead]]:
    """Project grants per guest, reading only this workspace's projects."""
    grouped: dict[int, list[GuestProjectGrantRead]] = {user_id: [] for user_id in user_ids}
    if not user_ids:
        return grouped
    rows = await db.execute(
        select(ProjectMember, Project)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(
            ProjectMember.user_id.in_(user_ids),
            Project.workspace_id == workspace_id,
            Project.deleted_at.is_(None),
        )
        .order_by(Project.name, Project.id)
    )
    for member, project in rows.all():
        capped = cap_guest_project_role(GUEST_ROLE, member.role) or "viewer"
        if capped not in ("viewer", "commenter"):
            capped = "viewer"
        grouped.setdefault(member.user_id, []).append(
            GuestProjectGrantRead(
                project_id=project.id,
                project_name=project.name,
                project_key=project.key_prefix,
                access=_access_for_role(capped),
                role=capped,  # type: ignore[arg-type]
            )
        )
    return grouped


async def _guest_read(
    db: AsyncSession, workspace: Workspace, member: WorkspaceMember, user: User
) -> GuestRead:
    grants = await _grant_rows(db, workspace.id, [user.id])
    return GuestRead(
        workspace_id=workspace.id,
        user_id=user.id,
        username=user.username,
        display_name=user.display_name,
        project_grants=grants.get(user.id, []),
        created_at=member.created_at,
        updated_at=member.updated_at,
    )


async def _validate_grants(db: AsyncSession, workspace: Workspace, grants: list) -> dict[int, str]:
    """project_id -> project role, rejecting duplicates and foreign projects."""
    if len(grants) > MAX_GUEST_PROJECT_GRANTS:
        raise validation_error(
            "too_many_grants",
            "Too many project grants.",
            "project_grants",
            f"At most {MAX_GUEST_PROJECT_GRANTS} projects per guest.",
        )
    wanted: dict[int, str] = {}
    for grant in grants:
        if grant.project_id in wanted:
            raise validation_error(
                "duplicate_grant",
                "A project is granted twice.",
                "project_grants",
                "Send each project once.",
            )
        project = await db.get(Project, grant.project_id)
        if (
            project is None
            or project.workspace_id != workspace.id
            or project.deleted_at is not None
        ):
            raise validation_error(
                "invalid_project_grant",
                "That project is not part of this workspace.",
                "project_grants",
                "Grant only live projects of this workspace.",
            )
        wanted[project.id] = _role_for_access(grant.access)
    return wanted


async def _replace_grants(
    db: AsyncSession,
    workspace: Workspace,
    member: WorkspaceMember,
    wanted: dict[int, str],
) -> None:
    """Set exactly the wanted grants for one guest inside this workspace."""
    project_ids = select(Project.id).where(Project.workspace_id == workspace.id)
    await db.execute(
        delete(ProjectMember).where(
            ProjectMember.user_id == member.user_id,
            ProjectMember.project_id.in_(project_ids),
        )
    )
    for project_id, role in wanted.items():
        db.add(ProjectMember(project_id=project_id, user_id=member.user_id, role=role))
    # The grants live in another table, so the membership row's onupdate never
    # fires: stamp it explicitly or GuestRead.updated_at (and the MCP
    # expected_updated_at check built on it) cannot see grant changes.
    member.updated_at = utcnow()


async def list_guests(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[GuestRead]:
    """Guests of one workspace with their grants (workspace admin+)."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    rows = await db.execute(
        paginate(
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == workspace.id,
                WorkspaceMember.role == GUEST_ROLE,
            )
            .order_by(User.display_name, User.username),
            limit=limit,
            offset=offset,
        )
    )
    pairs = rows.all()
    grants = await _grant_rows(db, workspace.id, [member.user_id for member, _ in pairs])
    return Items(
        items=[
            GuestRead(
                workspace_id=workspace.id,
                user_id=member_user.id,
                username=member_user.username,
                display_name=member_user.display_name,
                project_grants=grants.get(member_user.id, []),
                created_at=member.created_at,
                updated_at=member.updated_at,
            )
            for member, member_user in pairs
        ]
    )


async def get_guest(db: AsyncSession, user: User, workspace_id: int, user_id: int) -> GuestRead:
    """One guest with grants (workspace admin+)."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    member = await _guest_membership(db, workspace, user_id)
    guest_user = await db.get(User, user_id)
    if guest_user is None:
        raise not_found("Guest")
    return await _guest_read(db, workspace, member, guest_user)


async def _queue_invitation(db: AsyncSession, settings: Settings | None, invited: User) -> None:
    """Queue the existing invitation email for a passwordless guest-to-be."""
    if settings is None or not settings.email_configured:
        raise AppError(
            "email_not_configured",
            "Email is not enabled or SMTP is not configured.",
            409,
        )
    locked = await load_user_locked(db, user_id=invited.id)
    if locked is None or locked.is_disabled:
        raise not_found("User")
    if locked.password_hash is not None:
        raise conflict(
            "user_has_password",
            "This user already has a password. Use the password reset flow instead.",
        )
    if not locked.email:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "email",
            "The user has no email address.",
        )
    token, expires_at = await issue_action_token(
        db, user_id=locked.id, purpose="invitation", ttl=INVITATION_TTL
    )
    base = settings.public_base_url.strip().rstrip("/")
    rendered = render_email(
        "invitation",
        {
            "invitation_url": f"{base}/accept-invitation#token={quote(token)}",
            "expires_at": expires_at.strftime("%Y-%m-%d %H:%M UTC"),
        },
    )
    try:
        await enqueue_email(
            db,
            to_address=locked.email,
            rendered=rendered,
            user_id=locked.id,
            max_attempts=settings.scheduler_max_attempts,
        )
    except EmailSendError:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "email",
            "The user's stored email address is not a valid recipient.",
        ) from None


async def invite_guest(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    payload: GuestCreate,
    *,
    settings: Settings | None = None,
) -> GuestRead:
    """Make an existing user a guest with explicit grants (workspace admin+).

    A user who is already a non-guest workspace member is a conflict: convert
    by removing that membership first, so a normal member can never be
    silently downgraded (or a guest silently upgraded).
    """
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    invited = await db.get(User, payload.user_id)
    if invited is None or invited.is_disabled:
        raise not_found("User")
    wanted = await _validate_grants(db, workspace, payload.project_grants)
    member = await db.get(WorkspaceMember, (workspace.id, invited.id))
    if member is not None and member.role != GUEST_ROLE:
        raise conflict("member_exists", "That user is already a workspace member.")
    if payload.send_invitation:
        # Validate and queue before committing the membership, so a bad
        # invitation cannot leave a half-invited guest behind.
        await _queue_invitation(db, settings, invited)
    if member is None:
        member = WorkspaceMember(workspace_id=workspace.id, user_id=invited.id, role=GUEST_ROLE)
        db.add(member)
    await _replace_grants(db, workspace, member, wanted)
    await security_audit.record_security_event(
        db,
        security_audit.GUEST_INVITE,
        "success",
        user_id=invited.id,
        actor_id=user.id,
        detail={
            "workspace_id": workspace.id,
            "project_ids": sorted(wanted),
            "access": {str(pid): _access_for_role(role) for pid, role in sorted(wanted.items())},
        },
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict("member_exists", "That user is already a workspace member.") from None
    await db.refresh(member)
    return await _guest_read(db, workspace, member, invited)


async def update_guest(
    db: AsyncSession, user: User, workspace_id: int, user_id: int, payload: GuestPatch
) -> GuestRead:
    """Replace a guest's project grants (workspace admin+)."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    member = await _guest_membership(db, workspace, user_id)
    guest_user = await db.get(User, user_id)
    if guest_user is None:
        raise not_found("Guest")
    wanted = await _validate_grants(db, workspace, payload.project_grants)
    await _replace_grants(db, workspace, member, wanted)
    await security_audit.record_security_event(
        db,
        security_audit.GUEST_UPDATE,
        "success",
        user_id=user_id,
        actor_id=user.id,
        detail={"workspace_id": workspace.id, "project_ids": sorted(wanted)},
    )
    await db.commit()
    await db.refresh(member)
    return await _guest_read(db, workspace, member, guest_user)


async def grant_project(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    user_id: int,
    project_id: int,
    access: GuestAccess,
) -> GuestRead:
    """Grant one project to a guest (workspace admin+), idempotent upsert."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    member = await _guest_membership(db, workspace, user_id)
    guest_user = await db.get(User, user_id)
    if guest_user is None:
        raise not_found("Guest")
    project = await db.get(Project, project_id)
    if project is None or project.workspace_id != workspace.id or project.deleted_at is not None:
        raise not_found("Project")
    role = _role_for_access(access)
    existing = await db.get(ProjectMember, (project.id, user_id))
    if existing is None:
        db.add(ProjectMember(project_id=project.id, user_id=user_id, role=role))
    else:
        existing.role = role
    member.updated_at = utcnow()
    await security_audit.record_security_event(
        db,
        security_audit.GUEST_UPDATE,
        "success",
        user_id=user_id,
        actor_id=user.id,
        detail={"workspace_id": workspace.id, "project_ids": [project.id], "access": access},
    )
    await db.commit()
    await db.refresh(member)
    return await _guest_read(db, workspace, member, guest_user)


async def revoke_project(
    db: AsyncSession, user: User, workspace_id: int, user_id: int, project_id: int
) -> None:
    """Remove one project grant from a guest (workspace admin+, idempotent)."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    member = await _guest_membership(db, workspace, user_id)
    project = await db.get(Project, project_id)
    if project is None or project.workspace_id != workspace.id:
        raise not_found("Project")
    existing = await db.get(ProjectMember, (project.id, user_id))
    if existing is not None:
        await db.delete(existing)
        member.updated_at = utcnow()
        await security_audit.record_security_event(
            db,
            security_audit.GUEST_UPDATE,
            "success",
            user_id=user_id,
            actor_id=user.id,
            detail={"workspace_id": workspace.id, "project_ids": [project.id], "removed": True},
        )
        await db.commit()


async def revoke_guest(db: AsyncSession, user: User, workspace_id: int, user_id: int) -> None:
    """Remove a guest from the workspace and every grant (workspace admin+)."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    member = await _guest_membership(db, workspace, user_id)
    project_ids = select(Project.id).where(Project.workspace_id == workspace.id)
    await db.execute(
        delete(ProjectMember).where(
            ProjectMember.user_id == user_id,
            ProjectMember.project_id.in_(project_ids),
        )
    )
    await db.delete(member)
    await security_audit.record_security_event(
        db,
        security_audit.GUEST_REVOKE,
        "success",
        user_id=user_id,
        actor_id=user.id,
        detail={"workspace_id": workspace.id},
    )
    await db.commit()


async def record_guest_acceptance(db: AsyncSession, user_id: int, *, commit: bool = False) -> int:
    """Audit an invitation acceptance for every workspace where the user is a guest.

    Called by the existing invitation-accept flow, so a guest's first password
    setup is visible on the security surfaces. Returns the number of rows.
    """
    workspace_ids = (
        await db.scalars(
            select(WorkspaceMember.workspace_id).where(
                WorkspaceMember.user_id == user_id,
                WorkspaceMember.role == GUEST_ROLE,
            )
        )
    ).all()
    for workspace_id in workspace_ids:
        await security_audit.record_security_event(
            db,
            security_audit.GUEST_ACCEPT,
            "success",
            user_id=user_id,
            detail={"workspace_id": workspace_id},
        )
    if commit and workspace_ids:
        await db.commit()
    return len(workspace_ids)


__all__ = [
    "MAX_GUEST_PROJECT_GRANTS",
    "get_guest",
    "grant_project",
    "invite_guest",
    "list_guests",
    "record_guest_acceptance",
    "revoke_guest",
    "revoke_project",
    "update_guest",
]
