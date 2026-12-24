"""Consistent live backup producer: pg_dump -Fc + attachments snapshot + manifest.

Runs pg_dump (custom format) against the configured Dispatch database,
snapshots the attachments tree into a tarball, and writes a timestamped
dump + tarball + JSON manifest into an operator-configured output
directory, while the application keeps running. Scheduling, encryption
and off-host shipping of the finished set are deliberately not done here:
they belong to whatever external backup tooling the operator runs, and
this module only defines the producer contract such tooling picks up.
See docs/backup-restore.md.

Consistency: pg_dump takes a single-transaction snapshot (repeatable
read), so the dump is internally consistent at one point in time and the
app may stay live; concurrent writes simply appear or not as a whole.

Attachments are write-once (app/storage.py: uploads stream into a
``.part-`` temp file and are atomically renamed into place under a fresh
server-generated key, and stored objects are never mutated afterwards),
so a plain per-file copy is consistent per file. The tarball therefore
copies the tree as-is at backup time, excluding in-progress ``.part-``
temps (partial uploads, captured mid-stream they would be junk). The
tarball and the dump snapshot are taken moments apart, not from one
cross-set transaction: an upload or soft-delete racing the window between
them can leave an orphan file in the tarball (harmless; the storage
sweep reclaims it), a file deleted mid-copy is skipped and counted in the
manifest rather than failing the run, or, rarely, a live attachment row
in the dump whose file landed after the tarball was taken (the file
still exists on the live system; re-running the producer captures it). The restore procedure
documents the reconciliation check that detects either case.

Key custody is enforced by design: the database password (parsed from
the configured DATABASE_URL) is passed to pg_dump through the PGPASSWORD
environment variable only -- never argv, manifests or logs -- and error
text is scrubbed of the password in both raw and percent-encoded forms.
This module never reads or copies any secret value beyond that password
plumbing; the manifest records separate-custody items by name only.
Dispatch has no application encryption/signing key to pair with the dump
(sessions, API tokens and the setup token are sha256-at-rest in the
database; the CSRF secret is per-process and re-minted on boot), so the
only separate-custody item is the deployment database credential itself
(DATABASE_URL -- see docs/configuration.md).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import stat
import subprocess
import sys
import tarfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from quoin_backup import (
    BackupError,
    BackupStaging,
    DatabaseFacts,
    FileDigest,
    ManifestEnvelope,
    SeparateCustodyItem,
    build_manifest,
    build_parser,
    check_pg_dump_major,
    manifest_json,
    pg_dump_argv,
    pg_dump_env,
    redact_secret,
)
from quoin_backup import resolve_output_dir as _resolve_output_dir
from quoin_backup import resolve_pg_dump as _resolve_pg_dump
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.config import Settings
from app.db import create_engine
from app.storage import iter_stored_entries

_MANIFEST_FORMAT_VERSION = 1
_METHOD = "pg_dump -Fc + attachments tar.gz (live producer)"
_PG_DUMP_ENV_VAR = "DISPATCH_PG_DUMP_BIN"
_BACKUP_DIR_ENV_VAR = "DISPATCH_BACKUP_DIR"


@dataclass(frozen=True)
class AttachmentEntry:
    """One archived attachment file, as recorded in the manifest."""

    path: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class BackupResult:
    """A completed backup: manifest location and output facts."""

    manifest_path: Path
    created_at: datetime
    dump_file_name: str
    dump_sha256: str
    dump_size_bytes: int
    attachments_file_name: str
    attachments_sha256: str
    attachments_size_bytes: int
    attachments_files: tuple[AttachmentEntry, ...]
    database_name: str
    alembic_version: str
    pg_dump_major: int
    server_version_num: int


def resolve_pg_dump(explicit: str | None) -> str:
    """Locate the pg_dump binary: CLI argument, then the
    DISPATCH_PG_DUMP_BIN environment variable, then pg_dump on PATH.

    The app image ships a matching-major postgresql-client (see
    Dockerfile), so an in-image run finds it on PATH; operator-side runs
    can point DISPATCH_PG_DUMP_BIN (or --pg-dump-bin) at any compatible
    binary.
    """
    return _resolve_pg_dump(explicit, env_var=_PG_DUMP_ENV_VAR)


def resolve_output_dir(explicit: Path | None) -> Path:
    """Where backup sets are written: CLI argument, then
    DISPATCH_BACKUP_DIR, then <cwd>/data/backups (all operator
    configured; no path is baked into the application)."""
    return _resolve_output_dir(
        explicit, env_var=_BACKUP_DIR_ENV_VAR, default=Path.cwd() / "data" / "backups"
    )


async def _read_database_facts_async(
    database_url: str, *, password: str | None = None
) -> tuple[str, int]:
    """Return (alembic_version, server_version_num) read from the database.

    Fails closed: an unreadable, unstamped or multiply stamped
    alembic_version means the dump schema version cannot be recorded, so
    no backup is produced.
    """
    engine = create_engine(database_url)
    try:
        async with engine.connect() as conn:
            try:
                rows = (
                    await conn.execute(text("SELECT version_num FROM alembic_version"))
                ).fetchall()
            except SQLAlchemyError as exc:
                raise BackupError(
                    "could not read alembic_version from the database "
                    f"(is this an initialized Dispatch database?): "
                    f"{redact_secret(str(exc), password)}"
                ) from exc
            if len(rows) != 1:
                raise BackupError(
                    "expected exactly one alembic_version stamp, "
                    f"found {len(rows)}; refusing to back up an unstamped "
                    "or multiply stamped database"
                )
            alembic_version = str(rows[0][0])
            try:
                version_num = (
                    await conn.execute(text("SELECT current_setting('server_version_num')"))
                ).scalar_one()
            except SQLAlchemyError as exc:
                raise BackupError(
                    "could not read the server version from the database: "
                    f"{redact_secret(str(exc), password)}"
                ) from exc
            return alembic_version, int(str(version_num))
    except BackupError:
        raise
    except SQLAlchemyError as exc:
        raise BackupError(
            f"could not read database facts for the manifest: {redact_secret(str(exc), password)}"
        ) from exc
    finally:
        await engine.dispose()


def _read_database_facts(database_url: str, *, password: str | None = None) -> tuple[str, int]:
    """Synchronous wrapper around the async facts read (the CLI/module
    entrypoints are synchronous; a running event loop is a caller bug)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise BackupError(
            "backup must run from synchronous code (no running event loop); "
            "invoke it through the CLI instead"
        )
    return asyncio.run(_read_database_facts_async(database_url, password=password))


