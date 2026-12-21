"""E10: webhook subscriptions, SSRF policy, signing, outbox, retries, replay."""

from __future__ import annotations

import ast
import hashlib
import hmac
import re
import socket
import ssl
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update

from app.config import Settings
from app.events import ActivityEvent
from app.main import create_app
from app.models import WebhookDelivery, WebhookSubscription, utcnow
from app.services import projects as project_service
from app.services import workspaces as workspace_service
from app.services.settings_crypto import encrypt_secret
from app.services.webhooks import (
    WebhookOutbox,
    enqueue_activity_deliveries,
    event_type_for_verb,
)
from app.vocabularies import WEBHOOK_EVENT_TYPES
from app.webhook_delivery import (
    DELIVERY_HEADER,
    EVENT_HEADER,
    RESOLVE_TIMEOUT_SECONDS,
    RESPONSE_BODY_LIMIT,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    WebhookUrlError,
    backoff_seconds,
    run_dispatch_tick,
    sign_body,
    validate_webhook_url,
    webhook_ssl_verify,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)

SETTINGS_KEY = "k" * 40
PRIVATE_URL = "http://127.0.0.1:9/hook"


def _doc(text: str) -> dict[str, object]:
    return {
        "root": {
            "type": "root",
            "children": [{"type": "paragraph", "children": [{"type": "text", "text": text}]}],
        }
    }


def _configure_app(app, **overrides: Any) -> None:
    values: dict[str, Any] = {
        "settings_key": SecretStr(SETTINGS_KEY),
        "webhook_allow_private_targets": True,
    }
    values.update(overrides)
    app.state.settings = app.state.settings.model_copy(update=values)


async def _env(db_session, *, name: str = "Hooks"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    viewer = await create_user(db_session, f"viewer-{name.lower()}")
    outsider = await create_user(db_session, f"outsider-{name.lower()}")
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (viewer, "viewer")):
        await add_workspace_member(db_session, workspace, user, role)
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="HOK"
    )
    for user, role in ((owner, "owner"), (viewer, "viewer")):
        await add_project_member(db_session, project, user, role)
    return {
        "owner": owner,
        "viewer": viewer,
        "outsider": outsider,
        "workspace": workspace,
        "project": project,
        "todo": todo,
        "board": board,
    }


def _delivery_settings(database_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": database_url,
        "settings_key": SecretStr(SETTINGS_KEY),
        "webhook_allow_private_targets": True,
        "webhook_max_attempts": 3,
        "webhook_retry_base_seconds": 10,
        "webhook_retry_max_seconds": 60,
    }
    values.update(overrides)
    return Settings(**values)


# --- SSRF policy ----------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/hook",
        "http://[::1]:8080/hook",
        "http://10.1.2.3/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://100.64.0.1/hook",
        "http://0.0.0.0/hook",
    ],
)
async def test_private_targets_are_denied_by_default(url: str) -> None:
    with pytest.raises(WebhookUrlError):
        await validate_webhook_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/hook",
        "http://user:pass@example.com/hook",
        "http://example.com/hook#fragment",
        "http://example.com/h o o k",
        "not-a-url",
    ],
)
async def test_malformed_targets_are_denied(url: str) -> None:
    with pytest.raises(WebhookUrlError):
        await validate_webhook_url(url)


async def test_explicit_allowance_permits_private_targets() -> None:
    assert await validate_webhook_url(PRIVATE_URL, allow_private_targets=True) == PRIVATE_URL
    # A hostname allowlist entry is enough even without the global switch.
    assert await validate_webhook_url(PRIVATE_URL, allowed_hosts=("127.0.0.1",)) == PRIVATE_URL
    # CIDR entries scope an address range instead of a hostname.
    assert await validate_webhook_url(PRIVATE_URL, allowed_hosts=("127.0.0.0/8",)) == PRIVATE_URL
    # An unrelated allowlist entry changes nothing.
    with pytest.raises(WebhookUrlError):
        await validate_webhook_url(PRIVATE_URL, allowed_hosts=("example.com",))


