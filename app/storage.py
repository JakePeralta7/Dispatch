"""Local-disk attachment storage: the seam a future S3 adapter replaces.

Bytes never enter Postgres; rows in the ``attachment`` table hold only
metadata (filename, content type, size, sha256, and the server-generated
``storage_key``). Keys are ``<uuid4hex>/<sanitized-filename>`` so a user
filename can never become a path unsanitised: sanitisation takes the
basename, strips control characters, and caps the length while preserving
the extension. Uploads stream chunk-by-chunk into a temp file in the
target directory (sha256 and the size cap are enforced while streaming)
and are atomically renamed into place, so an aborted upload never leaves
a partial object at the final key. The first bytes seen while streaming
are retained (bounded) so callers can sniff the real content type.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO, Protocol

_CHUNK_BYTES = 64 * 1024
_PREFIX_BYTES = 8192
_MAX_FILENAME_CHARS = 255


class FileTooLargeError(Exception):
    """The streamed upload exceeded the configured byte cap."""


@dataclass(frozen=True, slots=True)
class StoredObject:
    """Result of one stored upload; ``prefix`` feeds content-type sniffing."""

    key: str
    sha256: str
    size: int
    prefix: bytes = b""


def sanitize_filename(filename: str) -> str:
    """Basename-only, control-char-free, length-capped filename.

    Both POSIX and Windows separators are treated as path separators, so
    ``../../evil.txt`` and ``..\\..\\evil.txt`` both reduce to
    ``evil.txt``. An empty result (including ``.``/``..``) becomes
    ``file``. Names over 255 chars keep their extension.
    """
    name = filename.replace("\\", "/")
    name = name.rsplit("/", 1)[-1]
    # PureWindowsPath also guards backslash forms on POSIX hosts.
    name = PureWindowsPath(name).name
    name = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127)
    name = name.strip().rstrip(". ")
    if name in {"", ".", ".."}:
        return "file"
    if len(name) > _MAX_FILENAME_CHARS:
        stem, dot, extension = name.rpartition(".")
        if dot and stem and extension and len(extension) <= 20:
            suffix = dot + extension
            name = stem[: _MAX_FILENAME_CHARS - len(suffix)] + suffix
        else:
            name = name[:_MAX_FILENAME_CHARS]
        name = name.rstrip(". ")
        if name in {"", ".", ".."}:
            return "file"
    return name


def sniff_content_type(prefix: bytes, declared: str | None) -> str:
    """Content type from magic bytes, falling back to the declared type.

    Sniffed values win over the client-declared type on mismatch, so a
    PNG uploaded as ``text/plain`` is stored as ``image/png``. Plain text
    is recognised by a clean UTF-8 decode with no NUL/control bytes other
    than tab/newline/carriage-return/form-feed. Anything unrecognised
    falls back to the declared type (parameters stripped), else
    ``application/octet-stream``.
    """
    sniffed: str | None = None
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        sniffed = "image/png"
    elif prefix.startswith(b"\xff\xd8\xff"):
        sniffed = "image/jpeg"
    elif prefix.startswith((b"GIF87a", b"GIF89a")):
        sniffed = "image/gif"
    elif len(prefix) >= 12 and prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        sniffed = "image/webp"
    elif prefix.startswith(b"%PDF-"):
        sniffed = "application/pdf"
    elif prefix and _looks_like_text(prefix):
        sniffed = "text/plain"
    if sniffed is not None:
        return sniffed
    if declared:
        candidate = declared.split(";", 1)[0].strip().lower()
        if candidate:
            return candidate[:100]
    return "application/octet-stream"


def _looks_like_text(prefix: bytes) -> bool:
    if b"\x00" in prefix:
        return False
    try:
        text = prefix.decode("utf-8")
    except UnicodeDecodeError:
        # A multi-byte character may be cut at the prefix bound; retry
        # without the trailing partial sequence before giving up.
        try:
            text = prefix[: len(prefix) - 3].decode("utf-8")
        except UnicodeDecodeError:
            return False
    return all(ch in "\t\n\r\f" or ord(ch) >= 32 and ord(ch) != 127 for ch in text)


class StorageBackend(Protocol):
    """Byte storage seam: metadata in Postgres, bytes behind this protocol."""

    def put(self, source: BinaryIO, *, filename: str, max_bytes: int | None = None) -> StoredObject:
        """Stream *source* to storage under a fresh server-generated key."""
        ...

    def open(self, key: str) -> BinaryIO:
        """Open a stored object for reading (streaming downloads)."""
        ...

    def delete(self, key: str) -> None:
        """Remove a stored object; missing keys are not an error."""
        ...


@dataclass(frozen=True, slots=True)
class StoredEntry:
    """One non-directory entry found under a storage root."""

    path: Path
    key: str  # path.relative_to(root).as_posix()
    is_symlink: bool
    is_file: bool  # regular file, checked only after is_symlink is False
    is_part: bool  # filename starts with ".part-"; always False for directories


def iter_stored_entries(root: Path) -> Iterator[StoredEntry]:
    """Walk *root* once without following symlinks, in deterministic order.

    Directory names are sorted before descent and file names are sorted
    per directory, so traversal is reproducible. A symlinked directory is
    yielded once (as a symlink entry) and never descended into. Every
    non-directory entry is yielded -- symlinks and in-progress '.part-'
    upload temps included -- so each caller keeps its own filtering and
    counting precedence. 'key' is always the relative POSIX path. A
    missing root (or a non-directory) yields nothing.
    """
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        directory = Path(dirpath)
        kept_dirs: list[str] = []
        for name in dirnames:
            path = directory / name
            if path.is_symlink():
                yield StoredEntry(
                    path=path,
                    key=path.relative_to(root).as_posix(),
                    is_symlink=True,
                    is_file=False,
                    is_part=False,
                )
            else:
                kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for filename in sorted(filenames):
            path = directory / filename
            is_symlink = path.is_symlink()
            yield StoredEntry(
                path=path,
                key=path.relative_to(root).as_posix(),
                is_symlink=is_symlink,
                is_file=not is_symlink and path.is_file(),
                is_part=filename.startswith(".part-"),
            )


def resolve_storage_key(root: Path, key: str, *, reject_symlinks: bool = False) -> Path:
    """Resolve *key* inside *root*, refusing any escape.

    With 'reject_symlinks' every component under *root* must be a real
    entry rather than a symlink; callers about to unlink the result need
    that stricter guarantee than the storage backend itself.
    """
    if not key or PurePosixPath(key).is_absolute() or Path(key).is_absolute():
        raise ValueError(f"Invalid storage key: {key!r}")
    if reject_symlinks:
        current = root
        for part in PurePosixPath(key).parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"Storage key traverses a symlink: {key!r}")
    resolved_root = root.resolve()
    if reject_symlinks:
        candidate = resolved_root.joinpath(*PurePosixPath(key).parts).resolve()
    else:
        candidate = (resolved_root / key).resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise ValueError(f"Storage key escapes the storage root: {key!r}")
    return candidate


class LocalStorageBackend:
    """Filesystem backend rooted at a deployment directory."""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    @property
    def root(self) -> Path:
        return self._root

    def _resolve_key(self, key: str) -> Path:
        """Resolve *key* inside the root, refusing any escape."""
        return resolve_storage_key(self._root, key)

    def put(self, source: BinaryIO, *, filename: str, max_bytes: int | None = None) -> StoredObject:
        safe_name = sanitize_filename(filename)
        key_uuid = uuid.uuid4().hex
        key = f"{key_uuid}/{safe_name}"
        target_dir = self._root / key_uuid
        target_dir.mkdir(parents=True, exist_ok=True)
        temp_path = target_dir / f".part-{uuid.uuid4().hex}"
        final_path = target_dir / safe_name
        digest = hashlib.sha256()
        prefix = bytearray()
        size = 0
        try:
            with temp_path.open("wb") as out:
                while True:
                    chunk = source.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    size += len(chunk)
                    if max_bytes is not None and size > max_bytes:
                        raise FileTooLargeError(f"Upload exceeds the {max_bytes} byte limit.")
                    if len(prefix) < _PREFIX_BYTES:
                        prefix.extend(chunk[: _PREFIX_BYTES - len(prefix)])
                    digest.update(chunk)
                    out.write(chunk)
            temp_path.replace(final_path)
        except BaseException:
            # Abort cleanup: no partial object may survive at the temp or
            # final path, and the per-object directory goes away too.
            temp_path.unlink(missing_ok=True)
            final_path.unlink(missing_ok=True)
            try:
                target_dir.rmdir()
            except OSError:
                pass
            raise
        return StoredObject(key=key, sha256=digest.hexdigest(), size=size, prefix=bytes(prefix))

    def open(self, key: str) -> BinaryIO:
        return self._resolve_key(key).open("rb")

    def delete(self, key: str) -> None:
        path = self._resolve_key(key)
        path.unlink(missing_ok=True)
        try:
            path.parent.rmdir()
        except OSError:
            pass


#: Name -> backend class, selected by ``Settings.storage_backend``. The
#: local filesystem backend is today's only implementation and the default.
STORAGE_BACKENDS: dict[str, type[LocalStorageBackend]] = {"local": LocalStorageBackend}


def build_storage_backend(name: str, root: Path) -> StorageBackend:
    """Instantiate the backend named *name* rooted at *root*.

    An unknown name fails naming the valid keys, so a typo in deployment
    config is a startup error, never a silent fallback to local disk.
    """
    cls = STORAGE_BACKENDS.get(name)
    if cls is None:
        valid = ", ".join(sorted(STORAGE_BACKENDS))
        raise ValueError(f"Unknown storage backend {name!r}; valid backends: {valid}")
    return cls(root)