def _check_pg_dump_major(
    binary: str, server_version_num: int, *, password: str | None = None
) -> int:
    """Fail loudly when pg_dump is older than the server major.

    pg_dump refuses to dump a server newer than itself ("server version
    mismatch"); checking up front turns that into a clear producer error
    before anything is published, instead of a mid-run dump failure.
    A newer pg_dump may dump an older server, so only lagging fails.
    """
    return check_pg_dump_major(
        binary,
        server_version_num,
        env_var=_PG_DUMP_ENV_VAR,
        secret=password,
        runner=subprocess.run,
    )


class _HashingReader(io.RawIOBase):
    """Read-through wrapper hashing every byte tarfile pulls from a file."""

    def __init__(self, raw: io.BufferedReader) -> None:
        super().__init__()
        self._raw = raw
        self.digest = hashlib.sha256()
        self.bytes_read = 0

    def readable(self) -> bool:
        return True

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[override]
        data = self._raw.read(len(b))
        self.digest.update(data)
        self.bytes_read += len(data)
        b[: len(data)] = data
        return len(data)


def _collect_attachment_files(
    root: Path,
) -> tuple[list[tuple[Path, str]], int, int]:
    """Regular files under *root* worth archiving, as (path, posix key).

    In-progress ``.part-`` upload temps are excluded (and counted):
    they are partial uploads still streaming. Symlink files and
    directories are never followed (and counted), matching the storage
    sweep's safety rules. A missing root yields three empty buckets.
    """
    files: list[tuple[Path, str]] = []
    part_count = 0
    symlink_count = 0
    for entry in iter_stored_entries(root):
        if entry.is_part:  # checked before is_symlink, as today
            part_count += 1
            continue
        if entry.is_symlink:
            symlink_count += 1
            continue
        if not entry.is_file:
            continue
        files.append((entry.path, entry.key))
    files.sort(key=lambda item: item[1])
    return files, part_count, symlink_count