# --- signing and backoff --------------------------------------------------------


def test_signature_is_hmac_over_timestamp_and_body() -> None:
    body = b'{"event":"task.created"}'
    timestamp = 1_700_000_000
    expected = hmac.new(b"top-secret", f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    assert sign_body("top-secret", timestamp, body) == f"v1={expected}"


def test_backoff_doubles_and_caps() -> None:
    assert backoff_seconds(1, base_seconds=30, max_seconds=3600) == 30
    assert backoff_seconds(2, base_seconds=30, max_seconds=3600) == 60
    assert backoff_seconds(5, base_seconds=30, max_seconds=3600) == 480
    assert backoff_seconds(20, base_seconds=30, max_seconds=3600) == 3600


# --- subscription CRUD ---------------------------------------------------------


async def test_subscription_crud_secret_once_and_visibility(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    async with authed_client(env["owner"]) as owner_client:
        created = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": PRIVATE_URL, "event_types": ["task.created", "comment.created"]},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        secret = body["secret"]
        assert secret and body["secret_set"] is True
        assert body["event_types"] == ["task.created", "comment.created"]
        webhook_id = body["id"]

        listed = await owner_client.get(f"/api/v1/projects/{env['project'].id}/webhooks")
        assert listed.status_code == 200, listed.text
        assert secret not in listed.text
        assert "secret_ciphertext" not in listed.text
        assert listed.json()["items"][0]["secret_set"] is True

        fetched = await owner_client.get(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}"
        )
        assert secret not in fetched.text

        patched = await owner_client.patch(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}",
            json={"is_active": False, "event_types": ["task.deleted"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["is_active"] is False
        assert patched.json()["event_types"] == ["task.deleted"]

        rotated = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}/rotate-secret"
        )
        assert rotated.status_code == 200, rotated.text
        assert rotated.json()["secret"] and rotated.json()["secret"] != secret

    async with authed_client(env["viewer"]) as viewer_client:
        denied = await viewer_client.get(f"/api/v1/projects/{env['project'].id}/webhooks")
        assert denied.status_code == 403, denied.text
    async with authed_client(env["outsider"]) as outsider_client:
        hidden = await outsider_client.get(f"/api/v1/projects/{env['project'].id}/webhooks")
        assert hidden.status_code == 404, hidden.text

    async with authed_client(env["owner"]) as owner_client:
        deleted = await owner_client.delete(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}"
        )
        assert deleted.status_code == 204, deleted.text


async def test_create_rejects_malformed_ipv6_url(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    async with authed_client(env["owner"]) as owner_client:
        response = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": "http://[::1", "event_types": ["task.created"]},
        )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_webhook_url"


async def test_create_requires_settings_key(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app, settings_key=SecretStr(""))
    async with authed_client(env["owner"]) as owner_client:
        response = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": PRIVATE_URL, "event_types": ["task.created"]},
        )
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "settings_key_missing"


async def test_create_rejects_private_target_unless_allowed(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app, webhook_allow_private_targets=False)
    async with authed_client(env["owner"]) as owner_client:
        response = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": PRIVATE_URL, "event_types": ["task.created"]},
        )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_webhook_url"


# --- outbox --------------------------------------------------------------------


async def test_task_event_is_written_to_the_outbox(
    app, authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    app.state.session_factory = session_factory
    async with authed_client(env["owner"]) as owner_client:
        created_hook = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": PRIVATE_URL, "event_types": ["task.created"]},
        )
        assert created_hook.status_code == 201, created_hook.text
        task = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Webhook me", "status_id": env["todo"].id},
        )
        assert task.status_code == 201, task.text
        deliveries = await owner_client.get(
            f"/api/v1/projects/{env['project'].id}/webhooks/{created_hook.json()['id']}/deliveries"
        )
    assert deliveries.status_code == 200, deliveries.text
    items = deliveries.json()["items"]
    assert len(items) == 1
    assert items[0]["event_type"] == "task.created"
    assert items[0]["status"] == "pending"


