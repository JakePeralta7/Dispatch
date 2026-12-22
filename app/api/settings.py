"""Instance-admin runtime settings API (GET/PUT /api/v1/settings).

Reads return revision, section/field metadata, and non-secret values;
secrets are write-only configured booleans. PUT is all-or-nothing with
optimistic concurrency and refreshes the single-process effective
settings snapshot immediately. Both endpoints require an instance-admin
session; Bearer API tokens are refused by the existing token-forbidden
path list, and cookie-session PUT is CSRF-guarded by middleware.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import DbSession, InstanceAdminCaller
from app.config import Settings
from app.errors import AppError
from app.schemas.settings import (
    SettingsFieldRead,
    SettingsGroupRead,
    SettingsRead,
    SettingsSectionRead,
    SettingsUpdate,
    SettingsUpdateOut,
)
from app.services import security_audit
from app.services.settings import (
    SettingsSnapshot,
    get_settings_snapshot,
    load_effective_settings,
    update_settings,
)
from app.services.settings_registry import GROUP_BY_KEY, SECTIONS

router = APIRouter(tags=["settings"])

_IF_MATCH_RE = re.compile(r'^(?:W/)?"?(\d+)"?$')


def _base_settings(request: Request) -> Settings:
    base: Settings | None = getattr(request.app.state, "bootstrap_settings", None)
    if base is not None:
        return base
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def _parse_if_match(header: str | None) -> int | None:
    if not header:
        return None
    match = _IF_MATCH_RE.match(header.strip())
    if match is None:
        return None
    return int(match.group(1))


def _to_read(snapshot: SettingsSnapshot) -> SettingsRead:
    sections = [
        SettingsSectionRead(
            id=section.id,
            title=section.title,
            description=section.description,
            fields=[
                SettingsFieldRead(
                    key=field.key,
                    label=field.label,
                    description=field.description,
                    type=field.type,
                    options=list(field.options) if field.options is not None else None,
                    min=field.min,
                    max=field.max,
                    default="" if field.secret else field.default,
                    restart_required=field.restart_required,
                    secret=field.secret,
                    configured=(
                        snapshot.secret_configured.get(field.key, False)
                        if field.secret
                        else field.key in snapshot.stored_keys
                    ),
                    group=group.id if (group := GROUP_BY_KEY.get(field.key)) else None,
                    advanced=group.advanced if group else False,
                )
                for field in section.fields
            ],
            # Additive group layer: sections -> groups -> fields. Old clients
            # keep reading the flat field list; the anchor is the UI deep link.
            groups=[
                SettingsGroupRead(
                    id=group.id,
                    title=group.title,
                    description=group.description,
                    advanced=group.advanced,
                    visible_when=dict(group.visible_when) or None,
                    note=group.note or None,
                    anchor=f"settings-{section.id}-{group.id}",
                )
                for group in section.groups
            ],
        )
        for section in SECTIONS
    ]
    values: dict[str, Any] = dict(snapshot.values)
    for key, configured in snapshot.secret_configured.items():
        values[f"{key}_configured"] = configured
    return SettingsRead(revision=snapshot.revision, sections=sections, values=values)


@router.get("/settings", response_model=SettingsRead)
async def read_settings(db: DbSession, current: InstanceAdminCaller) -> SettingsRead:
    """Admin view of runtime settings metadata, values, and revision."""
    snapshot = await get_settings_snapshot(db)
    return _to_read(snapshot)


@router.put("/settings", response_model=SettingsUpdateOut)
async def write_settings(
    payload: SettingsUpdate,
    request: Request,
    db: DbSession,
    current: InstanceAdminCaller,
) -> SettingsUpdateOut:
    """Validate and save runtime settings atomically (admin + CSRF)."""
    expected_revision = payload.expected_revision
    if expected_revision is None:
        expected_revision = _parse_if_match(request.headers.get("if-match"))
        if expected_revision is None:
            raise AppError(
                "validation_error",
                "Request validation failed.",
                422,
                fields={
                    "expected_revision": [
                        "Provide expected_revision in the body or a numeric If-Match header."
                    ]
                },
            )
    base = _base_settings(request)
    result = await update_settings(
        db,
        expected_revision=expected_revision,
        raw_values=payload.values,
        actor_user_id=current.user.id,
        settings_key=base.settings_key,
    )
    await security_audit.record_security_event(
        db,
        security_audit.SETTINGS_UPDATE,
        "success",
        user_id=current.user.id,
        actor_id=current.user.id,
        request=request,
        detail={"revision": result.revision, "changed": result.changed_keys},
    )
    await db.commit()
    # Single-replica design: refresh the in-process effective snapshot so
    # request-scoped consumers (OIDC, cookies, proxies, upload cap) update
    # immediately; startup-only fields remain flagged restart_required.
    request.app.state.settings = await load_effective_settings(db, base)
    snapshot = result.snapshot
    read = _to_read(snapshot)
    return SettingsUpdateOut(
        revision=read.revision,
        sections=read.sections,
        values=read.values,
        restart_required=result.restart_required,
    )