def _stage_attachments_tar(
    root: Path, staged_path: Path
) -> tuple[tuple[AttachmentEntry, ...], int, int, int, bool]:
    """Write the attachments tree at *root* into staged tarball *staged_path*.

    Returns (entries, excluded_part_files, skipped_symlinks,
    skipped_vanished_files, present). Each file is hashed while it is
    copied exactly once; a file that changes size mid-copy fails the run
    rather than archiving a splice, while a file that vanishes before it
    can be opened (a soft-delete committed and unlinked it mid-backup)
    is skipped and counted: its row is soft-deleted in any dump taken
    after the delete, and the restore reconciliation check is the backstop
    for a dump taken before it.
    """
    present = root.is_dir()
    files, part_count, symlink_count = _collect_attachment_files(root)
    entries: list[AttachmentEntry] = []
    vanished_count = 0
    try:
        with tarfile.open(staged_path, "w:gz") as tar:
            for path, key in files:
                try:
                    info_stat = path.stat()
                except FileNotFoundError:
                    vanished_count += 1
                    continue
                except OSError as exc:
                    raise BackupError(
                        f"could not stat attachment {key} while archiving: {exc}"
                    ) from exc
                info = tarfile.TarInfo(key)
                info.size = info_stat.st_size
                info.mtime = int(info_stat.st_mtime)
                info.mode = stat.S_IMODE(info_stat.st_mode)
                try:
                    raw = path.open("rb")
                except FileNotFoundError:
                    vanished_count += 1
                    continue
                except OSError as exc:
                    raise BackupError(
                        f"could not read attachment {key} while archiving: {exc}"
                    ) from exc
                with raw:
                    reader = _HashingReader(raw)
                    tar.addfile(info, reader)
                    reader.close()
                if reader.bytes_read != info_stat.st_size:
                    raise BackupError(
                        f"attachment {key} changed size while being archived "
                        f"({info_stat.st_size} bytes at stat, {reader.bytes_read} read); "
                        "refusing to archive a torn file"
                    )
                entries.append(
                    AttachmentEntry(
                        path=key,
                        sha256=reader.digest.hexdigest(),
                        size_bytes=info_stat.st_size,
                    )
                )
    except BackupError:
        raise
    except (OSError, tarfile.TarError) as exc:
        raise BackupError(f"could not archive attachments: {exc}") from exc
    return tuple(entries), part_count, symlink_count, vanished_count, present


def _publish(staging: BackupStaging, staged: Path, final: Path) -> FileDigest:
    """Publish one staged artifact, keeping Dispatch's error prefix."""
    try:
        return staging.publish(staged, final)
    except BackupError as exc:
        raise BackupError(f"backup failed: {exc}") from exc