async def test_project_status_and_comment_events_reach_the_outbox(
    app, authed_client, db_session, session_factory
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    app.state.session_factory = session_factory
    async with authed_client(env["owner"]) as owner_client:
        hook = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={
                "url": PRIVATE_URL,
                "event_types": ["project.updated", "status.created", "comment.created"],
            },
        )
        assert hook.status_code == 201, hook.text
        patched = await owner_client.patch(
            f"/api/v1/projects/{env['project'].id}", json={"name": "Renamed project"}
        )
        assert patched.status_code == 200, patched.text
        status = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/statuses",
            json={"name": "Review", "category": "in_progress"},
        )
        assert status.status_code == 201, status.text
        task = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/tasks",
            json={"title": "Comment target", "status_id": env["todo"].id},
        )
        assert task.status_code == 201, task.text
        comment = await owner_client.post(
            f"/api/v1/tasks/{task.json()['id']}/comments",
            json={"body_json": _doc("hello"), "body_text": "hello"},
        )
        assert comment.status_code == 201, comment.text
        deliveries = await owner_client.get(
            f"/api/v1/projects/{env['project'].id}/webhooks/{hook.json()['id']}/deliveries"
        )
    events = {item["event_type"] for item in deliveries.json()["items"]}
    assert {"project.updated", "status.created", "comment.created"} <= events


# --- dispatcher ----------------------------------------------------------------


async def _seed_delivery(db_session, env, *, url: str = PRIVATE_URL) -> tuple[int, str]:
    secret = "delivery-secret"
    subscription = WebhookSubscription(
        project_id=env["project"].id,
        url=url,
        secret_ciphertext=encrypt_secret(secret, SETTINGS_KEY),
        event_types=["task.created"],
        is_active=True,
        created_by_id=env["owner"].id,
    )
    db_session.add(subscription)
    await db_session.flush()
    delivery = WebhookDelivery(
        subscription_id=subscription.id,
        activity_id=None,
        event_type="task.created",
        payload={"event": "task.created", "task_id": 7},
        status="pending",
        attempt_count=0,
        next_attempt_at=utcnow(),
    )
    db_session.add(delivery)
    await db_session.commit()
    return delivery.id, secret


async def test_dispatcher_signs_and_records_success(
    db_session, session_factory, database_url
) -> None:
    env = await _env(db_session)
    delivery_id, secret = await _seed_delivery(db_session, env)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    settings = _delivery_settings(database_url)
    result = await run_dispatch_tick(
        session_factory, settings, transport=httpx.MockTransport(handler)
    )
    assert result.succeeded == 1

    request = seen[0]
    body = request.content
    timestamp = int(request.headers[TIMESTAMP_HEADER])
    assert request.headers[SIGNATURE_HEADER] == sign_body(secret, timestamp, body)
    assert request.headers[EVENT_HEADER] == "task.created"
    assert request.headers[DELIVERY_HEADER] == str(delivery_id)

    row = await db_session.get(WebhookDelivery, delivery_id)
    await db_session.refresh(row)
    assert row.status == "succeeded"
    assert row.attempt_count == 1
    assert row.response_status == 200
    assert row.delivered_at is not None


async def test_dispatcher_retries_then_dead_letters(
    db_session, session_factory, database_url
) -> None:
    env = await _env(db_session)
    delivery_id, _secret = await _seed_delivery(db_session, env)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, text="boom")

    settings = _delivery_settings(database_url)
    transport = httpx.MockTransport(handler)
    await run_dispatch_tick(session_factory, settings, transport=transport)
    row = await db_session.get(WebhookDelivery, delivery_id)
    await db_session.refresh(row)
    assert row.status == "pending"
    assert row.attempt_count == 1
    assert row.next_attempt_at > utcnow()

    # Force the backoff window open and exhaust the remaining attempts.
    for _ in range(2):
        await db_session.execute(
            update(WebhookDelivery)
            .where(WebhookDelivery.id == delivery_id)
            .values(next_attempt_at=utcnow() - timedelta(seconds=1))
        )
        await db_session.commit()
        await run_dispatch_tick(session_factory, settings, transport=transport)
        row = await db_session.get(WebhookDelivery, delivery_id)
        await db_session.refresh(row)
    assert calls == 3
    assert row.status == "dead_letter"
    assert row.attempt_count == 3


