"""Service-layer, realtime-publish and provider-selection tests (Task 12).

The tasks/saved-filters services must be callable with a bare session
and user (no HTTP fixtures); comment and attachment writes must publish
exactly one activity event after commit; storage/event-bus selection
must resolve by settings name with today's implementations as defaults
and fail startup on an unknown name.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from app.api import search as search_router
from app.config import Settings
from app.errors import AppError
from app.events import EVENT_BUSES, InProcessEventBus, build_event_bus, get_event_bus, set_event_bus
from app.main import create_app
from app.models import ActivityEvent
from app.schemas.tasks import TaskCreate, TaskPatch
from app.services import saved_filters as saved_filter_service
from app.services import tasks as task_service
from app.services.tasks import not_orphan_condition
from app.services.tasks import reads as task_reads
from app.storage import STORAGE_BACKENDS, LocalStorageBackend, build_storage_backend
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [
                {
                    "type": "paragraph",
                    "children": [
                        {"type": "text", "text": text},
                    ],
                }
            ],
        }
    }


async def _env(db_session, *, name: str = "Svc"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    member = await create_user(db_session, f"member-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    await add_workspace_member(db_session, workspace, owner, "owner")
    await add_workspace_member(db_session, workspace, member, "member")
    project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="SVC"
    )
    await add_project_member(db_session, project, owner, "owner")
    await add_project_member(db_session, project, member, "member")
    return {"owner": owner, "member": member, "workspace": workspace, "project": project}


def _install_recording_bus():
    seen: list = []
    bus = InProcessEventBus()
    bus.subscribe(seen.append)
    previous = get_event_bus()
    set_event_bus(bus)
    return seen, previous


# --- public condition + pure service helpers (no DB, no HTTP) ----------------


def test_not_orphan_condition_is_public_and_shared_with_search() -> None:
    condition = not_orphan_condition()
    sql = str(condition).upper()
    assert "EXISTS" in sql
    # search.py imports this exact public name from the service.
    assert search_router.not_orphan_condition is not_orphan_condition


def test_parse_key_number_service_helper() -> None:
    assert task_reads._parse_key_number("SVC-12", "SVC") == 12
    assert task_reads._parse_key_number("svc-12", "SVC") == 12
    assert task_reads._parse_key_number("OTHER-12", "SVC") is None
    assert task_reads._parse_key_number("SVC-0", "SVC") is None
    assert task_reads._parse_key_number("SVC-x", "SVC") is None


def test_saved_filter_criteria_validation_in_service() -> None:
    normalized = saved_filter_service.validate_criteria(
        {"status_ids": [1, 2], "q": None, "assignee_id": "me"}
    )
    assert normalized == {"status_ids": [1, 2], "assignee_id": "me"}
    with pytest.raises(AppError) as caught:
        saved_filter_service.validate_criteria({"bogus": 1})
    assert caught.value.status == 422
    with pytest.raises(AppError):
        saved_filter_service.validate_criteria({"due": "someday"})


# --- tasks service callable without HTTP -------------------------------------


async def test_tasks_service_crud_without_http(db_session) -> None:
    env = await _env(db_session)
    seen, previous = _install_recording_bus()
    try:
        created = await task_service.create_task(
            db_session,
            env["owner"],
            project_id=env["project"].id,
            payload=TaskCreate(title="Service-created task"),
        )
    finally:
        set_event_bus(previous)
    assert created.title == "Service-created task"
    assert created.key.startswith("SVC-")
    assert [event.verb for event in seen] == ["task.created"]
    assert seen[0].task_id == created.id

    listed = await task_service.list_tasks(db_session, env["member"], project_id=env["project"].id)
    assert [item.id for item in listed.items] == [created.id]

    patched = await task_service.update_task(
        db_session,
        env["owner"],
        task_id=created.id,
        payload=TaskPatch(title="Renamed in service", version=created.version),
    )
    assert patched.title == "Renamed in service"
    assert patched.version == created.version + 1


# --- comments / attachments publish after commit ------------------------------


async def test_comment_create_publishes_after_commit(authed_client, db_session) -> None:
    env = await _env(db_session, name="CommentPublish")
    seen, previous = _install_recording_bus()
    try:
        async with authed_client(env["owner"]) as client:
            created = await client.post(
                f"/api/v1/projects/{env['project'].id}/tasks", json={"title": "Discuss"}
            )
            assert created.status_code == 201, created.text
            task_id = created.json()["id"]
            seen.clear()
            response = await client.post(
                f"/api/v1/tasks/{task_id}/comments", json={"body_json": _doc("hello")}
            )
            assert response.status_code == 201, response.text
    finally:
        set_event_bus(previous)
    assert [event.verb for event in seen] == ["comment.added"]
    event = seen[0]
    assert event.task_id == task_id
    assert event.project_id == env["project"].id
    row = await db_session.get(ActivityEvent, event.activity_id)
    assert row is not None and row.verb == "comment.added" and row.task_id == task_id


async def test_attachment_upload_publishes_after_commit(
    authed_client, db_session, app, tmp_path: Path
) -> None:
    env = await _env(db_session, name="AttachPublish")
    app.state.storage = LocalStorageBackend(tmp_path / "store")
    seen, previous = _install_recording_bus()
    try:
        async with authed_client(env["owner"]) as client:
            created = await client.post(
                f"/api/v1/projects/{env['project'].id}/tasks", json={"title": "Files"}
            )
            assert created.status_code == 201, created.text
            task_id = created.json()["id"]
            seen.clear()
            response = await client.post(
                f"/api/v1/tasks/{task_id}/attachments",
                files={"file": ("note.txt", b"hello service", "text/plain")},
            )
            assert response.status_code == 201, response.text
    finally:
        set_event_bus(previous)
    assert [event.verb for event in seen] == ["attachment.added"]
    event = seen[0]
    assert event.task_id == task_id
    assert event.project_id == env["project"].id
    row = await db_session.get(ActivityEvent, event.activity_id)
    assert row is not None and row.verb == "attachment.added" and row.task_id == task_id
    stored = (
        await db_session.scalars(select(ActivityEvent).where(ActivityEvent.id == row.id))
    ).one()
    assert stored.changes == {"filename": "note.txt"}


# --- named provider selection --------------------------------------------------


class _FakeStorageBackend(LocalStorageBackend):
    marker = "fake"


class _FakeEventBus(InProcessEventBus):
    marker = "fakebus"


def test_provider_defaults_are_todays_implementations(tmp_path: Path) -> None:
    settings = Settings()
    assert settings.storage_backend == "local"
    assert settings.event_bus == "inprocess"
    previous = get_event_bus()
    try:
        app = create_app(Settings(attachment_dir=tmp_path))
    finally:
        set_event_bus(previous)
    assert isinstance(app.state.storage, LocalStorageBackend)
    assert app.state.storage.root == tmp_path
    assert isinstance(app.state.event_bus, InProcessEventBus)


def test_fake_providers_selected_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(STORAGE_BACKENDS, "fake", _FakeStorageBackend)
    monkeypatch.setitem(EVENT_BUSES, "fakebus", _FakeEventBus)
    previous = get_event_bus()
    try:
        app = create_app(
            Settings(storage_backend="fake", event_bus="fakebus", attachment_dir=tmp_path)
        )
    finally:
        set_event_bus(previous)
    assert isinstance(app.state.storage, _FakeStorageBackend)
    assert isinstance(app.state.event_bus, _FakeEventBus)
    assert isinstance(build_storage_backend("fake", tmp_path), _FakeStorageBackend)
    assert isinstance(build_event_bus("fakebus"), _FakeEventBus)


def test_provider_name_normalisation() -> None:
    settings = Settings(storage_backend=" LOCAL ", event_bus="InProcess")
    assert settings.storage_backend == "local"
    assert settings.event_bus == "inprocess"


def test_unknown_storage_backend_fails_startup_naming_valid_keys(tmp_path: Path) -> None:
    previous = get_event_bus()
    try:
        with pytest.raises(ValueError, match="valid backends: local"):
            create_app(Settings(storage_backend="nope", attachment_dir=tmp_path))
        with pytest.raises(ValueError, match="valid backends"):
            build_storage_backend("nope", tmp_path)
    finally:
        set_event_bus(previous)


def test_unknown_event_bus_fails_startup_naming_valid_keys() -> None:
    previous = get_event_bus()
    try:
        with pytest.raises(ValueError, match="valid event buses: inprocess"):
            create_app(Settings(event_bus="nope"))
        with pytest.raises(ValueError, match="valid event buses"):
            build_event_bus("nope")
    finally:
        set_event_bus(previous)