def create_backup(
    output_dir: Path,
    *,
    pg_dump_bin: str | None = None,
    attachments_dir: Path | None = None,
    now: datetime | None = None,
    database_url: str | None = None,
    settings: Settings | None = None,
) -> BackupResult:
    """Dump the configured database + attachments into output_dir + manifest.

    Writes <stamp>-dispatch.dump, <stamp>-attachments.tar.gz and
    <stamp>-manifest.json (UTC stamp). Everything is staged under a
    temporary name and renamed into place; the manifest is renamed last,
    so a set without a manifest is incomplete and must not be restored.
    On any failure this run's staged and already-renamed files are
    removed and BackupError is raised. Earlier sets are never
    overwritten. Connection parameters default to *settings* (or a fresh
    Settings()); tests may override database_url / attachments_dir
    (including a stubbed facts read).
    """
    resolved = settings if settings is not None else Settings()
    url_text = database_url if database_url is not None else resolved.database_url
    attachments_root = attachments_dir if attachments_dir is not None else resolved.attachment_dir

    created = now if now is not None else datetime.now(UTC)
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    created = created.astimezone(UTC)

    binary = resolve_pg_dump(pg_dump_bin)
    try:
        facts = DatabaseFacts.from_dsn(url_text)
    except BackupError as exc:
        raise BackupError(f"could not parse the configured DATABASE_URL: {exc}") from exc
    db_name = facts.database
    # The output directory must not live inside the tree being archived:
    # staged and previous sets there would be swept into the tarball.
    try:
        resolved_output = output_dir.resolve()
        resolved_attachments = attachments_root.resolve()
    except OSError as exc:
        raise BackupError(f"could not resolve backup paths: {exc}") from exc
    if resolved_output == resolved_attachments or resolved_output.is_relative_to(
        resolved_attachments
    ):
        raise BackupError(
            "backup output directory must not be inside the attachments "
            f"directory ({attachments_root}); staged sets would be archived"
        )
    db_password = facts.password
    alembic_version, server_version_num = _read_database_facts(url_text, password=db_password)
    pg_dump_major = _check_pg_dump_major(binary, server_version_num, password=db_password)

    staging = BackupStaging(output_dir)
    output_dir = staging.output_dir

    stamp = created.strftime("%Y%m%dT%H%M%S-%fZ")
    # A re-run inside the same microsecond (or a forced now) must never
    # clobber an earlier set.
    run_stamp = stamp
    suffix = 0
    while (
        (output_dir / f"{run_stamp}-manifest.json").exists()
        or (output_dir / f"{run_stamp}-dispatch.dump").exists()
        or (output_dir / f"{run_stamp}-attachments.tar.gz").exists()
    ):
        suffix += 1
        run_stamp = f"{stamp}-{suffix}"

    dump_path = output_dir / f"{run_stamp}-dispatch.dump"
    attachments_path = output_dir / f"{run_stamp}-attachments.tar.gz"
    manifest_path = output_dir / f"{run_stamp}-manifest.json"
    staged_dump = staging.stage(dump_path.name)
    staged_attachments = staging.stage(attachments_path.name)
    staged_manifest = staging.stage(manifest_path.name)
    entries: tuple[AttachmentEntry, ...] = ()
    dump_digest = ""
    dump_size = 0
    attachments_digest = ""
    attachments_size = 0
    try:
        # Attachments first: any upload/delete racing the dump snapshot
        # then skews towards a harmless orphan file in the tarball
        # rather than a dump row pointing at a file the tarball missed
        # (see module docstring; the restore check catches the rest).
        (
            entries,
            part_count,
            symlink_count,
            vanished_count,
            source_present,
        ) = _stage_attachments_tar(attachments_root, staged_attachments)
        argv = pg_dump_argv(binary, staged_dump, facts)
        env = pg_dump_env(facts)
        try:
            completed = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)
        except OSError as exc:
            raise BackupError(f"could not run pg_dump ({binary}): {exc}") from exc
        if completed.returncode != 0:
            detail = redact_secret(completed.stderr.strip(), db_password)
            raise BackupError(
                f"pg_dump failed with exit code {completed.returncode}"
                + (f": {detail}" if detail else "")
            )
        if not staged_dump.is_file():
            raise BackupError("pg_dump exited 0 but produced no dump file")

        dump_file = _publish(staging, staged_dump, dump_path)
        dump_digest, dump_size = dump_file.sha256, dump_file.size_bytes
        if dump_size == 0:
            raise BackupError("pg_dump produced an empty dump file")
        attachments_file = _publish(staging, staged_attachments, attachments_path)
        attachments_digest = attachments_file.sha256
        attachments_size = attachments_file.size_bytes

        manifest = build_manifest(
            ManifestEnvelope(
                app_version=__version__,
                method=_METHOD,
                format_version=_MANIFEST_FORMAT_VERSION,
                separate_custody=(
                    SeparateCustodyItem(
                        name="DATABASE_URL",
                        kind="environment-variable",
                        note=(
                            "Back up separately from the backup set; its contents "
                            "are never written to backup output by the producer. "
                            "The restored instance needs its own database "
                            "credentials (DATABASE_URL, or the discrete "
                            "DATABASE_* variables the deployment assembles it "
                            "from) before it can connect to the restored database."
                        ),
                    ),
                ),
            ),
            created_at=created,
            entries={
                "database": {"name": db_name, "alembic_version": alembic_version},
                "dump": {
                    "file": dump_path.name,
                    "sha256": dump_digest,
                    "size_bytes": dump_size,
                },
                "attachments": {
                    "file": attachments_path.name,
                    "sha256": attachments_digest,
                    "size_bytes": attachments_size,
                    "source_present": source_present,
                    "file_count": len(entries),
                    "excluded_part_files": part_count,
                    "skipped_symlinks": symlink_count,
                    "skipped_vanished_files": vanished_count,
                    "files": [
                        {
                            "path": entry.path,
                            "sha256": entry.sha256,
                            "size_bytes": entry.size_bytes,
                        }
                        for entry in entries
                    ],
                },
            },
        )
        staged_manifest.write_text(manifest_json(manifest), encoding="utf-8")
        _publish(staging, staged_manifest, manifest_path)
    except BaseException as exc:
        # Manifest-last + this cleanup: a failed run leaves nothing behind
        # that could be mistaken for a complete backup.
        staging.cleanup()
        if isinstance(exc, BackupError):
            raise
        if isinstance(exc, OSError):
            raise BackupError(f"backup failed: {exc}") from exc
        raise

    return BackupResult(
        manifest_path=manifest_path,
        created_at=created,
        dump_file_name=dump_path.name,
        dump_sha256=dump_digest,
        dump_size_bytes=dump_size,
        attachments_file_name=attachments_path.name,
        attachments_sha256=attachments_digest,
        attachments_size_bytes=attachments_size,
        attachments_files=entries,
        database_name=db_name,
        alembic_version=alembic_version,
        pg_dump_major=pg_dump_major,
        server_version_num=server_version_num,
    )