async def test_dispatcher_410_dead_letters_and_disables_subscription(
    db_session, session_factory, database_url
) -> None:
    env = await _env(db_session)
    delivery_id, _secret = await _seed_delivery(db_session, env)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(410, text="gone")

    await run_dispatch_tick(
        session_factory,
        _delivery_settings(database_url),
        transport=httpx.MockTransport(handler),
    )
    row = await db_session.get(WebhookDelivery, delivery_id)
    await db_session.refresh(row)
    subscription = await db_session.get(WebhookSubscription, row.subscription_id)
    await db_session.refresh(subscription)
    assert row.status == "dead_letter"
    assert subscription.is_active is False


async def test_dispatcher_blocks_private_target_at_send_time(
    db_session, session_factory, database_url
) -> None:
    env = await _env(db_session)
    delivery_id, _secret = await _seed_delivery(db_session, env)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    settings = _delivery_settings(database_url, webhook_allow_private_targets=False)
    await run_dispatch_tick(session_factory, settings, transport=httpx.MockTransport(handler))
    row = await db_session.get(WebhookDelivery, delivery_id)
    await db_session.refresh(row)
    assert calls == 0
    assert row.status == "dead_letter"
    assert row.error and "blocked webhook target" in row.error


async def test_dispatcher_skips_when_advisory_lock_is_held(
    db_session, session_factory, database_url
) -> None:
    env = await _env(db_session)
    await _seed_delivery(db_session, env)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    async with session_factory() as holder:
        locked = await holder.scalar(text("SELECT pg_advisory_lock(0, :key)"), {"key": 0x57484B53})
        assert locked is None
        try:
            result = await run_dispatch_tick(
                session_factory,
                _delivery_settings(database_url),
                transport=httpx.MockTransport(handler),
            )
            assert result.skipped_locked is True
            assert calls == 0
        finally:
            await holder.execute(text("SELECT pg_advisory_unlock(0, :key)"), {"key": 0x57484B53})
            await holder.commit()


# --- replay / test delivery -----------------------------------------------------


async def test_test_delivery_and_replay(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    async with authed_client(env["owner"]) as owner_client:
        hook = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": PRIVATE_URL, "event_types": ["task.created"]},
        )
        webhook_id = hook.json()["id"]
        tested = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}/test"
        )
        assert tested.status_code == 201, tested.text
        delivery_id = tested.json()["id"]
        detail = await owner_client.get(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}/deliveries/{delivery_id}"
        )
        assert detail.status_code == 200, detail.text
        assert detail.json()["payload"]["event"] == "webhook.test"
        assert "secret" not in detail.text

        replayed = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}"
            f"/deliveries/{delivery_id}/replay"
        )
        assert replayed.status_code == 201, replayed.text
        assert replayed.json()["replay_of_id"] == delivery_id
        assert replayed.json()["status"] == "pending"
        replayed_detail = await owner_client.get(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}"
            f"/deliveries/{replayed.json()['id']}"
        )
    assert replayed_detail.json()["payload"] == detail.json()["payload"]


async def test_subscription_row_never_exposes_ciphertext(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    async with authed_client(env["owner"]) as owner_client:
        hook = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": PRIVATE_URL, "event_types": ["task.created"]},
        )
    stored = await db_session.scalar(
        select(WebhookSubscription).where(WebhookSubscription.id == hook.json()["id"])
    )
    assert stored is not None
    assert stored.secret_ciphertext
    assert hook.json()["secret"] not in stored.secret_ciphertext


# --- follow-up fixes (review) --------------------------------------------------


