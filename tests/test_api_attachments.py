"""Task 11 attachments: streaming storage, visibility, sniffing, counts."""

from __future__ import annotations

import hashlib
import logging
from io import BytesIO
from pathlib import Path

import pytest
from sqlalchemy import event, select

from app.models import ActivityEvent, Attachment, utcnow
from app.storage import (
    FileTooLargeError,
    LocalStorageBackend,
    sanitize_filename,
    sniff_content_type,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
    error_fields,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _configure(app, tmp_path: Path, *, max_bytes: int = 1024 * 1024) -> LocalStorageBackend:
    backend = LocalStorageBackend(tmp_path / "store")
    app.state.storage = backend
    app.state.settings.attachment_max_bytes = max_bytes
    return backend


async def _env(db_session, *, name: str = "Attach"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    other = await create_user(db_session, f"other-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in (
        (owner, "owner"),
        (admin, "member"),
        (member, "member"),
        (other, "member"),
        (viewer, "viewer"),
    ):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="ATT"
    )
    for user, role in (
        (owner, "owner"),
        (admin, "admin"),
        (member, "member"),
        (other, "member"),
        (viewer, "viewer"),
    ):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "admin": admin,
        "member": member,
        "other": other,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "board": board,
        "todo": todo,
    }


async def _task(client, env, title: str = "Attachable") -> dict:
    response = await client.post(
        f"/api/v1/projects/{env['project'].id}/tasks", json={"title": title}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _upload(
    client, task_id: int, *, filename: str, content: bytes, ctype: str, comment_id=None
):
    data = {"comment_id": str(comment_id)} if comment_id is not None else None
    return await client.post(
        f"/api/v1/tasks/{task_id}/attachments",
        files={"file": (filename, content, ctype)},
        data=data,
    )


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [{"type": "text", "text": text}],
                }
            ],
        }
    }


async def _seed_attachment(
    db_session, task_id: int, user_id: int, name: str, *, deleted: bool = False
) -> Attachment:
    row = Attachment(
        task_id=task_id,
        uploaded_by=user_id,
        filename=name,
        content_type="text/plain",
        size_bytes=1,
        sha256="0" * 64,
        storage_key=f"seed/{name}",
        deleted_at=utcnow() if deleted else None,
    )
    db_session.add(row)
    await db_session.commit()
    return row


# --- storage unit tests -------------------------------------------------------


def test_sanitize_filename_cases() -> None:
    assert sanitize_filename("../../evil.txt") == "evil.txt"
    assert sanitize_filename("..\\..\\evil.txt") == "evil.txt"
    assert sanitize_filename("/abs/path/report.pdf") == "report.pdf"
    assert sanitize_filename("a\x01b\x7fc.txt") == "abc.txt"
    assert sanitize_filename("") == "file"
    assert sanitize_filename("..") == "file"
    assert sanitize_filename("...") == "file"
    long_name = "a" * 300 + ".txt"
    sanitized = sanitize_filename(long_name)
    assert len(sanitized) == 255
    assert sanitized.endswith(".txt")


def test_sniff_content_type_table() -> None:
    assert sniff_content_type(PNG_BYTES, "text/plain") == "image/png"
    assert sniff_content_type(b"\xff\xd8\xff\xe0" + b"\x00" * 8, "text/plain") == "image/jpeg"
    assert sniff_content_type(b"GIF89a" + b"\x00" * 8, "text/plain") == "image/gif"
    assert (
        sniff_content_type(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 4, "text/plain") == "image/webp"
    )
    assert sniff_content_type(b"%PDF-1.7\n", "text/plain") == "application/pdf"
    assert sniff_content_type("héllo\n".encode(), "application/octet-stream") == "text/plain"
    # Binary fallback: declared wins, else octet-stream.
    assert sniff_content_type(b"\x00\x01\x02", "application/zip") == "application/zip"
    assert sniff_content_type(b"\x00\x01\x02", None) == "application/octet-stream"
    assert sniff_content_type(b"\x00\x01\x02", "") == "application/octet-stream"
    assert sniff_content_type(b"", "text/csv; charset=utf-8") == "text/csv"