def run_backup(
    output_dir: Path | None,
    pg_dump_bin: str | None,
    *,
    attachments_dir: Path | None = None,
    settings: Settings | None = None,
) -> int:
    """CLI body shared by python -m app.backup and python -m app.cli backup."""
    try:
        result = create_backup(
            resolve_output_dir(output_dir),
            pg_dump_bin=pg_dump_bin,
            attachments_dir=attachments_dir,
            settings=settings if settings is not None else Settings(),
        )
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: backup failed: {exc}", file=sys.stderr)
        return 1
    print(f"Backup complete: {result.manifest_path}")
    print(
        f"  {result.dump_file_name} ({result.dump_size_bytes} bytes, sha256 {result.dump_sha256})"
    )
    print(
        f"  {result.attachments_file_name} ({result.attachments_size_bytes} bytes, "
        f"{len(result.attachments_files)} file(s), sha256 {result.attachments_sha256})"
    )
    print(f"  database {result.database_name} at alembic {result.alembic_version}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = build_parser(
        prog="python -m app.backup",
        description=(
            "Write a consistent pg_dump -Fc dump of the configured Dispatch "
            "database plus an attachments tarball and a JSON manifest to the "
            "output directory, while the app keeps running. Scheduling, "
            "encryption and off-host shipping of the finished set are "
            "operator tooling."
        ),
        pg_dump_env_var=_PG_DUMP_ENV_VAR,
        backup_dir_env_var=_BACKUP_DIR_ENV_VAR,
    )
    parser.add_argument(
        "--attachments-dir",
        type=Path,
        default=None,
        help="attachments directory to archive (default: DISPATCH_ATTACHMENT_DIR)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return run_backup(args.output_dir, args.pg_dump_bin, attachments_dir=args.attachments_dir)


if __name__ == "__main__":
    raise SystemExit(main())