async def test_transient_resolution_failure_is_classified_retryable(monkeypatch) -> None:
    async def failing(host: str, port: int) -> list[tuple[int, str]]:
        raise OSError("temporary DNS failure")

    monkeypatch.setattr("app.webhook_delivery._resolve", failing)
    with pytest.raises(WebhookUrlError) as caught:
        await validate_webhook_url(PRIVATE_URL)
    assert caught.value.transient is True


async def test_permanent_policy_denial_is_not_transient() -> None:
    with pytest.raises(WebhookUrlError) as caught:
        await validate_webhook_url(PRIVATE_URL)
    assert caught.value.transient is False


async def test_dispatcher_retries_transient_resolution_failure(
    db_session, session_factory, database_url, monkeypatch
) -> None:
    import app.webhook_delivery as delivery_module

    env = await _env(db_session)
    delivery_id, _secret = await _seed_delivery(db_session, env)
    real_resolve = delivery_module._resolve

    async def failing(host: str, port: int) -> list[tuple[int, str]]:
        raise OSError("temporary DNS failure")

    monkeypatch.setattr(delivery_module, "_resolve", failing)
    settings = _delivery_settings(database_url)
    result = await run_dispatch_tick(
        session_factory,
        settings,
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
    )
    assert result.retried == 1
    row = await db_session.get(WebhookDelivery, delivery_id)
    await db_session.refresh(row)
    assert row.status == "pending"
    assert row.attempt_count == 1
    assert row.next_attempt_at > utcnow()

    # Resolver recovers: the next due attempt succeeds instead of staying dead.
    monkeypatch.setattr(delivery_module, "_resolve", real_resolve)
    await db_session.execute(
        update(WebhookDelivery)
        .where(WebhookDelivery.id == delivery_id)
        .values(next_attempt_at=utcnow() - timedelta(seconds=1))
    )
    await db_session.commit()
    result = await run_dispatch_tick(
        session_factory,
        settings,
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
    )
    assert result.succeeded == 1
    await db_session.refresh(row)
    assert row.status == "succeeded"


async def test_dispatcher_truncates_a_huge_response_body(
    db_session, session_factory, database_url
) -> None:
    env = await _env(db_session)
    delivery_id, _secret = await _seed_delivery(db_session, env)
    huge = b"x" * (RESPONSE_BODY_LIMIT * 5)

    result = await run_dispatch_tick(
        session_factory,
        _delivery_settings(database_url),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=huge)),
    )
    assert result.succeeded == 1
    row = await db_session.get(WebhookDelivery, delivery_id)
    await db_session.refresh(row)
    assert row.response_body is not None
    assert row.response_body.endswith("...[truncated]")
    assert len(row.response_body) <= RESPONSE_BODY_LIMIT + len("...[truncated]")


async def test_dispatcher_410_dead_letters_sibling_deliveries(
    db_session, session_factory, database_url
) -> None:
    env = await _env(db_session)
    delivery_id, _secret = await _seed_delivery(db_session, env)
    first = await db_session.get(WebhookDelivery, delivery_id)
    sibling = WebhookDelivery(
        subscription_id=first.subscription_id,
        activity_id=(first.activity_id or 0) + 1000,
        event_type="task.created",
        payload={"event": "task.created", "sibling": True},
        status="pending",
        attempt_count=0,
        next_attempt_at=utcnow(),
    )
    db_session.add(sibling)
    await db_session.commit()

    await run_dispatch_tick(
        session_factory,
        _delivery_settings(database_url),
        transport=httpx.MockTransport(lambda request: httpx.Response(410)),
    )
    await db_session.refresh(first)
    await db_session.refresh(sibling)
    assert first.status == "dead_letter"
    assert sibling.status == "dead_letter"
    assert sibling.error == "subscription disabled after HTTP 410"
    subscription = await db_session.get(WebhookSubscription, first.subscription_id)
    await db_session.refresh(subscription)
    assert subscription.is_active is False


