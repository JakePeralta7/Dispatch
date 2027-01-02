"""Web Push (VAPID): crypto round-trip, subscription API and delivery policy.

No external network: the push service is a fake sender and the browser side
is a locally generated P-256 key pair, so the encrypted payload is decrypted
back in the test exactly like a service worker would.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr
from sqlalchemy import select

from app.config import Settings
from app.models import (
    Notification,
    NotificationMute,
    NotificationPreference,
    PushSubscription,
    SchedulerJob,
    utcnow,
)
from app.scheduler import run_scheduler_tick
from app.services.web_push import (
    MAX_SUBSCRIPTION_FAILURES,
    PushDeliveryError,
    b64url_decode,
    b64url_encode,
    deliver_notification,
    drain_bounded,
    encrypt_web_push_payload,
    generate_vapid_keys,
    handle_push_job,
    http_push_sender,
    retryable_send_error,
    safe_url_path,
    scan_push_notifications,
    validate_subscription_keys,
    validate_vapid_keys,
    vapid_headers,
    web_push_ready,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_task,
    create_user,
    create_workspace,
)

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
ENDPOINT = "http://127.0.0.1:9/push/test-endpoint"


# --- helpers ----------------------------------------------------------------


def _ua_keys() -> tuple[ec.EllipticCurvePrivateKey, str, str]:
    """A browser-side key pair plus the p256dh/auth values it would send."""
    key = ec.generate_private_key(ec.SECP256R1())
    p256dh = b64url_encode(
        key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
    )
    return key, p256dh, b64url_encode(os.urandom(16))


def _decrypt(body: bytes, private_key: ec.EllipticCurvePrivateKey, auth: str) -> bytes:
    """Decrypt an aes128gcm push body as the subscribed browser would."""
    salt = body[:16]
    id_length = body[20]
    as_public = body[21 : 21 + id_length]
    ciphertext = body[21 + id_length :]
    ua_public = private_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    as_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public)
    shared = private_key.exchange(ec.ECDH(), as_key)
    prk = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b64url_decode(auth),
        info=b"WebPush: info\x00" + ua_public + as_public,
    ).derive(shared)
    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(prk)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(prk)
    plaintext = AESGCM(cek).decrypt(nonce, ciphertext, None)
    assert plaintext.endswith(b"\x02")
    return plaintext[:-1]


def _push_settings(**overrides: object) -> Settings:
    public_key, private_key = generate_vapid_keys()
    values: dict[str, object] = {
        "web_push_enabled": True,
        "web_push_vapid_public_key": public_key,
        "web_push_vapid_private_key": SecretStr(private_key),
        "web_push_subject": "mailto:test@example.test",
        "webhook_allow_private_targets": True,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _configure_app(app, **overrides: object) -> Settings:
    settings = _push_settings(**overrides)
    app.state.settings = app.state.settings.model_copy(
        update={
            "web_push_enabled": settings.web_push_enabled,
            "web_push_vapid_public_key": settings.web_push_vapid_public_key,
            "web_push_vapid_private_key": settings.web_push_vapid_private_key,
            "web_push_subject": settings.web_push_subject,
            "webhook_allow_private_targets": True,
            "settings_key": settings.settings_key,
        }
    )
    return settings


async def _env(db_session, *, name: str = "Push"):
    owner = await create_user(db_session, f"owner-{name.lower()}")
    other = await create_user(db_session, f"other-{name.lower()}")
    admin = await create_user(db_session, f"admin-{name.lower()}", is_instance_admin=True)
    workspace = await create_workspace(db_session, name=name)
    for user, role in ((owner, "owner"), (other, "member")):
        await add_workspace_member(db_session, workspace, user, role)
    project, _board, todo, _doing, _done = await create_seeded_project(
        db_session, workspace, name=f"{name} Project", key_prefix="PSH"
    )
    for user, role in ((owner, "owner"), (other, "member")):
        await add_project_member(db_session, project, user, role)
    task = await create_task(db_session, project, todo, owner, title="Secret task title")
    return {
        "owner": owner,
        "other": other,
        "admin": admin,
        "workspace": workspace,
        "project": project,
        "task": task,
    }


async def _subscription(db_session, user, *, endpoint: str = ENDPOINT, created_at=None):
    _key, p256dh, auth = _ua_keys()
    row = PushSubscription(
        user_id=user.id,
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        device_label="Test browser",
        created_at=created_at or utcnow() - timedelta(hours=1),
    )
    db_session.add(row)
    await db_session.commit()
    return row


async def _notification(db_session, env, *, type: str = "assignment", created_at=None):
    row = Notification(
        user_id=env["owner"].id,
        type=type,
        project_id=env["project"].id,
        task_id=env["task"].id,
        title="Secret task title",
        body="Secret comment excerpt",
        url_path=f"/projects/{env['project'].id}?task={env['task'].id}",
        payload={"task_title": "Secret task title", "actor_name": "Secret Actor"},
        created_at=created_at or utcnow() - timedelta(minutes=5),
    )
    db_session.add(row)
    await db_session.commit()
    return row


class FakeSender:
    """Records push requests and replays scripted statuses or exceptions."""

    def __init__(self, *outcomes: int | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[tuple[str, dict[str, str], bytes]] = []

    async def __call__(self, endpoint: str, headers: dict[str, str], body: bytes) -> int:
        self.calls.append((endpoint, headers, body))
        outcome = self.outcomes.pop(0) if self.outcomes else 201
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


# --- VAPID keys and headers ---------------------------------------------------


def test_vapid_key_pair_generates_validates_and_rejects_mismatch() -> None:
    public_key, private_key = generate_vapid_keys()
    validate_vapid_keys(public_key, private_key)
    other_public, _other_private = generate_vapid_keys()
    with pytest.raises(ValueError):
        validate_vapid_keys(other_public, private_key)
    with pytest.raises(ValueError):
        validate_vapid_keys("not-a-key", private_key)


def test_vapid_headers_carry_a_verifiable_es256_jwt() -> None:
    public_key, private_key = generate_vapid_keys()
    headers = vapid_headers(
        endpoint=ENDPOINT,
        public_key=public_key,
        private_key=private_key,
        subject="mailto:test@example.test",
        ttl_seconds=60,
        now=NOW,
    )
    assert headers["TTL"] == "60"
    assert headers["Content-Encoding"] == "aes128gcm"
    scheme, _, rest = headers["Authorization"].partition(" ")
    assert scheme == "vapid"
    token_part, _, key_part = rest.partition(", k=")
    assert key_part == public_key
    token = token_part.removeprefix("t=")
    header_segment, claims_segment, signature_segment = token.split(".")
    claims = json.loads(b64url_decode(claims_segment))
    assert claims["aud"] == "http://127.0.0.1:9"
    assert claims["sub"] == "mailto:test@example.test"
    assert claims["exp"] == int(NOW.timestamp()) + 12 * 3600
    signing_input = f"{header_segment}.{claims_segment}".encode("ascii")
    signature = b64url_decode(signature_segment)
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    der = encode_dss_signature(
        int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
    )
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64url_decode(public_key))
    public.verify(der, signing_input, ec.ECDSA(hashes.SHA256()))


def test_web_push_ready_requires_enabled_matching_keys() -> None:
    assert web_push_ready(_push_settings()) is True
    assert web_push_ready(_push_settings(web_push_enabled=False)) is False
    public_key, private_key = generate_vapid_keys()
    other_public, _ = generate_vapid_keys()
    assert (
        web_push_ready(
            _push_settings(
                web_push_vapid_public_key=other_public,
                web_push_vapid_private_key=SecretStr(private_key),
            )
        )
        is False
    )
    assert (
        web_push_ready(
            _push_settings(
                web_push_vapid_public_key=public_key,
                web_push_vapid_private_key=SecretStr(private_key),
            )
        )
        is True
    )


# --- payload encryption -------------------------------------------------------


def test_payload_encrypts_for_the_subscription_and_round_trips() -> None:
    ua_key, p256dh, auth = _ua_keys()
    payload = json.dumps({"title": "Dispatch", "url": "/inbox"}).encode()
    body = encrypt_web_push_payload(payload, p256dh=p256dh, auth=auth)
    assert body[20] == 65  # one uncompressed application-server key
    assert int.from_bytes(body[16:20], "big") == 4096
    assert _decrypt(body, ua_key, auth) == payload
    # Every message uses a fresh application-server key and salt.
    assert encrypt_web_push_payload(payload, p256dh=p256dh, auth=auth) != body


def test_payload_encryption_rejects_malformed_subscription_keys() -> None:
    _ua_key, p256dh, auth = _ua_keys()
    with pytest.raises(ValueError):
        encrypt_web_push_payload(b"x", p256dh="short", auth=auth)
    with pytest.raises(ValueError):
        encrypt_web_push_payload(b"x", p256dh=p256dh, auth=b64url_encode(b"short"))
    validate_subscription_keys(p256dh, auth)
    with pytest.raises(ValueError):
        validate_subscription_keys("short", auth)


# --- subscription API ---------------------------------------------------------


async def test_push_config_and_subscription_lifecycle(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    _ua_key, p256dh, auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        config = await client.get("/api/v1/push/config")
        assert config.status_code == 200, config.text
        body = config.json()
        assert body["enabled"] is True
        assert body["public_key"] == app.state.settings.web_push_vapid_public_key

        created = await client.post(
            "/api/v1/push/subscriptions",
            json={
                "endpoint": ENDPOINT,
                "keys": {"p256dh": p256dh, "auth": auth},
                "device_label": "Phone",
                "user_agent": "TestAgent/1.0",
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()
        assert item["endpoint_origin"] == "http://127.0.0.1:9"
        assert item["device_label"] == "Phone"
        assert item["user_agent"] == "TestAgent/1.0"
        assert "endpoint" not in item and "p256dh" not in created.text and "auth" not in item

        listed = await client.get("/api/v1/push/subscriptions")
        assert [row["id"] for row in listed.json()["items"]] == [item["id"]]

        # Idempotent per endpoint: the same browser updates, never duplicates.
        again = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
        )
        assert again.status_code == 201
        assert again.json()["id"] == item["id"]

        removed = await client.delete(
            "/api/v1/push/subscriptions", headers={"X-Push-Endpoint": ENDPOINT}
        )
        assert removed.status_code == 204
        assert (await client.get("/api/v1/push/subscriptions")).json()["items"] == []
        # Idempotent: an unknown endpoint is still a 204.
        assert (
            await client.delete("/api/v1/push/subscriptions", headers={"X-Push-Endpoint": ENDPOINT})
        ).status_code == 204


async def test_device_removal_by_id_is_owner_scoped(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    _ua_key, p256dh, auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
        )
        assert created.status_code == 201
        subscription_id = created.json()["id"]
    # Someone else's delete is a no-op that still answers 204.
    async with authed_client(env["other"]) as client:
        assert (
            await client.delete(f"/api/v1/push/subscriptions/{subscription_id}")
        ).status_code == 204
    remaining = (
        await db_session.scalars(select(PushSubscription).execution_options(populate_existing=True))
    ).all()
    assert [row.id for row in remaining] == [subscription_id]
    async with authed_client(env["owner"]) as client:
        assert (
            await client.delete(f"/api/v1/push/subscriptions/{subscription_id}")
        ).status_code == 204
    assert (
        await db_session.scalars(select(PushSubscription).execution_options(populate_existing=True))
    ).all() == []


async def test_push_config_is_disabled_without_keys(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    async with authed_client(env["owner"]) as client:
        config = await client.get("/api/v1/push/config")
        assert config.json() == {"enabled": False, "public_key": None}


async def test_subscription_is_per_user_and_takes_over_a_shared_browser(
    app, authed_client, db_session
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    _ua_key, p256dh, auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        first = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
        )
        assert first.status_code == 201
    async with authed_client(env["other"]) as client:
        takeover = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
        )
        assert takeover.status_code == 201
        assert takeover.json()["id"] == first.json()["id"]
        # The first user cannot delete a subscription that is no longer theirs.
        assert (
            await client.delete("/api/v1/push/subscriptions", headers={"X-Push-Endpoint": ENDPOINT})
        ).status_code == 204
    rows = (
        await db_session.scalars(select(PushSubscription).execution_options(populate_existing=True))
    ).all()
    assert rows == []


async def test_takeover_requires_the_browser_keys_and_respects_the_cap(
    app, authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    monkeypatch.setattr("app.services.web_push.MAX_SUBSCRIPTIONS_PER_USER", 1)
    _ua_key, p256dh, auth = _ua_keys()
    _other_key, other_p256dh, other_auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        assert (
            await client.post(
                "/api/v1/push/subscriptions",
                json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
            )
        ).status_code == 201
    async with authed_client(env["other"]) as client:
        # Knowing the endpoint is not enough: the browser keys must match.
        stolen = await client.post(
            "/api/v1/push/subscriptions",
            json={
                "endpoint": ENDPOINT,
                "keys": {"p256dh": other_p256dh, "auth": other_auth},
            },
        )
        assert stolen.status_code == 409, stolen.text
        assert stolen.json()["code"] == "push_subscription_conflict"
        # At the cap, even a legitimate shared-browser takeover is refused.
        assert (
            await client.post(
                "/api/v1/push/subscriptions",
                json={
                    "endpoint": "http://127.0.0.1:9/push/other",
                    "keys": {"p256dh": other_p256dh, "auth": other_auth},
                },
            )
        ).status_code == 201
        over = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
        )
        assert over.status_code == 409, over.text
        assert over.json()["code"] == "push_subscription_limit"
    row = await db_session.scalar(
        select(PushSubscription)
        .where(PushSubscription.endpoint == ENDPOINT)
        .execution_options(populate_existing=True)
    )
    assert row is not None
    assert row.user_id == env["owner"].id


async def test_repeated_registration_does_not_grow_the_device_list(
    app, authed_client, db_session
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    _ua_key, p256dh, auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        for _ in range(3):
            response = await client.post(
                "/api/v1/push/subscriptions",
                json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
            )
            assert response.status_code == 201
        listed = await client.get("/api/v1/push/subscriptions")
        assert len(listed.json()["items"]) == 1


async def test_delete_requires_the_header_not_a_query_string(
    app, authed_client, db_session
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    _ua_key, p256dh, auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        assert (
            await client.post(
                "/api/v1/push/subscriptions",
                json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
            )
        ).status_code == 201
        # The endpoint must never ride in the URL query string.
        assert (
            await client.delete("/api/v1/push/subscriptions", params={"endpoint": ENDPOINT})
        ).status_code == 422
        assert (
            await client.delete("/api/v1/push/subscriptions", headers={"X-Push-Endpoint": ENDPOINT})
        ).status_code == 204


async def test_subscription_cap_and_invalid_endpoint(
    app, authed_client, db_session, monkeypatch
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    monkeypatch.setattr("app.services.web_push.MAX_SUBSCRIPTIONS_PER_USER", 1)
    _ua_key, p256dh, auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        first = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
        )
        assert first.status_code == 201
        over = await client.post(
            "/api/v1/push/subscriptions",
            json={
                "endpoint": "http://127.0.0.1:9/push/second",
                "keys": {"p256dh": p256dh, "auth": auth},
            },
        )
        assert over.status_code == 409, over.text
        assert over.json()["code"] == "push_subscription_limit"
        invalid = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": "ftp://example.test/x", "keys": {"p256dh": p256dh, "auth": auth}},
        )
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["code"] == "push_subscription_invalid"
        bad_keys = await client.post(
            "/api/v1/push/subscriptions",
            json={
                "endpoint": "http://127.0.0.1:9/push/third",
                "keys": {"p256dh": "x", "auth": "y"},
            },
        )
        assert bad_keys.status_code == 422
        # Right length and tag, but not a point on P-256: rejected up front.
        not_a_point = b64url_encode(b"\x04" + b"\x00" * 64)
        off_curve = await client.post(
            "/api/v1/push/subscriptions",
            json={
                "endpoint": "http://127.0.0.1:9/push/fourth",
                "keys": {"p256dh": not_a_point, "auth": auth},
            },
        )
        assert off_curve.status_code == 422
        assert off_curve.json()["code"] == "push_subscription_invalid"


async def test_long_header_user_agent_is_truncated_to_the_column(
    app, authed_client, db_session
) -> None:
    env = await _env(db_session)
    _configure_app(app)
    _ua_key, p256dh, auth = _ua_keys()
    async with authed_client(env["owner"]) as client:
        created = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}},
            headers={"User-Agent": "A" * 700},
        )
        assert created.status_code == 201, created.text
        assert len(created.json()["user_agent"]) == 500
        listed = await client.get("/api/v1/push/subscriptions")
        assert len(listed.json()["items"][0]["user_agent"]) == 500


async def test_endpoint_is_bounded_by_encoded_bytes(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    _configure_app(app)
    _ua_key, p256dh, auth = _ua_keys()
    # Under 2000 characters but over 2000 UTF-8 bytes: the unique btree index
    # entry would be at risk, so registration rejects it as invalid.
    endpoint = "http://127.0.0.1:9/" + "\u00e9" * 1000
    assert len(endpoint) < 2000
    assert len(endpoint.encode("utf-8")) > 2000
    async with authed_client(env["owner"]) as client:
        response = await client.post(
            "/api/v1/push/subscriptions",
            json={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
        )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "push_subscription_invalid"


async def test_private_key_is_never_returned_by_settings_or_push_config(
    app, authed_client, db_session
) -> None:
    env = await _env(db_session)
    settings = _configure_app(app, settings_key=SecretStr("k" * 40))
    private_key = settings.web_push_vapid_private_key.get_secret_value()
    async with authed_client(env["admin"]) as client:
        settings_response = await client.get("/api/v1/settings")
        assert settings_response.status_code == 200, settings_response.text
        assert private_key not in settings_response.text
        values = settings_response.json()["values"]
        assert "web_push_vapid_private_key" not in values
        push_config = await client.get("/api/v1/push/config")
        assert private_key not in push_config.text
        assert push_config.json()["public_key"] == settings.web_push_vapid_public_key


# --- scan and delivery --------------------------------------------------------


async def test_scan_enqueues_one_job_per_fresh_unpushed_notification(
    db_session,
) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    subscription = await _subscription(db_session, env["owner"])
    notification = await _notification(db_session, env)
    moment = utcnow() + timedelta(minutes=5)

    assert await scan_push_notifications(db_session, settings, now=moment) == 1
    assert await scan_push_notifications(db_session, settings, now=moment) == 0
    job = await db_session.scalar(select(SchedulerJob).where(SchedulerJob.kind == "push.send"))
    assert job is not None
    assert job.payload == {"notification_id": notification.id}
    assert job.idempotency_key == f"notification.push:{notification.id}"
    await db_session.refresh(notification)
    assert notification.pushed_at is not None
    assert subscription.id is not None


async def test_scan_skips_without_subscription_preference_or_config(db_session) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    moment = utcnow() + timedelta(minutes=5)
    await _notification(db_session, env)
    # No subscription yet.
    assert await scan_push_notifications(db_session, settings, now=moment) == 0
    await _subscription(db_session, env["owner"])
    # Push switched off for the user.
    db_session.add(NotificationPreference(user_id=env["owner"].id, push_enabled=False))
    await db_session.commit()
    assert await scan_push_notifications(db_session, settings, now=moment) == 0
    # Disabled deployment.
    assert (
        await scan_push_notifications(
            db_session, _push_settings(web_push_enabled=False), now=moment
        )
        == 0
    )


async def test_scan_never_replays_notifications_older_than_the_subscription(
    db_session,
) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    await _subscription(db_session, env["owner"], created_at=utcnow())
    await _notification(db_session, env, created_at=utcnow() - timedelta(days=1))
    assert (
        await scan_push_notifications(db_session, settings, now=utcnow() + timedelta(minutes=5))
        == 0
    )


async def test_delivery_sends_generic_payload_with_vapid_headers(db_session) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    ua_key, p256dh, auth = _ua_keys()
    db_session.add(
        PushSubscription(user_id=env["owner"].id, endpoint=ENDPOINT, p256dh=p256dh, auth=auth)
    )
    await db_session.commit()
    notification = await _notification(db_session, env)
    sender = FakeSender(201)

    result = await deliver_notification(db_session, notification, settings, sender=sender, now=NOW)

    assert (result.sent, result.gone, result.failed, result.retryable) == (1, 0, 0, 0)
    assert len(sender.calls) == 1
    endpoint, headers, body = sender.calls[0]
    assert endpoint == ENDPOINT
    assert headers["Authorization"].startswith("vapid t=")
    assert headers["TTL"] == str(settings.web_push_ttl_seconds)
    payload = json.loads(_decrypt(body, ua_key, auth))
    assert payload["title"] == "Dispatch"
    assert payload["body"] == "You have a new task assignment."
    assert payload["url"] == f"/projects/{env['project'].id}?task={env['task'].id}"
    assert payload["data"] == {
        "notification_id": notification.id,
        "type": "assignment",
        "project_id": env["project"].id,
        "task_id": env["task"].id,
    }
    # Privacy: no title, actor, excerpt or task key leaves for the push service.
    serialized = json.dumps(payload)
    for secret in ("Secret task title", "Secret comment excerpt", "Secret Actor", "PSH-1"):
        assert secret not in serialized


async def test_delivery_deletes_gone_subscriptions_and_isolates_failures(
    db_session,
) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    _key, p256dh, auth = _ua_keys()
    gone = PushSubscription(user_id=env["owner"].id, endpoint=ENDPOINT, p256dh=p256dh, auth=auth)
    broken = PushSubscription(
        user_id=env["owner"].id, endpoint="http://127.0.0.1:9/push/broken", p256dh=p256dh, auth=auth
    )
    healthy = PushSubscription(
        user_id=env["owner"].id,
        endpoint="http://127.0.0.1:9/push/healthy",
        p256dh=p256dh,
        auth=auth,
    )
    db_session.add_all([gone, broken, healthy])
    await db_session.commit()
    notification = await _notification(db_session, env)
    sender = FakeSender(410, RuntimeError("boom"), 201)

    result = await deliver_notification(db_session, notification, settings, sender=sender, now=NOW)

    assert (result.sent, result.gone, result.failed) == (1, 1, 1)
    remaining = {
        row.endpoint
        for row in (
            await db_session.scalars(
                select(PushSubscription).execution_options(populate_existing=True)
            )
        ).all()
    }
    assert remaining == {"http://127.0.0.1:9/push/broken", "http://127.0.0.1:9/push/healthy"}


async def test_delivery_retries_5xx_and_drops_a_repeatedly_failing_device(
    db_session,
) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    _key, p256dh, auth = _ua_keys()
    row = PushSubscription(
        user_id=env["owner"].id,
        endpoint=ENDPOINT,
        p256dh=p256dh,
        auth=auth,
        failure_count=MAX_SUBSCRIPTION_FAILURES - 1,
    )
    db_session.add(row)
    await db_session.commit()
    notification = await _notification(db_session, env)

    result = await deliver_notification(
        db_session, notification, settings, sender=FakeSender(503), now=NOW
    )

    assert result.retryable == 1
    assert (
        await db_session.scalar(select(PushSubscription).execution_options(populate_existing=True))
    ) is None


async def test_delivery_respects_preference_mute_and_visibility(db_session) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    _key, p256dh, auth = _ua_keys()
    db_session.add(
        PushSubscription(user_id=env["owner"].id, endpoint=ENDPOINT, p256dh=p256dh, auth=auth)
    )
    await db_session.commit()
    notification = await _notification(db_session, env)
    sender = FakeSender(201)

    mute = NotificationMute(user_id=env["owner"].id, task_id=env["task"].id)
    db_session.add(mute)
    await db_session.commit()
    assert (
        await deliver_notification(db_session, notification, settings, sender=sender)
    ).skipped is True
    assert sender.calls == []
    await db_session.delete(mute)
    await db_session.commit()

    preference = NotificationPreference(user_id=env["owner"].id, push_enabled=False)
    db_session.add(preference)
    await db_session.commit()
    assert (
        await deliver_notification(db_session, notification, settings, sender=sender)
    ).skipped is True
    assert sender.calls == []
    preference.push_enabled = True
    await db_session.commit()

    env["owner"].is_disabled = True
    await db_session.commit()
    assert (
        await deliver_notification(db_session, notification, settings, sender=sender)
    ).skipped is True
    assert sender.calls == []
    env["owner"].is_disabled = False
    await db_session.commit()

    result = await deliver_notification(db_session, notification, settings, sender=sender, now=NOW)
    assert result.sent == 1
    assert len(sender.calls) == 1


async def test_handler_raises_only_when_a_retry_could_help(db_session) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    _key, p256dh, auth = _ua_keys()
    db_session.add(
        PushSubscription(user_id=env["owner"].id, endpoint=ENDPOINT, p256dh=p256dh, auth=auth)
    )
    await db_session.commit()
    notification = await _notification(db_session, env)
    job = SchedulerJob(
        kind="push.send",
        status="running",
        run_at=utcnow(),
        payload={"notification_id": notification.id},
        attempts=0,
        max_attempts=5,
    )
    db_session.add(job)
    await db_session.commit()

    with pytest.raises(PushDeliveryError):
        await handle_push_job(db_session, job, settings, sender=FakeSender(503), now=NOW)

    _key2, p256dh2, auth2 = _ua_keys()
    db_session.add(
        PushSubscription(
            user_id=env["owner"].id,
            endpoint="http://127.0.0.1:9/push/second",
            p256dh=p256dh2,
            auth=auth2,
        )
    )
    await db_session.commit()
    # One device succeeded: never retry (that would duplicate it).
    await handle_push_job(db_session, job, settings, sender=FakeSender(503, 201), now=NOW)


async def test_handler_keeps_cleanup_after_a_retryable_failure(db_session) -> None:
    env = await _env(db_session)
    settings = _push_settings()
    _key, p256dh, auth = _ua_keys()
    gone = PushSubscription(user_id=env["owner"].id, endpoint=ENDPOINT, p256dh=p256dh, auth=auth)
    retryable = PushSubscription(
        user_id=env["owner"].id,
        endpoint="http://127.0.0.1:9/push/retry",
        p256dh=p256dh,
        auth=auth,
    )
    db_session.add_all([gone, retryable])
    await db_session.commit()
    notification = await _notification(db_session, env)
    job = SchedulerJob(
        kind="push.send",
        status="running",
        run_at=utcnow(),
        payload={"notification_id": notification.id},
        attempts=0,
        max_attempts=5,
    )
    db_session.add(job)
    await db_session.commit()

    with pytest.raises(PushDeliveryError):
        await handle_push_job(db_session, job, settings, sender=FakeSender(410, 503), now=NOW)

    remaining = (
        await db_session.scalars(select(PushSubscription).execution_options(populate_existing=True))
    ).all()
    assert [row.endpoint for row in remaining] == ["http://127.0.0.1:9/push/retry"]


async def test_sender_exception_classification_and_pruning(db_session) -> None:
    assert retryable_send_error(httpx.ConnectError("down")) is True
    assert retryable_send_error(httpx.ReadTimeout("slow")) is False
    assert retryable_send_error(TimeoutError()) is False
    assert retryable_send_error(ValueError("bad key")) is False

    env = await _env(db_session)
    settings = _push_settings()
    _key, p256dh, auth = _ua_keys()
    row = PushSubscription(
        user_id=env["owner"].id,
        endpoint=ENDPOINT,
        p256dh=p256dh,
        auth=auth,
        failure_count=MAX_SUBSCRIPTION_FAILURES - 1,
    )
    db_session.add(row)
    await db_session.commit()
    notification = await _notification(db_session, env)

    # A deterministic crypto/key failure counts toward pruning.
    result = await deliver_notification(
        db_session, notification, settings, sender=FakeSender(ValueError("bad key")), now=NOW
    )
    assert result.failed == 1
    assert result.retryable == 0
    assert (
        await db_session.scalar(select(PushSubscription).execution_options(populate_existing=True))
    ) is None

    # A connect failure is retryable and only increments the failure count.
    second = PushSubscription(
        user_id=env["owner"].id,
        endpoint="http://127.0.0.1:9/push/second",
        p256dh=p256dh,
        auth=auth,
    )
    db_session.add(second)
    await db_session.commit()
    result = await deliver_notification(
        db_session, notification, settings, sender=FakeSender(httpx.ConnectError("down")), now=NOW
    )
    assert result.retryable == 1
    await db_session.refresh(second)
    assert second.failure_count == 1

    # An ambiguous read timeout is at-most-once: failed, never retried.
    result = await deliver_notification(
        db_session, notification, settings, sender=FakeSender(httpx.ReadTimeout("slow")), now=NOW
    )
    assert result.failed == 1
    assert result.retryable == 0


async def test_delivery_revalidates_the_target_before_sending(db_session) -> None:
    env = await _env(db_session)
    # Private targets are denied by this snapshot, unlike the registration
    # settings: the same policy must run again immediately before the send.
    settings = _push_settings(webhook_allow_private_targets=False)
    _key, p256dh, auth = _ua_keys()
    row = PushSubscription(user_id=env["owner"].id, endpoint=ENDPOINT, p256dh=p256dh, auth=auth)
    db_session.add(row)
    await db_session.commit()
    notification = await _notification(db_session, env)
    sender = FakeSender(201)

    result = await deliver_notification(db_session, notification, settings, sender=sender, now=NOW)

    assert sender.calls == []
    assert result.failed == 1
    await db_session.refresh(row)
    assert row.failure_count == 1


def test_safe_url_path_rejects_normalizing_dot_segments() -> None:
    assert safe_url_path("/projects/1?task=2") == "/projects/1?task=2"
    for unsafe in (
        "/..//evil.example",
        "/%2e%2e//evil.example",
        "/a/..//evil.example",
        "//evil.example",
        "https://evil.example/x",
        "/a\\b",
    ):
        assert safe_url_path(unsafe) == "/inbox", unsafe


async def test_disabling_push_stamps_the_backlog(app, authed_client, db_session) -> None:
    env = await _env(db_session)
    notification = await _notification(db_session, env)

    async with authed_client(env["owner"]) as client:
        response = await client.put(
            "/api/v1/notification-preferences",
            json={"expected_version": 1, "push_enabled": False},
        )
        assert response.status_code == 200, response.text

    await db_session.refresh(notification)
    # Turning the switch back on must not deliver up to seven days of events.
    assert notification.pushed_at is not None


# --- sender hardening (local throwaway HTTP endpoints, no external network) ---


async def _read_http_request(reader: asyncio.StreamReader) -> None:
    while True:
        line = await reader.readline()
        if line in {b"\r\n", b"\n", b""}:
            return


async def _serve(handler) -> tuple[str, asyncio.Server]:
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return f"http://127.0.0.1:{port}/capability/secret", server


async def _close(server: asyncio.Server) -> None:
    server.close()
    await server.wait_closed()


async def test_drain_bounded_stops_at_the_limit() -> None:
    consumed = 0

    class FakeResponse:
        async def aiter_bytes(self):
            nonlocal consumed
            for _ in range(100):
                consumed += 1000
                yield b"x" * 1000

    await drain_bounded(FakeResponse(), limit=4096)  # type: ignore[arg-type]

    assert consumed == 5000  # stopped on the first chunk past the limit
    assert consumed < 100_000


async def test_sender_redacts_the_capability_url_from_logs(caplog) -> None:
    async def ok(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await _read_http_request(reader)
            writer.write(b"HTTP/1.1 201 Created\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
        finally:
            writer.close()

    endpoint, server = await _serve(ok)
    try:
        with caplog.at_level(logging.INFO):
            status = await http_push_sender(5)(endpoint, {}, b"payload")
    finally:
        await _close(server)

    assert status == 201
    origin = endpoint.rsplit("/capability/secret", 1)[0]
    assert "/capability/secret" not in caplog.text
    assert f"{origin}/[redacted]" in caplog.text


async def test_sender_times_out_on_a_slow_endpoint() -> None:
    release = asyncio.Event()

    async def slow(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await _read_http_request(reader)
            writer.write(b"HTTP/1.1 201 Created\r\nContent-Length: 100\r\n\r\n")
            await writer.drain()
            await release.wait()  # never sends the body while the client waits
        except ConnectionError, asyncio.CancelledError:
            pass
        finally:
            writer.close()

    endpoint, server = await _serve(slow)
    started = time.monotonic()
    try:
        with pytest.raises((TimeoutError, httpx.TimeoutException)):
            await http_push_sender(1)(endpoint, {}, b"payload")
        elapsed = time.monotonic() - started
    finally:
        release.set()
        await _close(server)

    assert elapsed < 5


async def test_sender_returns_promptly_from_a_huge_response() -> None:
    async def huge(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await _read_http_request(reader)
            writer.write(b"HTTP/1.1 201 Created\r\nContent-Length: 5000000\r\n\r\n")
            await writer.drain()
            for _ in range(5000):
                writer.write(b"x" * 1000)
                await writer.drain()
        except ConnectionError, asyncio.CancelledError:
            pass
        finally:
            writer.close()

    endpoint, server = await _serve(huge)
    started = time.monotonic()
    try:
        status = await http_push_sender(5)(endpoint, {}, b"payload")
        elapsed = time.monotonic() - started
    finally:
        await _close(server)

    assert status == 201
    assert elapsed < 5


async def test_scheduler_tick_enqueues_push_jobs(db_session, session_factory) -> None:
    env = await _env(db_session)
    settings = _push_settings(scheduler_batch_size=1)
    await _subscription(db_session, env["owner"])
    await _notification(db_session, env)

    result = await run_scheduler_tick(
        session_factory, settings, now=utcnow() + timedelta(minutes=5)
    )

    assert result.pushes_enqueued == 1
