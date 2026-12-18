"""Slug service: derivation/collision behaviour and the API shim ratchet."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.slugs import (
    project_slug_taken,
    slugify,
    unique_project_slug,
    unique_workspace_slug,
    workspace_slug_taken,
)


class _FakeScalars:
    def __init__(self, values: list[str]) -> None:
        self._values = values

    def all(self) -> list[str]:
        return self._values


class _FakeSession:
    """Only the two read methods the slug queries use."""

    def __init__(self, values: list[str] | None = None, scalar: object = None) -> None:
        self.values = values or []
        self.scalar_value = scalar
        self.statements: list[object] = []

    async def scalars(self, statement: object) -> _FakeScalars:
        self.statements.append(statement)
        return _FakeScalars(self.values)

    async def scalar(self, statement: object) -> object:
        self.statements.append(statement)
        return self.scalar_value

    def as_session(self) -> AsyncSession:
        """The fake implements only the two read methods; narrow it for mypy."""
        return cast(AsyncSession, self)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Hello World", "hello-world"),
        ("  --Weird__Name!! ", "weird-name"),
        ("!!!", "untitled"),
        ("Ünïcode Näme", "n-code-n-me"),
    ],
)
def test_slugify_is_ascii_lowercase_hyphenated(value: str, expected: str) -> None:
    assert slugify(value) == expected


def test_slugify_truncates_to_150_characters() -> None:
    assert slugify("A" * 400) == "a" * 150


@pytest.mark.parametrize(
    ("taken", "expected"),
    [([], "base"), (["base"], "base-2"), (["base", "base-2"], "base-3"), (["base-2"], "base")],
)
async def test_unique_workspace_slug_allocates_the_first_free_suffix(
    taken: list[str], expected: str
) -> None:
    assert await unique_workspace_slug(_FakeSession(values=taken).as_session(), "base") == expected


async def test_unique_helpers_keep_the_suffix_within_the_length_limit() -> None:
    base = "a" * 150
    assert (
        await unique_workspace_slug(_FakeSession(values=[base]).as_session(), base)
        == "a" * 148 + "-2"
    )


async def test_unique_project_slug_is_scoped_to_the_workspace() -> None:
    db = _FakeSession(values=["thing"])
    assert await unique_project_slug(db.as_session(), 7, "thing") == "thing-2"
    sql = str(db.statements[0]).lower()
    assert "from project" in sql
    assert "project.workspace_id" in sql


async def test_unique_workspace_slug_queries_the_workspace_table() -> None:
    db = _FakeSession(values=[])
    assert await unique_workspace_slug(db.as_session(), "thing") == "thing"
    assert "from workspace" in str(db.statements[0]).lower()


@pytest.mark.parametrize(("scalar", "expected"), [(1, True), (None, False)])
async def test_taken_checks_reflect_the_scalar_row(scalar: object, expected: bool) -> None:
    assert await workspace_slug_taken(_FakeSession(scalar=scalar).as_session(), "slug") is expected
    assert await project_slug_taken(_FakeSession(scalar=scalar).as_session(), 7, "slug") is expected


def test_api_module_is_a_reexport_shim() -> None:
    source = (Path(__file__).parents[1] / "app" / "api" / "slugs.py").read_text(encoding="utf-8")
    for token in [
        "sqlalchemy",
        "from app.models",
        "select(",
        "re.compile",
        "_NON_SLUG",
        "_free_slug",
        "db.scalar",
        "db.scalars",
    ]:
        assert token not in source, token
    assert "from app.services.slugs import" in source