async def test_inactive_webhook_rejects_test_and_replay(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    async with authed_client(env["owner"]) as owner_client:
        hook = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks",
            json={"url": PRIVATE_URL, "event_types": ["task.created"]},
        )
        webhook_id = hook.json()["id"]
        first = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}/test"
        )
        delivery_id = first.json()["id"]
        disabled = await owner_client.patch(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}",
            json={"is_active": False},
        )
        assert disabled.status_code == 200, disabled.text
        tested = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}/test"
        )
        replayed = await owner_client.post(
            f"/api/v1/projects/{env['project'].id}/webhooks/{webhook_id}"
            f"/deliveries/{delivery_id}/replay"
        )
    assert tested.status_code == 409, tested.text
    assert tested.json()["code"] == "webhook_inactive"
    assert replayed.status_code == 409, replayed.text


async def test_outbox_dedupes_the_same_activity(db_session) -> None:
    env = await _env(db_session)
    subscription = WebhookSubscription(
        project_id=env["project"].id,
        url=PRIVATE_URL,
        secret_ciphertext=encrypt_secret("dedupe-secret", SETTINGS_KEY),
        event_types=["task.created"],
        is_active=True,
        created_by_id=env["owner"].id,
    )
    db_session.add(subscription)
    await db_session.commit()
    event = ActivityEvent(
        activity_id=999_001,
        verb="task.created",
        workspace_id=env["workspace"].id,
        project_id=env["project"].id,
        task_id=None,
    )
    first = await enqueue_activity_deliveries(db_session, event)
    second = await enqueue_activity_deliveries(db_session, event)
    await db_session.commit()
    rows = (
        await db_session.scalars(
            select(WebhookDelivery).where(WebhookDelivery.activity_id == event.activity_id)
        )
    ).all()
    assert (first, second) == (1, 0)
    assert len(rows) == 1


async def test_disabled_webhooks_do_not_subscribe_the_outbox(database_url) -> None:
    enabled_app = create_app(Settings(database_url=database_url))
    disabled_app = create_app(Settings(database_url=database_url, webhooks_enabled=False))
    enabled_subscribers = enabled_app.state.event_bus._subscribers
    disabled_subscribers = disabled_app.state.event_bus._subscribers
    assert any(isinstance(sub, WebhookOutbox) for sub in enabled_subscribers)
    assert not any(isinstance(sub, WebhookOutbox) for sub in disabled_subscribers)


def test_web_event_catalogue_matches_the_backend() -> None:
    source = (
        Path(__file__).resolve().parents[1] / "web" / "src" / "features" / "webhooks.ts"
    ).read_text(encoding="utf-8")
    mirrored = re.findall(r"'([a-z_]+\.[a-z_]+)'", source)
    assert set(mirrored) == set(WEBHOOK_EVENT_TYPES)
    assert len(mirrored) == len(WEBHOOK_EVENT_TYPES)


async def test_resolver_is_bounded_to_five_seconds(monkeypatch) -> None:
    import app.webhook_delivery as delivery_module

    captured: dict[str, object] = {}

    async def fake_wait_for(awaitable, **kwargs):
        captured["timeout"] = kwargs["timeout"]
        awaitable.close()
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]

    monkeypatch.setattr(delivery_module.asyncio, "wait_for", fake_wait_for)
    await delivery_module._resolve("example.invalid", 80)
    assert RESOLVE_TIMEOUT_SECONDS == 5.0
    assert captured["timeout"] == 5.0


async def test_resolver_timeout_is_transient(monkeypatch) -> None:
    import app.webhook_delivery as delivery_module

    async def timing_out(awaitable, **kwargs):
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(delivery_module.asyncio, "wait_for", timing_out)
    with pytest.raises(WebhookUrlError) as caught:
        await validate_webhook_url(PRIVATE_URL)
    assert caught.value.transient is True