def test_local_storage_round_trip_and_traversal(tmp_path: Path) -> None:
    backend = LocalStorageBackend(tmp_path / "store")
    payload = b"hello\x00world"
    stored = backend.put(BytesIO(payload), filename="../../evil.txt", max_bytes=100)
    key_uuid, stored_name = stored.key.split("/", 1)
    assert stored_name == "evil.txt"
    assert len(key_uuid) == 32
    assert stored.size == len(payload)
    assert stored.sha256 == hashlib.sha256(payload).hexdigest()
    resolved = (tmp_path / "store" / stored.key).resolve()
    assert (tmp_path / "store").resolve() in resolved.parents
    with backend.open(stored.key) as handle:
        assert handle.read() == payload
    backend.delete(stored.key)
    assert not resolved.exists()


def test_local_storage_oversize_leaves_no_partial(tmp_path: Path) -> None:
    backend = LocalStorageBackend(tmp_path / "store")
    with pytest.raises(FileTooLargeError):
        backend.put(BytesIO(b"x" * 64), filename="big.bin", max_bytes=10)
    leftovers = [p for p in (tmp_path / "store").rglob("*") if p.is_file()]
    assert leftovers == []


# --- API tests ----------------------------------------------------------------


async def test_upload_download_round_trip_sha_and_activity(
    authed_client, db_session, app, tmp_path
) -> None:
    backend = _configure(app, tmp_path)
    env = await _env(db_session, name="Roundtrip")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        payload = "résumé payload\n".encode()
        uploaded = await _upload(
            client, task["id"], filename="résumé.txt", content=payload, ctype="text/plain"
        )
        assert uploaded.status_code == 201, uploaded.text
        body = uploaded.json()
        assert body["filename"] == "résumé.txt"
        assert body["size_bytes"] == len(payload)
        assert body["sha256"] == hashlib.sha256(payload).hexdigest()
        assert body["content_type"] == "text/plain"
        assert body["uploader"]["username"] == env["member"].username
        assert body["comment_id"] is None

        listed = await client.get(f"/api/v1/tasks/{task['id']}/attachments")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()["items"]] == [body["id"]]

        download = await client.get(f"/api/v1/attachments/{body['id']}/download")
        assert download.status_code == 200, download.text
        assert download.content == payload
        assert download.headers["x-content-type-options"] == "nosniff"
        assert download.headers["content-length"] == str(len(payload))
        disposition = download.headers["content-disposition"]
        assert "filename*=UTF-8''r%C3%A9sum%C3%A9.txt" in disposition

    stored_row = await db_session.get(Attachment, body["id"])
    assert stored_row is not None and stored_row.storage_key
    assert (backend.root / stored_row.storage_key).is_file()
    rows = (
        await db_session.scalars(
            select(ActivityEvent).where(ActivityEvent.verb == "attachment.added")
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].changes == {"filename": "résumé.txt"}
    assert backend.root.exists()


async def test_oversize_streaming_abort_leaves_no_object(
    authed_client, db_session, app, tmp_path
) -> None:
    backend = _configure(app, tmp_path, max_bytes=10)
    env = await _env(db_session, name="Oversize")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        too_big = await _upload(
            client, task["id"], filename="big.txt", content=b"x" * 64, ctype="text/plain"
        )
        assert too_big.status_code == 413, too_big.text
        assert too_big.json()["code"] == "file_too_large"
        listed = await client.get(f"/api/v1/tasks/{task['id']}/attachments")
        assert listed.json()["items"] == []
        detail = await client.get(f"/api/v1/tasks/{task['id']}")
        assert detail.json()["attachment_count"] == 0
    leftovers = [p for p in backend.root.rglob("*") if p.is_file()] if backend.root.exists() else []
    assert leftovers == []


async def test_traversal_filename_stored_safely(authed_client, db_session, app, tmp_path) -> None:
    backend = _configure(app, tmp_path)
    env = await _env(db_session, name="Traversal")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        uploaded = await _upload(
            client, task["id"], filename="../../evil.txt", content=b"evil-ok", ctype="text/plain"
        )
        assert uploaded.status_code == 201, uploaded.text
        body = uploaded.json()
        assert body["filename"] == "evil.txt"
        download = await client.get(f"/api/v1/attachments/{body['id']}/download")
        assert download.content == b"evil-ok"
    row = await db_session.get(Attachment, body["id"])
    assert row is not None and row.storage_key is not None
    assert row.storage_key.split("/", 1)[1] == "evil.txt"
    resolved = (backend.root / row.storage_key).resolve()
    assert backend.root.resolve() in resolved.parents
    assert resolved.is_file()


async def test_visibility_matrix(authed_client, db_session, app, tmp_path) -> None:
    _configure(app, tmp_path)
    env = await _env(db_session, name="Visible")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        uploaded = await _upload(
            client, task["id"], filename="shared.txt", content=b"shared", ctype="text/plain"
        )
        assert uploaded.status_code == 201, uploaded.text
        attachment_id = uploaded.json()["id"]

    async with authed_client(env["viewer"]) as client:
        assert (await client.get(f"/api/v1/tasks/{task['id']}/attachments")).status_code == 200
        download = await client.get(f"/api/v1/attachments/{attachment_id}/download")
        assert download.status_code == 200
        assert download.content == b"shared"
        denied = await _upload(
            client, task["id"], filename="nope.txt", content=b"x", ctype="text/plain"
        )
        assert denied.status_code == 403

    async with authed_client(env["outsider"]) as client:
        assert (await client.get(f"/api/v1/tasks/{task['id']}/attachments")).status_code == 404
        assert (
            await client.get(f"/api/v1/attachments/{attachment_id}/download")
        ).status_code == 404
        assert (await client.delete(f"/api/v1/attachments/{attachment_id}")).status_code == 404
        denied = await _upload(
            client, task["id"], filename="nope.txt", content=b"x", ctype="text/plain"
        )
        assert denied.status_code == 404

    async with authed_client(env["owner"]) as client:
        assert (await client.get("/api/v1/attachments/999999/download")).status_code == 404


async def test_delete_permissions_and_soft_delete(authed_client, db_session, app, tmp_path) -> None:
    backend = _configure(app, tmp_path)
    env = await _env(db_session, name="Deleting")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        first = (
            await _upload(
                client, task["id"], filename="mine.txt", content=b"mine", ctype="text/plain"
            )
        ).json()
        second = (
            await _upload(
                client, task["id"], filename="theirs.txt", content=b"theirs", ctype="text/plain"
            )
        ).json()

    async with authed_client(env["other"]) as client:
        denied = await client.delete(f"/api/v1/attachments/{first['id']}")
        assert denied.status_code == 403, denied.text

    async with authed_client(env["member"]) as client:
        assert (await client.delete(f"/api/v1/attachments/{first['id']}")).status_code == 204
        assert (await client.get(f"/api/v1/attachments/{first['id']}/download")).status_code == 404
        listed = await client.get(f"/api/v1/tasks/{task['id']}/attachments")
        assert [item["id"] for item in listed.json()["items"]] == [second["id"]]
        # Already-gone rows stay gone.
        assert (await client.delete(f"/api/v1/attachments/{first['id']}")).status_code == 404

    row = await db_session.get(Attachment, first["id"])
    assert row is not None and row.deleted_at is not None and row.storage_key
    assert not (backend.root / row.storage_key).exists()

    async with authed_client(env["admin"]) as client:
        assert (await client.delete(f"/api/v1/attachments/{second['id']}")).status_code == 204
        assert (await client.get(f"/api/v1/attachments/{second['id']}/download")).status_code == 404


async def test_object_delete_failure_is_logged_not_fatal(
    authed_client, db_session, app, tmp_path, caplog
) -> None:
    class FailingDeleteBackend(LocalStorageBackend):
        def delete(self, key: str) -> None:
            raise OSError("disk stuck")

    app.state.storage = FailingDeleteBackend(tmp_path / "store")
    app.state.settings.attachment_max_bytes = 1024 * 1024
    env = await _env(db_session, name="Orphan")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        uploaded = await _upload(
            client, task["id"], filename="orphan.txt", content=b"data", ctype="text/plain"
        )
        assert uploaded.status_code == 201, uploaded.text
        attachment_id = uploaded.json()["id"]
        with caplog.at_level(logging.ERROR, logger="dispatch.attachments"):
            deleted = await client.delete(f"/api/v1/attachments/{attachment_id}")
        assert deleted.status_code == 204, deleted.text
        assert (
            await client.get(f"/api/v1/attachments/{attachment_id}/download")
        ).status_code == 404
    assert "failed to delete storage object" in caplog.text
    row = await db_session.get(Attachment, attachment_id)
    assert row is not None and row.deleted_at is not None


async def test_sniff_wins_on_mismatch(authed_client, db_session, app, tmp_path) -> None:
    _configure(app, tmp_path)
    env = await _env(db_session, name="Sniff")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        uploaded = await _upload(
            client, task["id"], filename="image.txt", content=PNG_BYTES, ctype="text/plain"
        )
        assert uploaded.status_code == 201, uploaded.text
        assert uploaded.json()["content_type"] == "image/png"
        pdf = await _upload(
            client,
            task["id"],
            filename="doc.bin",
            content=b"%PDF-1.7 body",
            ctype="application/octet-stream",
        )
        assert pdf.json()["content_type"] == "application/pdf"


async def test_count_cap_409(authed_client, db_session, app, tmp_path) -> None:
    backend = _configure(app, tmp_path)
    env = await _env(db_session, name="Cap")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
    for index in range(100):
        db_session.add(
            Attachment(
                task_id=task["id"],
                uploaded_by=env["member"].id,
                filename=f"seed-{index}.txt",
                content_type="text/plain",
                size_bytes=1,
                sha256="0" * 64,
                storage_key=f"seed/{index}.txt",
            )
        )
    await db_session.commit()
    async with authed_client(env["member"]) as client:
        denied = await _upload(
            client, task["id"], filename="one-more.txt", content=b"x", ctype="text/plain"
        )
        assert denied.status_code == 409, denied.text
        assert denied.json()["code"] == "attachment_limit"
    leftovers = [p for p in backend.root.rglob("*") if p.is_file()] if backend.root.exists() else []
    assert leftovers == []


async def test_comment_id_validation(authed_client, db_session, app, tmp_path) -> None:
    _configure(app, tmp_path)
    env = await _env(db_session, name="Commentlink")
    async with authed_client(env["member"]) as client:
        task = await _task(client, env)
        other_task = await _task(client, env, title="Other task")
        comment = await client.post(
            f"/api/v1/tasks/{task['id']}/comments", json={"body_json": _doc("Hi")}
        )
        assert comment.status_code == 201, comment.text
        comment_id = comment.json()["id"]
        other_comment = await client.post(
            f"/api/v1/tasks/{other_task['id']}/comments", json={"body_json": _doc("Other")}
        )
        other_comment_id = other_comment.json()["id"]

        ok = await _upload(
            client,
            task["id"],
            filename="linked.txt",
            content=b"x",
            ctype="text/plain",
            comment_id=comment_id,
        )
        assert ok.status_code == 201, ok.text
        assert ok.json()["comment_id"] == comment_id

        for bad_id in (other_comment_id, 999999):
            denied = await _upload(
                client,
                task["id"],
                filename="bad.txt",
                content=b"x",
                ctype="text/plain",
                comment_id=bad_id,
            )
            assert denied.status_code == 422, denied.text
            assert "comment_id" in error_fields(denied.json())

        assert (await client.delete(f"/api/v1/comments/{comment_id}")).status_code == 204
        deleted = await _upload(
            client,
            task["id"],
            filename="bad.txt",
            content=b"x",
            ctype="text/plain",
            comment_id=comment_id,
        )
        assert deleted.status_code == 422


async def test_attachment_counts_on_list_board_detail_without_n_plus_1(
    authed_client, db_session, db_engine, app, tmp_path
) -> None:
    _configure(app, tmp_path)
    env = await _env(db_session, name="Counts")
    async with authed_client(env["member"]) as client:
        first = await _task(client, env, title="First counted")
        second = await _task(client, env, title="Second counted")
    for index in range(3):
        await _seed_attachment(db_session, first["id"], env["member"].id, f"a{index}.txt")
    await _seed_attachment(db_session, first["id"], env["member"].id, "gone.txt", deleted=True)
    await _seed_attachment(db_session, second["id"], env["member"].id, "b0.txt")

    statements: list[str] = []

    def _count(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    sync_engine = db_engine.sync_engine
    event.listen(sync_engine, "before_cursor_execute", _count)
    try:
        async with authed_client(env["member"]) as client:
            listed = await client.get(f"/api/v1/projects/{env['project'].id}/tasks")
            assert listed.status_code == 200, listed.text
    finally:
        event.remove(sync_engine, "before_cursor_execute", _count)

    grouped = [s for s in statements if "attachment" in s.lower() and "group by" in s.lower()]
    assert len(grouped) == 1, grouped
    counts = {item["id"]: item["attachment_count"] for item in listed.json()["items"]}
    assert counts[first["id"]] == 3
    assert counts[second["id"]] == 1

    async with authed_client(env["member"]) as client:
        columns = await client.get(
            f"/api/v1/projects/{env['project'].id}/boards/{env['board'].id}/columns"
        )
        assert columns.status_code == 200, columns.text
        board_counts = {
            task["id"]: task["attachment_count"]
            for column in columns.json()["columns"]
            for task in column["tasks"]
        }
        assert board_counts[first["id"]] == 3
        assert board_counts[second["id"]] == 1

        detail = await client.get(f"/api/v1/tasks/{first['id']}")
        assert detail.json()["attachment_count"] == 3
