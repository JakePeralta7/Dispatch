"""Shared storage walker and key resolver: one filesystem-safety seam.

Characterizes the two adapters (backup collection and sweep collection)
that used to own their own `os.walk` and symlink rules, plus the
resolver that used to exist twice (storage backend and sweep unlink).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from app.backup import _collect_attachment_files
from app.cli import _collect_objects
from app.storage import LocalStorageBackend, iter_stored_entries, resolve_storage_key


def _write(
    root: Path, rel: str, content: bytes = b"x", *, seconds_ago: float | None = None
) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if seconds_ago is not None:
        when = time.time() - seconds_ago
        os.utime(path, (when, when))
    return path


def _symlink_or_skip(target: Path, link: Path, *, directory: bool = False) -> None:
    try:
        os.symlink(target, link, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable on this host: {exc}")


def test_iter_stored_entries_missing_or_non_directory_root_yields_nothing(tmp_path: Path) -> None:
    assert list(iter_stored_entries(tmp_path / "missing")) == []
    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_bytes(b"x")
    assert list(iter_stored_entries(not_a_dir)) == []


def test_iter_stored_entries_reports_keys_and_flags_in_sorted_order(tmp_path: Path) -> None:
    root = tmp_path / "attachments"
    _write(root, "b/second.txt")
    _write(root, "a/first.txt")
    _write(root, "a/.part-1234")
    _write(root, "top.txt")

    entries = list(iter_stored_entries(root))

    assert [(entry.key, entry.is_symlink, entry.is_file, entry.is_part) for entry in entries] == [
        ("top.txt", False, True, False),
        ("a/.part-1234", False, True, True),
        ("a/first.txt", False, True, False),
        ("b/second.txt", False, True, False),
    ]
    assert [entry.path for entry in entries] == [root / entry.key for entry in entries]


def test_iter_stored_entries_marks_symlink_file(tmp_path: Path) -> None:
    root = tmp_path / "attachments"
    _write(root, "target.txt")
    _symlink_or_skip(root / "target.txt", root / "z-link.txt")

    entries = list(iter_stored_entries(root))

    assert [(entry.key, entry.is_symlink, entry.is_file) for entry in entries] == [
        ("target.txt", False, True),
        ("z-link.txt", True, False),
    ]


def test_iter_stored_entries_yields_symlinked_directory_once(tmp_path: Path) -> None:
    root = tmp_path / "attachments"
    root.mkdir()
    _write(root, "real/keep.txt")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    _symlink_or_skip(outside, root / "linkdir", directory=True)

    entries = list(iter_stored_entries(root))

    assert [entry.key for entry in entries] == ["linkdir", "real/keep.txt"]
    link = entries[0]
    assert (link.is_symlink, link.is_file, link.is_part) == (True, False, False)


def test_iter_stored_entries_symlink_rules_on_any_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same rules as the real-symlink tests, proven where the OS refuses symlinks."""
    root = tmp_path / "attachments"
    _write(root, "linkdir/secret.txt")
    _write(root, "link.txt")
    real_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        return self.name in {"linkdir", "link.txt"} or real_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)

    entries = list(iter_stored_entries(root))

    assert [(entry.key, entry.is_symlink, entry.is_file) for entry in entries] == [
        ("linkdir", True, False),
        ("link.txt", True, False),
    ]


def test_resolve_storage_key_matches_backend_for_nested_key(tmp_path: Path) -> None:
    root = tmp_path / "store"
    _write(root, "abc/file.txt")
    backend = LocalStorageBackend(root)

    assert resolve_storage_key(root, "abc/file.txt") == backend._resolve_key("abc/file.txt")


def test_resolve_storage_key_rejects_invalid_and_escaping_keys(tmp_path: Path) -> None:
    root = tmp_path / "store"
    root.mkdir()

    for key in ("", str(tmp_path / "absolute.txt")):
        with pytest.raises(ValueError, match="Invalid storage key"):
            resolve_storage_key(root, key)
    for key in ("../escape", "a/../../escape"):
        with pytest.raises(ValueError, match="Storage key escapes the storage root"):
            resolve_storage_key(root, key)


def test_resolve_storage_key_reject_symlinks_only_in_strict_mode(tmp_path: Path) -> None:
    root = tmp_path / "store"
    real = root / "real"
    real.mkdir(parents=True)
    (real / "file.txt").write_bytes(b"f")
    _symlink_or_skip(real, root / "link", directory=True)

    assert resolve_storage_key(root, "link/file.txt") == (real / "file.txt").resolve()
    with pytest.raises(ValueError, match="Storage key traverses a symlink"):
        resolve_storage_key(root, "link/file.txt", reject_symlinks=True)


def test_resolve_storage_key_reject_symlinks_on_any_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "store"
    _write(root, "linkdir/file.txt")
    real_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        return self == root / "linkdir" or real_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)

    assert resolve_storage_key(root, "linkdir/file.txt") == (root / "linkdir/file.txt").resolve()
    with pytest.raises(ValueError, match="Storage key traverses a symlink"):
        resolve_storage_key(root, "linkdir/file.txt", reject_symlinks=True)


def test_collect_objects_characterization(tmp_path: Path) -> None:
    root = tmp_path / "attachments"
    _write(root, "ref/keep.txt", b"keep!", seconds_ago=7200)
    _write(root, "old/orphan.txt", b"orphan", seconds_ago=7200)
    _write(root, "new/recent.txt", b"new!", seconds_ago=60)
    _write(root, "upload/.part-cafe", b"part", seconds_ago=7200)

    candidates, recent, part = _collect_objects(
        root, {"ref/keep.txt"}, grace_seconds=3600, now=time.time()
    )

    assert candidates == [("old/orphan.txt", 6)]
    assert recent == 1
    assert part == 1
    assert _collect_objects(tmp_path / "missing", set(), grace_seconds=3600, now=0.0) == ([], 0, 0)


def test_collect_attachment_files_characterization(tmp_path: Path) -> None:
    root = tmp_path / "attachments"
    _write(root, "b/two.txt", b"22")
    _write(root, "a/one.txt", b"1")
    _write(root, "a/.part-dead", b"part")
    _symlink_or_skip(root / "a/one.txt", root / "z-link.txt")

    files, part_count, symlink_count = _collect_attachment_files(root)

    assert [key for _path, key in files] == ["a/one.txt", "b/two.txt"]
    assert part_count == 1
    assert symlink_count == 1
    assert _collect_attachment_files(tmp_path / "missing") == ([], 0, 0)
