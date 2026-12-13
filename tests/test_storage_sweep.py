"""storage-sweep CLI: grace period, .part- exclusion, symlink safety, failures."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import _collect_objects, _resolve_inside_root, _storage_sweep
from app.models import Attachment, utcnow
from tests.api_helpers import (
    create_seeded_project,
    create_task,
    create_user,
    create_workspace,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_OLD_SECONDS = 2 * 3600  # safely beyond the default 1h grace
_RECENT_SECONDS = 60  # safely inside it


def _age(path: Path, seconds_ago: float) -> None:
    when = time.time() - seconds_ago
    os.utime(path, (when, when))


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


def _write(root: Path, rel: str, content: bytes, seconds_ago: float = _OLD_SECONDS) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    _age(path, seconds_ago)
    return path


def _layout(root: Path) -> None:
    """Referenced object, soft-deleted row's object, true orphans, empty dir."""
    _write(root, "keepdir/keep.txt", b"keep!")
    _write(root, "gonedir/gone.txt", b"gone!")
    _write(root, "orphandir/orphan.txt", b"orphan")
    _write(root, "orphandir/nested/deep.txt", b"deep")
    (root / "emptydir").mkdir(parents=True)


# Candidates in _layout: gonedir/gone.txt (5) + orphandir/orphan.txt (6) +
# orphandir/nested/deep.txt (4) = 3 candidates, 15 bytes. The referenced
# keepdir/keep.txt is never a candidate.


