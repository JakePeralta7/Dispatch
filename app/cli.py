"""Operator CLI: python -m app.cli create-admin | storage-sweep.

create-admin is the recovery/first-admin path that never involves the
setup token: it refuses (when an instance admin already exists), marks
setup complete, and writes a system activity row. The password comes
from DISPATCH_CLI_PASSWORD or an interactive getpass prompt, and is
never printed.

backup writes a live backup set (pg_dump custom-format dump + attachments
tarball + JSON manifest) via app.backup, while the app keeps running;
scheduling, encryption and shipping of the finished set are operator
tooling (see README "Backup and restore").

storage-sweep lists objects in the attachment directory that no
non-deleted attachment row references (true orphans, plus objects whose
row was soft-deleted). It is a dry run by default; --delete removes the
candidates and prunes directories left empty. Safety rails: in-progress
`.part-*` upload temps are always excluded, symlinks are never followed,
and unreferenced objects younger than the grace period (--grace-hours,
default 1) are skipped because their upload row may not have committed
yet — stop the app before --delete for a fully quiesced sweep. It never
prints the database URL or any other secret, and it does not run
migrations: point it at a database the app has already migrated (app
startup does).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
import time
from pathlib import Path, PurePosixPath

from sqlalchemy import select

from app.activity import record_activity
from app.auth.passwords import hash_password, password_policy_reasons
from app.auth.setup import SETUP_STATE_ID, acquire_setup_lock, get_setup_state, mark_setup_complete
from app.backup import run_backup
from app.config import Settings
from app.db import create_engine, create_engine_from_settings, create_session_factory, init_db
from app.logging_config import configure_logging
from app.models import Attachment, SetupState, User


def _read_password() -> str | None:
    from_env = os.environ.get("DISPATCH_CLI_PASSWORD", "")
    if from_env:
        return from_env
    if not sys.stdin.isatty():
        return None
    try:
        return getpass.getpass("Password: ")
    except EOFError, KeyboardInterrupt:
        return None


async def _create_admin(
    settings: Settings,
    *,
    username: str,
    display_name: str,
    email: str | None,
    password: str,
) -> int:
    await init_db(settings.database_url)
    engine = create_engine_from_settings(settings)
    try:
        factory = create_session_factory(engine)
        async with factory() as db:
            await acquire_setup_lock(db)
            if (
                await db.scalar(select(User.id).where(User.is_instance_admin.is_(True)).limit(1))
                is not None
            ):
                await db.rollback()
                print(
                    "Refusing to create admin: an instance admin already exists.",
                    file=sys.stderr,
                )
                return 2
            reasons = password_policy_reasons(password, username=username, email=email)
            if reasons:
                await db.rollback()
                for reason in reasons:
                    print(f"Password rejected: {reason}", file=sys.stderr)
                return 2
            if await db.scalar(select(User.id).where(User.username == username)) is not None:
                await db.rollback()
                print("Refusing to create admin: that username is already in use.", file=sys.stderr)
                return 2
            user = User(
                username=username,
                email=email,
                display_name=display_name,
                password_hash=hash_password(password),
                is_instance_admin=True,
                is_disabled=False,
            )
            db.add(user)
            await db.flush()
            state = await get_setup_state(db)
            if state is None:
                state = SetupState(id=SETUP_STATE_ID, token_hash=None, attempts=0)
                db.add(state)
                await db.flush()
            mark_setup_complete(state)
            await record_activity(
                db,
                workspace_id=None,
                project_id=None,
                task_id=None,
                actor_id=None,
                verb="setup.admin_created",
                changes={"username": username},
            )
            await db.commit()
    finally:
        await engine.dispose()
    print(f"Created instance admin '{username}'.")
    return 0


def _collect_objects(
    root: Path, referenced: set[str], *, grace_seconds: float, now: float
) -> tuple[list[tuple[str, int]], int, int]:
    """Split unreferenced files under *root* into sweep buckets.

    Returns (candidates, recent_count, part_count). Candidates are
    (posix key, size) pairs for unreferenced regular files older than the
    grace period. Recent files (younger than the grace) are skipped: an
    upload may have been renamed into place while its row is still
    uncommitted. `.part-*` temps are always excluded: they are uploads
    still streaming, by construction. Symlink files and directories are
    never followed or counted. Keys are relative POSIX paths, matching
    how storage keys are stored on attachment rows. A missing root
    yields three empty buckets.
    """
    if not root.is_dir():
        return [], 0, 0
    candidates: list[tuple[str, int]] = []
    recent = 0
    part = 0
    for dirpath, dirnames, filenames in os.walk(root):
        # Never descend into a symlinked directory.
        dirnames[:] = [name for name in dirnames if not (Path(dirpath) / name).is_symlink()]
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if path.is_symlink() or not path.is_file():
                continue
            key = path.relative_to(root).as_posix()
            if key in referenced:
                continue
            if filename.startswith(".part-"):
                part += 1
                continue
            result = path.stat()
            if now - result.st_mtime > grace_seconds:
                candidates.append((key, result.st_size))
            else:
                recent += 1
    candidates.sort()
    return candidates, recent, part


def _prune_empty_dirs(root: Path) -> None:
    """Remove every empty directory under *root* (never *root* itself)."""
    if not root.is_dir():
        return
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
        directory = Path(dirpath)
        if directory == root or directory.is_symlink():
            continue
        try:
            directory.rmdir()
        except OSError:
            pass  # not empty (or already gone): keep it


async def _referenced_storage_keys(database_url: str, settings: Settings | None = None) -> set[str]:
    """Storage keys of every non-deleted attachment row (never null)."""
    engine = (
        create_engine_from_settings(settings)
        if settings is not None
        else create_engine(database_url)
    )
    try:
        factory = create_session_factory(engine)
        async with factory() as db:
            rows = await db.scalars(
                select(Attachment.storage_key).where(
                    Attachment.deleted_at.is_(None),
                    Attachment.storage_key.is_not(None),
                )
            )
            return {key for key in rows if key is not None}
    finally:
        await engine.dispose()


def _resolve_inside_root(root: Path, key: str) -> Path:
    """Resolve *key* inside *root*, refusing escapes and symlink hops.

    Mirrors `LocalStorageBackend._resolve_key` (app/storage.py), plus a
    per-component symlink check: a candidate collected a moment ago may
    have been swapped for a symlink since, and unlinking through it could
    delete a file outside the sweep's remit (or a referenced object).
    """
    if not key or PurePosixPath(key).is_absolute() or Path(key).is_absolute():
        raise ValueError(f"Invalid storage key: {key!r}")
    current = root
    for part in PurePosixPath(key).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Storage key traverses a symlink: {key!r}")
    resolved_root = root.resolve()
    candidate = (resolved_root.joinpath(*PurePosixPath(key).parts)).resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise ValueError(f"Storage key escapes the storage root: {key!r}")
    return candidate


def _storage_sweep(
    database_url: str,
    root: Path,
    *,
    delete: bool,
    grace_hours: float = 1.0,
    settings: Settings | None = None,
) -> int:
    referenced = asyncio.run(_referenced_storage_keys(database_url, settings=settings))
    if not root.is_dir():
        print(f"Attachment directory {root} does not exist; nothing to sweep.")
    candidates, recent, part = _collect_objects(
        root, referenced, grace_seconds=grace_hours * 3600, now=time.time()
    )
    total_bytes = sum(size for _key, size in candidates)
    for key, size in candidates:
        print(f"{key} ({size} bytes)")
    skipped = f"{recent} recent (skipped by grace); {part} in-progress (.part-) excluded."
    if not delete:
        print(
            f"Dry run: {len(candidates)} candidate(s), {total_bytes} bytes. {skipped} "
            "Pass --delete to remove the candidates."
        )
        return 0
    failures = 0
    deleted_bytes = 0
    for key, size in candidates:
        try:
            _resolve_inside_root(root, key).unlink()
        except (OSError, ValueError) as exc:
            failures += 1
            print(f"Failed to delete {key}: {exc}", file=sys.stderr)
        else:
            deleted_bytes += size
    _prune_empty_dirs(root)
    print(f"Deleted {len(candidates) - failures} candidate(s), {deleted_bytes} bytes. {skipped}")
    if failures:
        print(f"Delete failed for {failures} candidate(s).", file=sys.stderr)
        return 1
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create-admin", help="Create the first instance admin")
    create.add_argument("--username", required=True)
    create.add_argument("--display-name", required=True)
    create.add_argument("--email", default=None)
    sweep = subparsers.add_parser(
        "storage-sweep",
        help="List storage objects not referenced by a non-deleted attachment",
    )
    sweep.add_argument(
        "--delete",
        action="store_true",
        help="Delete the candidates (default is a dry run that only lists them)",
    )
    sweep.add_argument(
        "--grace-hours",
        type=float,
        default=1.0,
        help=(
            "Only sweep objects older than this many hours (default 1.0). "
            "Younger unreferenced objects are skipped as possibly "
            "in-flight uploads; 0 sweeps every non-.part- candidate"
        ),
    )
    backup = subparsers.add_parser(
        "backup",
        help="Write a live backup set (pg_dump + attachments tarball + manifest)",
    )
    backup.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="backup output directory (default: DISPATCH_BACKUP_DIR, else <cwd>/data/backups)",
    )
    backup.add_argument(
        "--pg-dump-bin",
        default=None,
        help=(
            "pg_dump binary to run (default: DISPATCH_PG_DUMP_BIN, else pg_dump "
            "on PATH; major must be >= the server major)"
        ),
    )
    backup.add_argument(
        "--attachments-dir",
        type=Path,
        default=None,
        help="attachments directory to archive (default: DISPATCH_ATTACHMENT_DIR)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    # Library log records during a CLI run join the same JSON vocabulary
    # as the server's; the CLI's own operator output stays plain prints.
    settings = Settings()
    configure_logging(settings.log_level)
    if args.command == "storage-sweep":
        return _storage_sweep(
            settings.database_url,
            settings.attachment_dir,
            delete=args.delete,
            grace_hours=args.grace_hours,
            settings=settings,
        )
    if args.command == "backup":
        return run_backup(
            args.output_dir,
            args.pg_dump_bin,
            attachments_dir=args.attachments_dir,
            settings=settings,
        )
    if args.command != "create-admin":  # pragma: no cover - argparse enforces
        return 2
    password = _read_password()
    if password is None:
        print(
            "Refusing to create admin: no password available. Set "
            "DISPATCH_CLI_PASSWORD or run interactively so getpass can prompt.",
            file=sys.stderr,
        )
        return 2
    if not password:
        print("Refusing to create admin: password is empty.", file=sys.stderr)
        return 2
    return asyncio.run(
        _create_admin(
            settings,
            username=args.username,
            display_name=args.display_name,
            email=args.email,
            password=password,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
