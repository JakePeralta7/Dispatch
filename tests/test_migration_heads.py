"""Service-free guard: the Alembic history has a single linear head."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _script_directory(script_location: Path) -> ScriptDirectory:
    cfg = Config()
    cfg.set_main_option("script_location", str(script_location))
    return ScriptDirectory.from_config(cfg)


def _assert_single_head(script_location: Path) -> None:
    heads = _script_directory(script_location).get_heads()
    assert len(heads) == 1, f"expected a single Alembic head, got {heads}"


def test_migration_history_has_single_head() -> None:
    _assert_single_head(_REPO_ROOT / "alembic")


def test_single_head_guard_fails_on_a_two_head_tree(tmp_path: Path) -> None:
    # Copy the real migration tree to a temp dir and add a second root
    # revision there; the repo's alembic/versions/ stays untouched.
    script_location = tmp_path / "alembic"
    shutil.copytree(
        _REPO_ROOT / "alembic",
        script_location,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (script_location / "versions" / "9999_two_head_fixture.py").write_text(
        '"""Two-head fixture migration (temp copy only)."""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "from collections.abc import Sequence\n"
        "\n"
        'revision: str = "9999_two_head_fixture"\n'
        "down_revision: str | None = None\n"
        "branch_labels: str | Sequence[str] | None = None\n"
        "depends_on: str | Sequence[str] | None = None\n"
        "\n"
        "\n"
        "def upgrade() -> None:\n"
        "    pass\n"
        "\n"
        "\n"
        "def downgrade() -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )

    heads = _script_directory(script_location).get_heads()
    assert len(heads) == 2
    with pytest.raises(AssertionError, match="expected a single Alembic head"):
        _assert_single_head(script_location)