def test_webhook_tls_verification_honours_ca_env(monkeypatch) -> None:
    import certifi

    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.setenv("SSL_CERT_FILE", certifi.where())
    context = webhook_ssl_verify()
    assert isinstance(context, ssl.SSLContext)
    monkeypatch.delenv("SSL_CERT_FILE")
    assert webhook_ssl_verify() is True


def test_recurrence_and_collaboration_verbs_have_event_mappings() -> None:
    assert event_type_for_verb("task.recurrence_changed") == "task.updated"
    assert event_type_for_verb("task.unblocked") == "task.updated"
    assert event_type_for_verb("task.recurrence_removed") == "task.updated"
    assert event_type_for_verb("comment.mentioned") == "comment.mentioned"
    assert event_type_for_verb("comment.resolved") == "comment.resolved"
    assert event_type_for_verb("comment.unresolved") == "comment.unresolved"
    # Project overview and status updates (EAB-98).
    assert event_type_for_verb("project.overview_updated") == "project.updated"
    assert event_type_for_verb("project.resource_added") == "project.updated"
    assert event_type_for_verb("project.status_update_created") == "project.status_updated"
    assert event_type_for_verb("project.status_update_edited") == "project.status_updated"
    assert event_type_for_verb("project.status_update_deleted") == "project.status_updated"


def _literal_activity_verbs() -> set[str]:
    """Every literal ``verb=`` value recorded by app code (AST, no imports)."""
    verbs: set[str] = set()
    root = Path(__file__).resolve().parents[1] / "app"
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if (
                    keyword.arg == "verb"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ):
                    verbs.add(keyword.value.value)
    return verbs


def test_every_recorded_activity_verb_is_mapped_or_deliberately_unmapped() -> None:
    # Drift guard: a new activity verb must either get a webhook event mapping
    # or be listed here with a reason. setup.admin_created happens before any
    # subscription exists; project.deleted removes its subscriptions (see
    # above); template instantiation relies on its tasks' task.created rows.
    deliberately_unmapped = {
        "project.created_from_template",
        "project.deleted",
        "setup.admin_created",
    }
    verbs = _literal_activity_verbs()
    assert "task.unblocked" in verbs
    assert {verb for verb in verbs if event_type_for_verb(verb) is None} == deliberately_unmapped


def test_project_deleted_is_not_advertised_as_a_webhook_event() -> None:
    # The project's subscriptions are deleted with it, so the event could
    # never be delivered; the activity log still records the deletion.
    assert event_type_for_verb("project.deleted") is None
    assert event_type_for_verb("project.imported") == "project.imported"
    # Template instantiation has no dedicated event type; its tasks emit
    # task.created. Pinned so catalogue drift is a test failure, not a guess.
    assert event_type_for_verb("project.created_from_template") is None


async def test_deleting_a_project_removes_its_webhook_subscriptions(db_session) -> None:
    env = await _env(db_session)
    subscription = WebhookSubscription(
        project_id=env["project"].id,
        url=PRIVATE_URL,
        secret_ciphertext=encrypt_secret("delete-me", SETTINGS_KEY),
        event_types=["task.created"],
        is_active=True,
        created_by_id=env["owner"].id,
    )
    db_session.add(subscription)
    await db_session.commit()
    subscription_id = subscription.id

    await project_service.delete_project(db_session, env["owner"], env["project"].id)

    assert await db_session.get(WebhookSubscription, subscription_id) is None


async def test_deleting_a_workspace_removes_project_webhook_subscriptions(
    db_session,
) -> None:
    env = await _env(db_session)
    subscription = WebhookSubscription(
        project_id=env["project"].id,
        url=PRIVATE_URL,
        secret_ciphertext=encrypt_secret("delete-me", SETTINGS_KEY),
        event_types=["task.created"],
        is_active=True,
        created_by_id=env["owner"].id,
    )
    db_session.add(subscription)
    await db_session.commit()
    subscription_id = subscription.id

    await workspace_service.delete_workspace(db_session, env["owner"], env["workspace"].id)

    assert await db_session.get(WebhookSubscription, subscription_id) is None
