"""storage-sweep CLI via subprocess: dry run, --delete, pruning, referenced kept."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attachment, utcnow
from tests.api_helpers import (
    create_seeded_project,
    create_task,
    create_user,
    create_workspace,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


async def _run_sweep(database_url: str, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "DISPATCH_ATTACHMENT_DIR": str(root),
    }
    return await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "app.cli", "storage-sweep", *args],
        cwd=str(_REPO_ROOT),
        env=env,
        input="",  # a pipe (not DEVNULL): stdin.isatty() is False for pipes
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


async def _seed_attachments(db: AsyncSession) -> None:
    """One live attachment, one soft-deleted row; files are laid out by caller."""
    user = await create_user(db, "sweep-user")
    workspace = await create_workspace(db)
    project, _board, todo, _doing, _done = await create_seeded_project(db, workspace)
    task = await create_task(db, project, todo, user)
    db.add_all(
        [
            Attachment(
                task_id=task.id,
                uploaded_by=user.id,
                filename="keep.txt",
                content_type="text/plain",
                size_bytes=5,
                sha256="a" * 64,
                storage_key="keepdir/keep.txt",
            ),
            Attachment(
                task_id=task.id,
                uploaded_by=user.id,
                filename="gone.txt",
                content_type="text/plain",
                size_bytes=5,
                sha256="b" * 64,
                storage_key="gonedir/gone.txt",
                deleted_at=utcnow(),
            ),
        ]
    )
    await db.commit()


def _layout(root: Path) -> None:
    """Referenced object, soft-deleted row's object, true orphans, empty dir."""
    (root / "keepdir").mkdir(parents=True)
    (root / "keepdir" / "keep.txt").write_bytes(b"keep!")
    (root / "gonedir").mkdir(parents=True)
    (root / "gonedir" / "gone.txt").write_bytes(b"gone!")
    (root / "orphandir" / "nested").mkdir(parents=True)
    (root / "orphandir" / "orphan.txt").write_bytes(b"orphan")
    (root / "orphandir" / "nested" / "deep.txt").write_bytes(b"deep")
    (root / "emptydir").mkdir(parents=True)


# Candidates: gonedir/gone.txt (5) + orphandir/orphan.txt (6) +
# orphandir/nested/deep.txt (4) = 3 candidates, 15 bytes. The referenced
# keepdir/keep.txt is never a candidate.


async def test_storage_sweep_dry_run_lists_candidates_and_deletes_nothing(
    database_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    _layout(root)

    result = await _run_sweep(database_url, root)
    assert result.returncode == 0, result.stderr
    assert "gonedir/gone.txt" in result.stdout  # soft-deleted row's object
    assert "orphandir/orphan.txt" in result.stdout  # true orphan
    assert "orphandir/nested/deep.txt" in result.stdout
    assert "keepdir/keep.txt" not in result.stdout  # referenced objects stay unlisted
    assert "3 candidate(s)" in result.stdout
    assert "15 bytes" in result.stdout
    # Dry run deletes nothing.
    assert (root / "keepdir" / "keep.txt").is_file()
    assert (root / "gonedir" / "gone.txt").is_file()
    assert (root / "orphandir" / "orphan.txt").is_file()
    assert (root / "orphandir" / "nested" / "deep.txt").is_file()


async def test_storage_sweep_delete_removes_only_candidates_and_prunes(
    database_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    _layout(root)

    result = await _run_sweep(database_url, root, "--delete")
    assert result.returncode == 0, result.stderr
    assert "3 candidate(s)" in result.stdout
    # Referenced object survives; candidates are gone.
    assert (root / "keepdir" / "keep.txt").is_file()
    assert not (root / "gonedir" / "gone.txt").exists()
    assert not (root / "orphandir" / "orphan.txt").exists()
    assert not (root / "orphandir" / "nested" / "deep.txt").exists()
    # Directories left empty are pruned; the referenced dir stays.
    assert not (root / "gonedir").exists()
    assert not (root / "orphandir").exists()
    assert not (root / "emptydir").exists()
    assert (root / "keepdir").is_dir()


async def test_storage_sweep_missing_root_is_an_empty_sweep(
    database_url: str, tmp_path: Path
) -> None:
    result = await _run_sweep(database_url, tmp_path / "does-not-exist")
    assert result.returncode == 0, result.stderr
    assert "0 candidate(s)" in result.stdout
