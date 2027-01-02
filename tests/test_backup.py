"""Backup producer tests: pg_dump stub for unit paths, real PG fail-closed.

Unit tests stub subprocess pg_dump (writing known bytes to the -f path the
producer passes, answering --version) and stub the manifest facts read.
The integration tests run the real pg_dump/pg_restore pair against
scratch databases using the real DISPATCH_TEST_DATABASE_URL. They never
skip: a missing or pre-19 pg_dump/pg_restore pair fails the test with an
installation hint (CI provisions PostgreSQL 19 client tools).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tomllib
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import pytest
from quoin_backup import (
    ENVELOPE_FIELDS,
    DatabaseFacts,
    ManifestEnvelope,
    SeparateCustodyItem,
    hash_file,
    manifest_json,
)
from quoin_backup import create_backup as quoin_create_backup
from quoin_backup import discovery as quoin_discovery
from quoin_devtools.testing import quote_identifier
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url

from app import __version__
from app import backup as backup_mod
from app.backup import (
    BackupError,
    BackupResult,
    create_backup,
    main,
    resolve_output_dir,
    resolve_pg_dump,
)
from tests.conftest import _test_database_url

_NOW = datetime(2026, 12, 15, 1, 2, 3, 456789, tzinfo=UTC)
_PASSWORD = "p@ss:w/rd-sentinel"
_DATABASE_URL = (
    "postgresql+asyncpg://backupuser:" + quote(_PASSWORD, safe="") + "@db.invalid:5544/backupdb"
)
_PAYLOAD = b"PGDMP-stub-dump-bytes"
_STAMP = "099_test_head"
_SERVER_VERSION_NUM = 190007
_CLI_SENTINEL = "cli-password-sentinel-value"
ROOT = Path(__file__).resolve().parents[1]


def _install_stub_pg_dump(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail: bool = False,
    stderr_text: str | None = None,
    major: int = 19,
) -> dict[str, object]:
    """Stub pg_dump: answers --version, records argv/env, writes payload."""

    captured: dict[str, object] = {}

    def fake_run(
        argv: list[str],
        env: dict[str, str] | None = None,
        capture_output: bool | None = None,
        text: bool | None = None,
        check: bool | None = None,
        **kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        if len(argv) > 1 and argv[1] == "--version":
            captured["version_argv"] = list(argv)
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"pg_dump (PostgreSQL) {major}.7\n", stderr=""
            )
        captured["argv"] = list(argv)
        captured["env"] = dict(env or {})
        target = Path(argv[argv.index("-f") + 1])
        target.write_bytes(b"PARTIAL-JUNK" if fail else _PAYLOAD)
        return subprocess.CompletedProcess(
            argv,
            1 if fail else 0,
            stdout="",
            stderr=(stderr_text if stderr_text is not None else "stub pg_dump exploded")
            if fail
            else "",
        )

    monkeypatch.setattr(quoin_discovery.shutil, "which", lambda _name: "/fake/pg_dump")
    monkeypatch.setattr(backup_mod.subprocess, "run", fake_run)
    return captured


def _stub_facts(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stamp: str = _STAMP,
    server_version_num: int = _SERVER_VERSION_NUM,
) -> None:
    def fake_facts(_url: str, *, password: str | None = None) -> tuple[str, int]:
        return stamp, server_version_num

    monkeypatch.setattr(backup_mod, "_read_database_facts", fake_facts)


def _fail_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_facts(_url: str, *, password: str | None = None) -> tuple[str, int]:
        raise BackupError(
            "expected exactly one alembic_version stamp, found 0; "
            "refusing to back up an unstamped database"
        )

    monkeypatch.setattr(backup_mod, "_read_database_facts", fake_facts)


def _seed_attachments(root: Path) -> dict[str, bytes]:
    files = {
        "aaa/keep.txt": b"keep-bytes",
        "bbb/nested/deep.bin": b"\x00\x01\x02binary",
        "zzz-last.txt": b"tail",
    }
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (root / "upx").mkdir(parents=True, exist_ok=True)
    (root / "upx" / ".part-deadbeef").write_bytes(b"partial-upload")
    (root / "emptydir").mkdir(parents=True, exist_ok=True)
    return files


def _run_producer(
    tmp_path: Path,
    *,
    out_dir: Path | None = None,
    attachments_dir: Path | None = None,
) -> BackupResult:
    return create_backup(
        out_dir if out_dir is not None else tmp_path / "out",
        pg_dump_bin="pg_dump",
        attachments_dir=attachments_dir
        if attachments_dir is not None
        else tmp_path / "attachments-missing",
        now=_NOW,
        database_url=_DATABASE_URL,
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_quoin_backup_pin_and_lock() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "quoin-backup==0.2.0" in project["project"]["dependencies"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {entry["name"]: entry["version"] for entry in lock["package"]}
    assert locked["quoin-backup"] == "0.2.0"


def test_quoin_backup_adopted_helpers_are_the_package_symbols() -> None:
    import quoin_backup

    assert backup_mod.BackupError is quoin_backup.BackupError
    assert backup_mod.BackupStaging is quoin_backup.BackupStaging
    assert backup_mod.DatabaseFacts is quoin_backup.DatabaseFacts
    assert backup_mod.redact_secret is quoin_backup.redact_secret
    assert backup_mod.normalize_utc is quoin_backup.normalize_utc
    assert backup_mod.unique_run_stamp is quoin_backup.unique_run_stamp


def test_manifest_envelope_and_dump_hash_match_quoin_backup_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    result = _run_producer(tmp_path)

    manifest_text = result.manifest_path.read_text(encoding="utf-8")
    manifest = json.loads(manifest_text)
    custody_note = manifest["separate_custody"][0]["note"]
    expected_envelope = ManifestEnvelope(
        app_version=__version__,
        method=backup_mod._METHOD,
        format_version=backup_mod._MANIFEST_FORMAT_VERSION,
        separate_custody=(
            SeparateCustodyItem("DATABASE_URL", "environment-variable", custody_note),
        ),
    ).as_dict(_NOW)
    assert {key: manifest[key] for key in ENVELOPE_FIELDS} == expected_envelope
    assert list(manifest)[: len(ENVELOPE_FIELDS)] == list(ENVELOPE_FIELDS)
    assert manifest_text == manifest_json(manifest)

    dump_digest = hash_file(result.manifest_path.parent / result.dump_file_name)
    assert manifest["dump"] == {
        "file": result.dump_file_name,
        "sha256": dump_digest.sha256,
        "size_bytes": dump_digest.size_bytes,
    }
    assert manifest["dump"]["sha256"] == _sha256(_PAYLOAD)


def test_dispatch_manifest_matches_quoin_backup_producer_for_same_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    dispatch_result = _run_producer(tmp_path / "dispatch")
    dispatch_manifest = json.loads(dispatch_result.manifest_path.read_text(encoding="utf-8"))

    def package_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(
                argv, 0, stdout="pg_dump (PostgreSQL) 19.7)\n", stderr=""
            )
        Path(argv[argv.index("-f") + 1]).write_bytes(_PAYLOAD)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    package_result = quoin_create_backup(
        tmp_path / "package",
        facts=DatabaseFacts.from_dsn(_DATABASE_URL),
        app_version=__version__,
        method=backup_mod._METHOD,
        pg_dump_bin="pg_dump",
        server_version_num=_SERVER_VERSION_NUM,
        dump_name="dispatch.dump",
        separate_custody=(
            SeparateCustodyItem(
                "DATABASE_URL",
                "environment-variable",
                dispatch_manifest["separate_custody"][0]["note"],
            ),
        ),
        manifest_extras=lambda context: {"attachments": {"file_count": 1}},
        now=_NOW,
        environ={},
        runner=package_runner,
    )
    package_manifest = json.loads(package_result.manifest_path.read_text(encoding="utf-8"))
    assert {key: dispatch_manifest[key] for key in ENVELOPE_FIELDS} == {
        key: package_manifest[key] for key in ENVELOPE_FIELDS
    }
    assert dispatch_manifest["dump"]["sha256"] == package_manifest["dump"]["sha256"]


def test_dsn_facts_match_quoin_backup_contract() -> None:
    facts = DatabaseFacts.from_dsn(_DATABASE_URL)
    assert facts.database == "backupdb"
    assert facts.host == "db.invalid"
    assert facts.port == 5544
    assert facts.username == "backupuser"
    assert facts.password == _PASSWORD
    assert _PASSWORD not in repr(facts)
    assert _PASSWORD not in facts.safe_dsn


def test_redaction_matches_quoin_backup_contract() -> None:
    encoded = quote(_PASSWORD, safe="")
    mixed = re.sub(
        r"%([0-9A-Fa-f]{2})",
        lambda match: (
            "%"
            + "".join(
                char.lower() if index % 2 else char.upper()
                for index, char in enumerate(match.group(1))
            )
        ),
        encoded,
    )
    redacted = backup_mod.redact_secret(f"raw={_PASSWORD} enc={encoded} mixed={mixed}", _PASSWORD)
    assert _PASSWORD not in redacted
    assert encoded not in redacted
    assert mixed not in redacted


def test_success_manifest_hashes_and_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    attachments_root = tmp_path / "attachments"
    seeded = _seed_attachments(attachments_root)

    result = _run_producer(tmp_path, out_dir=tmp_path / "out", attachments_dir=attachments_root)

    manifest_path = result.manifest_path
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    out_dir = manifest_path.parent
    assert manifest["format_version"] == 1
    assert manifest["app_version"] == __version__
    assert manifest["created_at"] == "2026-12-15T01:02:03.456789Z"
    assert manifest["database"] == {"name": "backupdb", "alembic_version": _STAMP}
    assert manifest["dump"]["file"] == result.dump_file_name
    assert manifest["dump"]["sha256"] == _sha256(_PAYLOAD)
    assert manifest["dump"]["size_bytes"] == len(_PAYLOAD)
    # Hashes verify over the final published files, not just the staging area.
    assert _sha256((out_dir / manifest["dump"]["file"]).read_bytes()) == manifest["dump"]["sha256"]
    assert (
        _sha256((out_dir / manifest["attachments"]["file"]).read_bytes())
        == manifest["attachments"]["sha256"]
    )
    assert manifest["attachments"]["source_present"] is True
    assert manifest["attachments"]["file_count"] == len(seeded)
    assert manifest["attachments"]["excluded_part_files"] == 1
    assert manifest["attachments"]["skipped_symlinks"] == 0
    by_path = {f["path"]: f for f in manifest["attachments"]["files"]}
    assert sorted(by_path) == sorted(seeded)
    for rel, data in seeded.items():
        assert by_path[rel]["sha256"] == _sha256(data)
        assert by_path[rel]["size_bytes"] == len(data)
    assert manifest["separate_custody"][0]["name"] == "DATABASE_URL"

    # Tarball contents round-trip byte for byte; the .part- temp is absent.
    with tarfile.open(out_dir / manifest["attachments"]["file"], "r:gz") as tar:
        assert sorted(tar.getnames()) == sorted(seeded)
        for rel, data in seeded.items():
            member = tar.extractfile(rel)
            assert member is not None
            assert member.read() == data

    # Credential plumbing: PGPASSWORD env only, never argv.
    argv_obj = captured["argv"]
    env_obj = captured["env"]
    assert isinstance(argv_obj, list)
    assert isinstance(env_obj, dict)
    argv: list[str] = argv_obj
    environments: dict[str, str] = env_obj
    assert "-Fc" in argv
    joined = " ".join(argv)
    assert _PASSWORD not in joined
    assert quote(_PASSWORD, safe="") not in joined
    assert environments["PGPASSWORD"] == _PASSWORD


def test_secrets_absent_from_all_output_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    monkeypatch.setenv("DISPATCH_CLI_PASSWORD", _CLI_SENTINEL)
    monkeypatch.setenv("DATABASE_URL", _DATABASE_URL)
    attachments_root = tmp_path / "attachments"
    _seed_attachments(attachments_root)

    result = _run_producer(tmp_path, out_dir=tmp_path / "out", attachments_dir=attachments_root)

    out_dir = result.manifest_path.parent
    forbidden = [
        _PASSWORD.encode(),
        quote(_PASSWORD, safe="").encode(),
        _CLI_SENTINEL.encode(),
        _DATABASE_URL.encode(),
    ]
    for path in out_dir.iterdir():
        blob = path.read_bytes()
        for needle in forbidden:
            assert needle not in blob, path.name


def test_pg_dump_failure_redacts_password_and_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stderr_text = f"boom raw={_PASSWORD} enc={quote(_PASSWORD, safe='')}"
    _install_stub_pg_dump(monkeypatch, fail=True, stderr_text=stderr_text)
    _stub_facts(monkeypatch)
    out_dir = tmp_path / "out"
    attachments_root = tmp_path / "att"
    _seed_attachments(attachments_root)
    with pytest.raises(BackupError, match="pg_dump failed with exit code 1") as excinfo:
        _run_producer(tmp_path, out_dir=out_dir, attachments_dir=attachments_root)
    message = str(excinfo.value)
    assert _PASSWORD not in message
    assert quote(_PASSWORD, safe="") not in message
    assert "***" in message
    assert list(out_dir.iterdir()) == []


def test_manifest_publish_failure_cleans_published_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    real_replace = os.replace

    def flaky_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if str(dst).endswith("-manifest.json"):
            raise OSError("simulated rename failure")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    out_dir = tmp_path / "out"
    with pytest.raises(BackupError, match="backup failed"):
        _run_producer(tmp_path, out_dir=out_dir)
    assert list(out_dir.iterdir()) == []


def test_missing_binary_clear_error_and_cli_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(quoin_discovery.shutil, "which", lambda _name: None)
    out_dir = tmp_path / "out"
    with pytest.raises(BackupError, match="pg_dump binary not found"):
        create_backup(out_dir, pg_dump_bin="pg_dump", database_url=_DATABASE_URL)
    assert not out_dir.exists()

    rc = main(["--output-dir", str(tmp_path / "cli-out"), "--pg-dump-bin", "pg_dump"])
    assert rc == 1
    assert "pg_dump binary not found" in capsys.readouterr().err


def test_resolve_pg_dump_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quoin_discovery.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.delenv("DISPATCH_PG_DUMP_BIN", raising=False)
    assert resolve_pg_dump("explicit-bin") == "/bin/explicit-bin"
    assert resolve_pg_dump(None) == "/bin/pg_dump"
    monkeypatch.setenv("DISPATCH_PG_DUMP_BIN", "env-bin")
    assert resolve_pg_dump(None) == "/bin/env-bin"
    assert resolve_pg_dump("explicit-bin") == "/bin/explicit-bin"


def test_resolve_output_dir_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    explicit = tmp_path / "explicit"
    monkeypatch.setenv("DISPATCH_BACKUP_DIR", str(tmp_path / "from-env"))
    assert resolve_output_dir(explicit) == explicit
    assert resolve_output_dir(None) == tmp_path / "from-env"
    monkeypatch.delenv("DISPATCH_BACKUP_DIR")
    monkeypatch.chdir(tmp_path)
    assert resolve_output_dir(None) == tmp_path / "data" / "backups"


def test_rerun_same_timestamp_never_clobbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    first = _run_producer(tmp_path)
    first_manifest_text = first.manifest_path.read_text(encoding="utf-8")
    second = _run_producer(tmp_path)

    assert second.manifest_path != first.manifest_path
    assert second.dump_file_name != first.dump_file_name
    assert first.manifest_path.read_text(encoding="utf-8") == first_manifest_text
    out_dir = first.manifest_path.parent
    assert len(list(out_dir.glob("*-manifest.json"))) == 2
    assert len(list(out_dir.glob("*.dump"))) == 2
    assert len(list(out_dir.glob("*.tar.gz"))) == 2


def test_extra_artifact_collision_uses_suffix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    stamp = "20261215T010203-456789Z"
    # An earlier run left one extra artifact at this stamp; the shared stamp
    # helper must treat the attachment name as colliding too, not only the
    # dump/manifest names.
    existing = out_dir / f"{stamp}-attachments.tar.gz"
    existing.write_bytes(b"earlier-artifact")

    result = _run_producer(tmp_path, out_dir=out_dir)

    assert result.manifest_path.name == f"{stamp}-1-manifest.json"
    assert result.dump_file_name == f"{stamp}-1-dispatch.dump"
    assert result.attachments_file_name == f"{stamp}-1-attachments.tar.gz"
    assert existing.read_bytes() == b"earlier-artifact"


@pytest.mark.parametrize(
    "now",
    [
        datetime(2026, 12, 15, 1, 2, 3, 456789),
        datetime(2026, 12, 15, 3, 2, 3, 456789, tzinfo=timezone(timedelta(hours=2))),
        datetime(2026, 12, 14, 20, 2, 3, 456789, tzinfo=timezone(timedelta(hours=-5))),
    ],
)
def test_now_is_normalized_to_utc(
    now: datetime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    result = create_backup(
        tmp_path / "out",
        pg_dump_bin="pg_dump",
        attachments_dir=tmp_path / "attachments-missing",
        now=now,
        database_url=_DATABASE_URL,
    )
    assert result.created_at == _NOW
    assert result.created_at.tzinfo == UTC
    assert result.manifest_path.name == "20261215T010203-456789Z-manifest.json"
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["created_at"] == "2026-12-15T01:02:03.456789Z"


def test_stamp_precheck_fails_before_any_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _fail_facts(monkeypatch)
    out_dir = tmp_path / "out"
    with pytest.raises(BackupError, match="alembic_version"):
        _run_producer(tmp_path, out_dir=out_dir)
    assert not out_dir.exists()


def test_pg_dump_version_mismatch_fails_before_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch, major=18)
    _stub_facts(monkeypatch)
    out_dir = tmp_path / "out"
    with pytest.raises(BackupError, match="cannot dump server major 19"):
        _run_producer(tmp_path, out_dir=out_dir)
    assert not out_dir.exists()


def test_newer_pg_dump_major_is_allowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_stub_pg_dump(monkeypatch, major=20)
    _stub_facts(monkeypatch)
    result = _run_producer(tmp_path)
    assert result.pg_dump_major == 20
    assert result.server_version_num == _SERVER_VERSION_NUM


def test_missing_attachments_root_is_empty_tarball(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    result = _run_producer(tmp_path, attachments_dir=tmp_path / "does-not-exist")
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["attachments"]["source_present"] is False
    assert manifest["attachments"]["file_count"] == 0
    tar_path = result.manifest_path.parent / manifest["attachments"]["file"]
    with tarfile.open(tar_path, "r:gz") as tar:
        assert tar.getnames() == []


def test_symlinks_are_never_archived(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    root = tmp_path / "attachments"
    root.mkdir()
    (root / "real.txt").write_bytes(b"real")
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_bytes(b"outside-secret")
    try:
        os.symlink(outside_dir / "secret.txt", root / "link.txt")
        os.symlink(outside_dir, root / "linkdir", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable on this host: {exc}")

    result = _run_producer(tmp_path, out_dir=tmp_path / "out", attachments_dir=root)
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["attachments"]["file_count"] == 1
    assert manifest["attachments"]["skipped_symlinks"] == 2
    tar_path = result.manifest_path.parent / manifest["attachments"]["file"]
    with tarfile.open(tar_path, "r:gz") as tar:
        assert tar.getnames() == ["real.txt"]
    assert b"outside-secret" not in tar_path.read_bytes()


def test_cli_backup_subcommand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.cli import main as cli_main

    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    seeded = _seed_attachments(tmp_path / "attachments")
    monkeypatch.setenv("DATABASE_URL", _DATABASE_URL)
    monkeypatch.setenv("DISPATCH_ATTACHMENT_DIR", str(tmp_path / "attachments"))

    rc = cli_main(["backup", "--output-dir", str(tmp_path / "cli-out")])

    assert rc == 0
    out = capsys.readouterr().out
    assert "Backup complete" in out
    manifests = list((tmp_path / "cli-out").glob("*-manifest.json"))
    assert len(manifests) == 1
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest["attachments"]["file_count"] == len(seeded)


def test_module_main_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", _DATABASE_URL)
    monkeypatch.setenv("DISPATCH_ATTACHMENT_DIR", str(tmp_path / "attachments"))
    _seed_attachments(tmp_path / "attachments")

    rc = main(["--output-dir", str(tmp_path / "mod-out")])

    assert rc == 0
    assert "Backup complete" in capsys.readouterr().out
    assert list((tmp_path / "mod-out").glob("*-manifest.json"))


def test_vanished_file_is_skipped_and_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    root = tmp_path / "attachments"
    root.mkdir()
    (root / "real.txt").write_bytes(b"real")
    real_collect = backup_mod._collect_attachment_files

    def fake_collect(
        collect_root: Path,
    ) -> tuple[list[tuple[Path, str]], int, int]:
        files, part_count, symlink_count = real_collect(collect_root)
        files.append((collect_root / "ghost.txt", "ghost.txt"))
        files.sort(key=lambda item: item[1])
        return files, part_count, symlink_count

    monkeypatch.setattr(backup_mod, "_collect_attachment_files", fake_collect)

    result = _run_producer(tmp_path, out_dir=tmp_path / "out", attachments_dir=root)
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["attachments"]["file_count"] == 1
    assert manifest["attachments"]["skipped_vanished_files"] == 1
    assert [f["path"] for f in manifest["attachments"]["files"]] == ["real.txt"]


def test_output_inside_attachments_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_stub_pg_dump(monkeypatch)
    _stub_facts(monkeypatch)
    root = tmp_path / "attachments"
    root.mkdir()
    out_dir = root / "backups"
    with pytest.raises(BackupError, match="must not be inside the attachments"):
        _run_producer(tmp_path, out_dir=out_dir, attachments_dir=root)
    assert not out_dir.exists()


_PG_CLIENT_MAJOR = 19
_PG_CLIENT_INSTALL_HINT = (
    "install postgresql-client-19 from the PostgreSQL apt repository "
    "(CI installs it in the backend job), or point DISPATCH_PG_DUMP_BIN "
    "at a pg_dump 19 binary (pg_restore 19 must also be on PATH)"
)


def _pg_client_major(binary: str, *, tool: str) -> int:
    try:
        completed = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.fail(f"could not run {tool} --version ({binary}): {exc}")
    match = re.search(rf"{tool} \(PostgreSQL\) (\d+)", completed.stdout)
    if completed.returncode != 0 or match is None:
        detail = (completed.stderr or completed.stdout).strip()
        pytest.fail(
            f"could not determine {tool} major version from {binary} --version"
            + (f": {detail}" if detail else "")
        )
    return int(match.group(1))


def _require_pg19_client_tools() -> tuple[str, str]:
    """Resolve pg_dump/pg_restore, failing closed unless both are major >= 19.

    Backup/restore integration tests must never silently skip when tooling is
    missing or stale: CI provisions postgresql-client-19, and a missing pair
    is a test failure rather than an untested restore path.
    """
    dump_candidate = os.environ.get("DISPATCH_PG_DUMP_BIN") or "pg_dump"
    pg_dump = shutil.which(dump_candidate)
    if pg_dump is None:
        pytest.fail(
            f"backup/restore integration tests need pg_dump (PostgreSQL 19): "
            f"{dump_candidate!r} not found on PATH; {_PG_CLIENT_INSTALL_HINT}"
        )
    pg_restore = shutil.which("pg_restore")
    if pg_restore is None:
        pytest.fail(
            "backup/restore integration tests need pg_restore (PostgreSQL 19) on PATH; "
            f"{_PG_CLIENT_INSTALL_HINT}"
        )
    dump_major = _pg_client_major(pg_dump, tool="pg_dump")
    if dump_major < _PG_CLIENT_MAJOR:
        pytest.fail(
            f"backup/restore integration tests need pg_dump major >= "
            f"{_PG_CLIENT_MAJOR}, got {dump_major} ({pg_dump}); {_PG_CLIENT_INSTALL_HINT}"
        )
    restore_major = _pg_client_major(pg_restore, tool="pg_restore")
    if restore_major < _PG_CLIENT_MAJOR:
        pytest.fail(
            f"backup/restore integration tests need pg_restore major >= "
            f"{_PG_CLIENT_MAJOR}, got {restore_major} ({pg_restore}); {_PG_CLIENT_INSTALL_HINT}"
        )
    return pg_dump, pg_restore


def _test_base_url() -> URL:
    return make_url(_test_database_url())


def test_require_pg19_client_tools_fails_closed_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DISPATCH_PG_DUMP_BIN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(pytest.fail.Exception, match="need pg_dump"):
        _require_pg19_client_tools()


def test_require_pg19_client_tools_rejects_old_major(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        tool = Path(argv[0]).name
        return subprocess.CompletedProcess(argv, 0, stdout=f"{tool} (PostgreSQL) 18.4\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(pytest.fail.Exception, match="pg_dump major >= 19"):
        _require_pg19_client_tools()


@pytest.mark.slow
def test_real_postgres_backup_restore_round_trip(tmp_path: Path) -> None:
    import httpx
    from alembic.script import ScriptDirectory
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.config import Settings
    from app.db import alembic_config, create_engine, create_session_factory, init_db
    from app.main import create_app
    from app.models import Attachment
    from app.storage import LocalStorageBackend
    from tests.api_helpers import (
        create_seeded_project,
        create_task,
        create_user,
        create_workspace,
    )

    pg_dump_bin, pg_restore_bin = _require_pg19_client_tools()
    base_url = _test_base_url()
    suffix = uuid.uuid4().hex[:8]
    src_db = f"dispatch_test_bk_src_{suffix}"
    dst_db = f"dispatch_test_bk_dst_{suffix}"
    for name in (src_db, dst_db):
        assert re.fullmatch(r"[a-z0-9_]+", name)
    admin_url = base_url.set(database="postgres")
    src_url = base_url.set(database=src_db).render_as_string(hide_password=False)
    dst_url = base_url.set(database=dst_db).render_as_string(hide_password=False)
    admin_rendered = admin_url.render_as_string(hide_password=False)
    heads = ScriptDirectory.from_config(alembic_config(src_url)).get_heads()
    assert len(heads) == 1
    head = heads[0]

    async def _admin(statements: list[str]) -> None:
        engine = create_async_engine(admin_rendered, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as conn:
                for statement in statements:
                    await conn.execute(text(statement))
        finally:
            await engine.dispose()

    attachments_root = tmp_path / "attachments"
    seeded_bytes = b"real-pg-drill-attachment-bytes"

    async def _seed() -> tuple[str, str, int]:
        engine = create_engine(src_url)
        try:
            factory = create_session_factory(engine)
            async with factory() as db:
                user = await create_user(db, "backup-drill-user")
                workspace = await create_workspace(db)
                project, _board, todo, _doing, _done = await create_seeded_project(db, workspace)
                task = await create_task(db, project, todo, user)
                backend = LocalStorageBackend(attachments_root)
                stored = await asyncio.to_thread(
                    backend.put, io.BytesIO(seeded_bytes), filename="drill.txt"
                )
                db.add(
                    Attachment(
                        task_id=task.id,
                        uploaded_by=user.id,
                        filename="drill.txt",
                        content_type="text/plain",
                        size_bytes=stored.size,
                        sha256=stored.sha256,
                        storage_key=stored.key,
                    )
                )
                await db.commit()
                return stored.key, stored.sha256, task.id
        finally:
            await engine.dispose()

    try:
        asyncio.run(
            _admin(
                [
                    f"CREATE DATABASE {quote_identifier(src_db)}",
                    f"CREATE DATABASE {quote_identifier(dst_db)}",
                ]
            )
        )
        asyncio.run(init_db(src_url))
        storage_key, expected_sha, task_id = asyncio.run(_seed())

        out_dir = tmp_path / "out"
        result = create_backup(
            out_dir,
            pg_dump_bin=pg_dump_bin,
            attachments_dir=attachments_root,
            database_url=src_url,
        )
        assert result.alembic_version == head
        manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
        assert manifest["database"] == {"name": src_db, "alembic_version": head}
        assert _sha256((out_dir / result.dump_file_name).read_bytes()) == result.dump_sha256
        assert (
            _sha256((out_dir / result.attachments_file_name).read_bytes())
            == result.attachments_sha256
        )

        env = dict(os.environ)
        pg_password = base_url.password
        if pg_password:
            env["PGPASSWORD"] = pg_password
        restore = subprocess.run(
            [
                pg_restore_bin,
                "-h",
                base_url.host or "127.0.0.1",
                "-p",
                str(base_url.port or 5432),
                "-U",
                base_url.username or "",
                "-d",
                dst_db,
                "--no-owner",
                str(out_dir / result.dump_file_name),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert restore.returncode == 0, restore.stderr

        restored_root = tmp_path / "restored-attachments"
        restored_root.mkdir()
        with tarfile.open(out_dir / result.attachments_file_name, "r:gz") as tar:
            tar.extractall(restored_root, filter="data")
        restored_file = restored_root / storage_key
        assert restored_file.is_file()
        assert _sha256(restored_file.read_bytes()) == expected_sha

        async def _verify() -> None:
            engine = create_engine(dst_url)
            try:
                factory = create_session_factory(engine)
                async with factory() as db:
                    stamp = (
                        await db.execute(text("SELECT version_num FROM alembic_version"))
                    ).scalar_one()
                    assert stamp == head == manifest["database"]["alembic_version"]
                    row = await db.scalar(
                        select(Attachment).where(Attachment.storage_key == storage_key)
                    )
                    assert row is not None
                    assert row.sha256 == expected_sha
                    assert row.task_id == task_id
                    joined = (
                        await db.execute(
                            text(
                                "SELECT count(*) FROM attachment a "
                                "JOIN task t ON t.id = a.task_id "
                                "WHERE a.storage_key = :key"
                            ),
                            {"key": storage_key},
                        )
                    ).scalar_one()
                    assert joined == 1
            finally:
                await engine.dispose()

            app = create_app(Settings(database_url=dst_url, attachment_dir=restored_root))
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as client:
                    ready = await client.get("/api/v1/readyz")
                    assert ready.status_code == 200
                    assert ready.json()["status"] == "ready"
                    assert ready.json()["checks"] == {"database": "ok"}
                    live = await client.get("/api/v1/healthz")
                    assert live.status_code == 200
                    assert live.json()["status"] == "ok"

        asyncio.run(_verify())
    finally:
        asyncio.run(
            _admin(
                [
                    f"DROP DATABASE IF EXISTS {quote_identifier(src_db)} WITH (FORCE)",
                    f"DROP DATABASE IF EXISTS {quote_identifier(dst_db)} WITH (FORCE)",
                ]
            )
        )


@pytest.mark.slow
def test_real_unstamped_database_fails_closed(tmp_path: Path) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    pg_dump_bin, _pg_restore_bin = _require_pg19_client_tools()
    base_url = _test_base_url()
    suffix = uuid.uuid4().hex[:8]
    db_name = f"dispatch_test_bk_raw_{suffix}"
    assert re.fullmatch(r"[a-z0-9_]+", db_name)
    admin_url = base_url.set(database="postgres").render_as_string(hide_password=False)
    raw_url = base_url.set(database=db_name).render_as_string(hide_password=False)

    async def _admin(statements: list[str]) -> None:
        engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as conn:
                for statement in statements:
                    await conn.execute(text(statement))
        finally:
            await engine.dispose()

    try:
        asyncio.run(_admin([f"CREATE DATABASE {quote_identifier(db_name)}"]))
        out_dir = tmp_path / "out"
        with pytest.raises(BackupError, match="alembic_version"):
            create_backup(
                out_dir,
                pg_dump_bin=pg_dump_bin,
                attachments_dir=tmp_path / "attachments",
                database_url=raw_url,
            )
        assert not out_dir.exists()
    finally:
        asyncio.run(_admin([f"DROP DATABASE IF EXISTS {quote_identifier(db_name)} WITH (FORCE)"]))
