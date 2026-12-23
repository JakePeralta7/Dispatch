"""Assemble the domain routers into the single ``/api/v1`` API router."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import (
    admin_users,
    approvals,
    attachments,
    auth,
    automations,
    boards,
    comments,
    custom_fields,
    dashboards,
    email_admin,
    export,
    forms,
    goals,
    guests,
    inbox,
    mfa,
    notifications,
    oidc,
    overview,
    password_reset,
    project_import,
    projects,
    push,
    recurrence,
    saved_filters,
    scheduler,
    search,
    security_audit,
    sessions,
    settings,
    setup,
    sharing,
    statuses,
    tasks,
    templates,
    time_tracking,
    tokens,
    webhooks,
    workload,
    workspaces,
)

api_router = APIRouter()
api_router.include_router(workspaces.router)
api_router.include_router(projects.router)
api_router.include_router(custom_fields.router)
api_router.include_router(statuses.router)
api_router.include_router(boards.router)
api_router.include_router(tasks.router)
api_router.include_router(approvals.router)
api_router.include_router(templates.router)
api_router.include_router(forms.router)
api_router.include_router(sharing.router)
api_router.include_router(guests.router)
api_router.include_router(comments.router)
api_router.include_router(attachments.router)
api_router.include_router(search.router)
api_router.include_router(saved_filters.router)
api_router.include_router(dashboards.router)
api_router.include_router(goals.router)
api_router.include_router(time_tracking.router)
api_router.include_router(inbox.router)
api_router.include_router(notifications.router)
api_router.include_router(push.router)
api_router.include_router(overview.router)
api_router.include_router(export.router)
api_router.include_router(project_import.router)
api_router.include_router(tokens.router)
api_router.include_router(auth.router)
api_router.include_router(mfa.router)
api_router.include_router(sessions.router)
api_router.include_router(password_reset.router)
api_router.include_router(oidc.router)
api_router.include_router(setup.router)
api_router.include_router(admin_users.router)
api_router.include_router(settings.router)
api_router.include_router(security_audit.router)
api_router.include_router(recurrence.router)
api_router.include_router(scheduler.router)
api_router.include_router(webhooks.router)
api_router.include_router(workload.router)
api_router.include_router(email_admin.router)
api_router.include_router(automations.router)
