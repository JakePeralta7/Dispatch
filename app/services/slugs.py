"""Slug derivation, uniqueness queries and suffix allocation for workspaces and projects.

This module owns the slug rules that used to live in `app.api.slugs`: the
ASCII lowercase derivation, the taken checks and the numeric-suffix allocation
for collisions. Services and tests import these helpers directly.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project, Workspace

_NON_SLUG = re.compile(r"[^a-z0-9]+")
_MAX_LENGTH = 150


def slugify(value: str) -> str:
    """ASCII lowercase slug: runs of anything else become single hyphens."""
    slug = _NON_SLUG.sub("-", value.lower()).strip("-")
    return slug[:_MAX_LENGTH] or "untitled"


async def workspace_slug_taken(db: AsyncSession, slug: str) -> bool:
    return await db.scalar(select(Workspace.id).where(Workspace.slug == slug)) is not None


async def project_slug_taken(db: AsyncSession, workspace_id: int, slug: str) -> bool:
    return (
        await db.scalar(
            select(Project.id).where(
                Project.workspace_id == workspace_id,
                Project.slug == slug,
            )
        )
        is not None
    )


async def unique_workspace_slug(db: AsyncSession, base: str) -> str:
    """A free slug starting from *base* (``base-2``, ``base-3``, ...)."""
    taken = set(
        (await db.scalars(select(Workspace.slug).where(Workspace.slug.like(f"{base}%")))).all()
    )
    return _free_slug(base, taken)


async def unique_project_slug(db: AsyncSession, workspace_id: int, base: str) -> str:
    """A free project slug inside the workspace, starting from *base*."""
    taken = set(
        (
            await db.scalars(
                select(Project.slug).where(
                    Project.workspace_id == workspace_id,
                    Project.slug.like(f"{base}%"),
                )
            )
        ).all()
    )
    return _free_slug(base, taken)


def _free_slug(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    suffix = 2
    while True:
        candidate = f"{base[: _MAX_LENGTH - len(str(suffix)) - 1]}-{suffix}"
        if candidate not in taken:
            return candidate
        suffix += 1