async def test_storage_sweep_dry_run_lists_old_candidates_and_deletes_nothing(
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
    assert "0 recent (skipped by grace)" in result.stdout
    assert "0 in-progress (.part-) excluded" in result.stdout
    # Dry run deletes nothing.
    assert (root / "keepdir" / "keep.txt").is_file()
    assert (root / "gonedir" / "gone.txt").is_file()
    assert (root / "orphandir" / "orphan.txt").is_file()
    assert (root / "orphandir" / "nested" / "deep.txt").is_file()


async def test_storage_sweep_delete_removes_only_old_candidates_and_prunes(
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


async def test_storage_sweep_recent_orphan_excluded_by_grace(
    database_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    _write(root, "keepdir/keep.txt", b"keep!")
    _write(root, "olddir/old.txt", b"old!")
    _write(root, "newdir/new.txt", b"new!", seconds_ago=_RECENT_SECONDS)

    dry = await _run_sweep(database_url, root)
    assert dry.returncode == 0, dry.stderr
    assert "olddir/old.txt" in dry.stdout
    assert "newdir/new.txt" not in dry.stdout
    assert "1 candidate(s)" in dry.stdout
    assert "1 recent (skipped by grace)" in dry.stdout

    deleted = await _run_sweep(database_url, root, "--delete")
    assert deleted.returncode == 0, deleted.stderr
    assert not (root / "olddir" / "old.txt").exists()
    assert (root / "newdir" / "new.txt").is_file()  # too young to sweep


async def test_storage_sweep_grace_zero_includes_recent_orphan(
    database_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    _write(root, "keepdir/keep.txt", b"keep!")
    _write(root, "newdir/new.txt", b"new!", seconds_ago=_RECENT_SECONDS)

    result = await _run_sweep(database_url, root, "--grace-hours", "0")
    assert result.returncode == 0, result.stderr
    assert "newdir/new.txt" in result.stdout
    assert "1 candidate(s)" in result.stdout
    assert "0 recent (skipped by grace)" in result.stdout


async def test_storage_sweep_part_files_excluded_even_when_old_and_grace_zero(
    database_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    _write(root, "keepdir/keep.txt", b"keep!")
    part = _write(root, "uploaddir/.part-deadbeef", b"partial")

    dry = await _run_sweep(database_url, root, "--grace-hours", "0")
    assert dry.returncode == 0, dry.stderr
    assert ".part-deadbeef" not in dry.stdout
    assert "0 candidate(s)" in dry.stdout
    assert "1 in-progress (.part-) excluded" in dry.stdout

    deleted = await _run_sweep(database_url, root, "--grace-hours", "0", "--delete")
    assert deleted.returncode == 0, deleted.stderr
    assert part.is_file()  # in-progress upload temp is never swept
    assert part.parent.is_dir()  # ...so its directory is not pruned either


async def test_storage_sweep_dry_run_counts_add_up(
    database_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    _write(root, "keepdir/keep.txt", b"keep!")  # referenced: unlisted
    _write(root, "olddir/old.txt", b"old!")  # candidate
    _write(root, "newdir/new.txt", b"new!", seconds_ago=_RECENT_SECONDS)  # recent
    _write(root, "uploaddir/.part-cafe", b"part")  # in-progress part

    result = await _run_sweep(database_url, root)
    assert result.returncode == 0, result.stderr
    # 4 files on disk = 1 referenced (never listed) + 1 candidate (listed)
    # + 1 recent + 1 part, as reported in the summary.
    assert "olddir/old.txt" in result.stdout
    for unlisted in ("keepdir/keep.txt", "newdir/new.txt", ".part-cafe"):
        assert unlisted not in result.stdout
    assert "1 candidate(s)" in result.stdout
    assert "1 recent (skipped by grace)" in result.stdout
    assert "1 in-progress (.part-) excluded" in result.stdout


async def test_storage_sweep_skips_symlinks(
    database_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    _write(root, "keepdir/keep.txt", b"keep!")
    _write(root, "olddir/old.txt", b"old!")
    outside_file = tmp_path / "outside.txt"
    outside_file.write_bytes(b"outside")
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_bytes(b"secret")
    try:
        os.symlink(outside_file, root / "link.txt")
        os.symlink(outside_dir, root / "linkdir", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable on this host: {exc}")

    result = await _run_sweep(database_url, root, "--delete")
    assert result.returncode == 0, result.stderr
    assert "link.txt" not in result.stdout
    assert "linkdir" not in result.stdout
    assert not (root / "olddir" / "old.txt").exists()  # real orphan still swept
    assert (root / "link.txt").is_symlink()  # symlink itself untouched
    assert (root / "linkdir").is_symlink()
    assert outside_file.read_bytes() == b"outside"  # targets never deleted through
    assert (outside_dir / "secret.txt").read_bytes() == b"secret"


async def test_storage_sweep_missing_root_is_an_empty_sweep(
    database_url: str, tmp_path: Path
) -> None:
    result = await _run_sweep(database_url, root=tmp_path / "does-not-exist")
    assert result.returncode == 0, result.stderr
    assert "0 candidate(s)" in result.stdout


def test_collect_objects_skips_symlink_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Symlink entries are refused even where the OS cannot create symlinks.

    The subprocess test above covers real symlinks where the host allows
    them; this in-process variant monkeypatches Path.is_symlink so the
    collection/resolution refusal logic is proven on any host.
    """
    root = tmp_path / "attachments"
    _write(root, "keepdir/keep.txt", b"keep!")
    _write(root, "olddir/old.txt", b"old!")
    _write(root, "linkdir/secret.txt", b"secret")
    _write(root, "link.txt", b"link")

    real_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        return self.name in {"link.txt", "linkdir"} or real_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    candidates, recent, part = _collect_objects(
        root, {"keepdir/keep.txt"}, grace_seconds=3600, now=time.time()
    )
    assert candidates == [("olddir/old.txt", 4)]
    assert recent == 0
    assert part == 0
    with pytest.raises(ValueError, match="symlink"):
        _resolve_inside_root(root, "linkdir/secret.txt")


async def test_storage_sweep_undeletable_entry_does_not_stop_others(
    database_url: str,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await _seed_attachments(db_session)
    root = tmp_path / "attachments"
    bad = _write(root, "d/bad.txt", b"bad!")
    good = _write(root, "d/good.txt", b"good")

    real_unlink = Path.unlink

    def flaky_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "bad.txt":
            raise OSError("simulated deletion failure")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    rc = await asyncio.to_thread(_storage_sweep, database_url, root, delete=True)
    captured = capsys.readouterr()
    assert rc == 1
    assert bad.is_file()  # failed entry remains...
    assert not good.exists()  # ...but does not stop the others
    assert "Delete failed for 1 candidate(s)." in captured.err
    assert "bad.txt" in captured.err
