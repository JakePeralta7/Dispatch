"""OIDC pilot tests: fake-issuer end-to-end flows and validation negatives.

The fake issuer runs behind an httpx MockTransport plugged into the
production client factory seam, so discovery, token exchange, JWKS
fetch and id_token signing all exercise the real Dispatch code paths
with no network and no wall-clock sleeps. The Dispatch app itself is
driven through the same ASGITransport real-HTTP test client the rest
of the suite uses, ending in a real session cookie.
"""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from joserfc import jwt as jose_jwt
from joserfc.jwk import OctKey, RSAKey
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.oidc import _validated_next
from app.auth import oidc
from app.auth.passwords import verify_password
from app.config import Settings
from app.main import create_app
from app.models import ProjectMember, User, WorkspaceMember
from app.services.settings import load_effective_settings, update_settings
from tests.api_helpers import error_identity
from tests.auth_helpers import STRONG_PASSWORD, login_request, real_client, seed_setup_completed
from tests.conftest import _test_database_url

ISSUER = "http://issuer.test"
CLIENT_ID = "dispatch-web"
CLIENT_SECRET = "fake-client-secret-for-tests"
REDIRECT_URI = "http://testserver/api/v1/auth/oidc/callback"
CANONICAL_REDIRECT_URI = "http://testserver/api/auth/oidc/callback"
KID = "fake-issuer-key-1"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class FakeIssuer:
    """Minimal in-test OIDC provider: discovery, authorize, token, JWKS."""

    def __init__(self) -> None:
        self.key = RSAKey.generate_key(2048)
        self.wrong_key = RSAKey.generate_key(2048)
        self.reset()

    def reset(self) -> None:
        self.codes: dict[str, dict[str, str]] = {}
        self.access_tokens: dict[str, dict[str, Any]] = {}
        self.claims_overrides: dict[str, Any] = {}
        self.userinfo_overrides: dict[str, Any] = {}
        self.signing_key: Any = self.key
        self.sign_alg = "RS256"
        self.discovery_issuer = ISSUER
        self.subject = "sub-ada-0001"
        self.last_token_form: dict[str, str] = {}

    @property
    def jwks(self) -> dict[str, Any]:
        public = self.key.as_dict(private=False)
        public.update({"kid": KID, "use": "sig"})
        return {"keys": [public]}

    def authorize_url(self, authorize_url: str) -> str:
        """Browser stand-in: validate the request, issue a code, redirect."""
        params = {key: values[0] for key, values in parse_qs(urlsplit(authorize_url).query).items()}
        if params.get("response_type") != "code":
            raise ValueError("authorize must use response_type=code")
        if params.get("code_challenge_method") != "S256" or not params.get("code_challenge"):
            raise ValueError("authorize must use PKCE S256 with a challenge")
        code = "code-" + _b64url(b"code-material-for-" + params["state"].encode())[:24]
        self.codes[code] = {
            "challenge": params["code_challenge"],
            "nonce": params.get("nonce", ""),
            "redirect_uri": params.get("redirect_uri", ""),
            "client_id": params.get("client_id", ""),
        }
        return f"{params['redirect_uri']}?code={code}&state={params['state']}"

    def issue_code_for_challenge(self, *, challenge: str, state: str, nonce: str) -> str:
        code = "code-forged-" + _b64url(b"forged-" + state.encode())[:24]
        self.codes[code] = {
            "challenge": challenge,
            "nonce": nonce,
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
        }
        return f"{REDIRECT_URI}?code={code}&state={state}"

    def sign(self, claims: dict[str, Any], *, alg: str = "RS256", key: Any = None) -> str:
        return jose_jwt.encode(
            {"alg": alg, "kid": KID, "typ": "JWT"},
            claims,
            self.key if key is None else key,
            algorithms=[alg],
        )

    def default_claims(self, nonce: str) -> dict[str, Any]:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": self.subject,
            "nonce": nonce,
            "iat": now - 5,
            "exp": now + 300,
            "email": "ada@example.com",
            "name": "Ada Example",
            "preferred_username": "ada",
        }
        for key, value in self.claims_overrides.items():
            if value is None:
                claims.pop(key, None)
            else:
                claims[key] = value
        return claims

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": self.discovery_issuer,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/jwks.json",
                    "userinfo_endpoint": f"{ISSUER}/userinfo",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )
        if path == "/jwks.json":
            return httpx.Response(200, json=self.jwks)
        if path == "/token" and request.method == "POST":
            form = {
                key: values[0] for key, values in parse_qs(request.content.decode("utf-8")).items()
            }
            self.last_token_form = form
            record = self.codes.get(form.get("code", ""))
            if record is None or form.get("grant_type") != "authorization_code":
                return httpx.Response(400, json={"error": "invalid_grant"})
            if form.get("redirect_uri") != record["redirect_uri"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            if form.get("client_id") != record["client_id"]:
                return httpx.Response(400, json={"error": "unauthorized_client"})
            if form.get("client_secret") != CLIENT_SECRET:
                return httpx.Response(401, json={"error": "invalid_client"})
            verifier = form.get("code_verifier", "")
            challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
            if not verifier or challenge != record["challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            claims = self.default_claims(record["nonce"])
            access_token = "access-for-" + form["code"]
            self.access_tokens[access_token] = claims
            id_token = self.sign(claims, alg=self.sign_alg, key=self.signing_key)
            return httpx.Response(
                200,
                json={
                    "access_token": access_token,
                    "id_token": id_token,
                    "token_type": "Bearer",
                    "expires_in": 300,
                },
            )
        if path == "/userinfo":
            scheme, _, token = request.headers.get("authorization", "").partition(" ")
            base = self.access_tokens.get(token if scheme.lower() == "bearer" else "")
            if base is None:
                return httpx.Response(401, json={"error": "invalid_token"})
            userinfo = dict(base)
            for key, value in self.userinfo_overrides.items():
                if value is None:
                    userinfo.pop(key, None)
                else:
                    userinfo[key] = value
            return httpx.Response(200, json=userinfo)
        return httpx.Response(404, json={"error": "not_found"})


@pytest.fixture(scope="module")
def fake_issuer() -> FakeIssuer:
    return FakeIssuer()


@pytest.fixture(autouse=True)
def _reset_fake_issuer(fake_issuer: FakeIssuer) -> None:
    fake_issuer.reset()


SETTINGS_KEY = SecretStr("oidc-test-settings-key-" + "k" * 32)


@pytest.fixture
async def app(session_factory: async_sessionmaker[AsyncSession]) -> FastAPI:
    """App fixture shadowed for this module: OIDC stored in the settings DB."""
    base = Settings(database_url=_test_database_url(), settings_key=SETTINGS_KEY)
    application = create_app(base)
    async with session_factory() as db:
        await update_settings(
            db,
            expected_revision=0,
            raw_values={
                "oidc_enabled": True,
                "oidc_issuer_url": ISSUER,
                "oidc_client_id": CLIENT_ID,
                "oidc_client_secret": CLIENT_SECRET,
                "oidc_redirect_uri": REDIRECT_URI,
            },
            actor_user_id=None,
            settings_key=base.settings_key,
        )
        application.state.settings = await load_effective_settings(db, base)
    return application


@pytest.fixture
def wire_fake_issuer(monkeypatch: pytest.MonkeyPatch, fake_issuer: FakeIssuer) -> FakeIssuer:
    monkeypatch.setattr(
        "app.auth.oidc._make_transport",
        lambda: httpx.MockTransport(fake_issuer.handler),
    )
    return fake_issuer


def _wire(app: FastAPI, session_factory: async_sessionmaker[AsyncSession]) -> None:
    app.state.session_factory = session_factory


@asynccontextmanager
async def oidc_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def run_flow(
    client: httpx.AsyncClient,
    fake: FakeIssuer,
    *,
    next_path: str | None = None,
) -> tuple[httpx.Response, str]:
    """Drive login -> fake authorize -> callback; return (callback, authorize_url)."""
    params = {"next": next_path} if next_path is not None else None
    login = await client.get("/api/v1/auth/oidc/login", params=params)
    assert login.status_code == 302, login.text
    authorize_url = login.headers["location"]
    callback_url = fake.authorize_url(authorize_url)
    callback = await client.get(callback_url)
    return callback, authorize_url


async def _users_by_sub(db: AsyncSession, sub: str) -> list[User]:
    rows = await db.scalars(select(User).where(User.oidc_subject == sub))
    return list(rows)


# --- end-to-end happy paths ---------------------------------------------------


async def test_oidc_full_flow_provisions_member_and_session(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        callback, authorize_url = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 302, callback.text
        assert callback.headers["location"] == "/"
        query = {k: v[0] for k, v in parse_qs(urlsplit(authorize_url).query).items()}
        assert query["code_challenge_method"] == "S256"
        assert query["redirect_uri"] == REDIRECT_URI
        assert query["client_id"] == CLIENT_ID
        assert query["state"] and query["nonce"]
        assert wire_fake_issuer.last_token_form["client_secret"] == CLIENT_SECRET
        assert wire_fake_issuer.last_token_form["code_verifier"]
        assert client.cookies.get("dispatch_session")
        assert not client.cookies.get("dispatch_oidc_state")
        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200, me.text
        body = me.json()
        assert body["username"] == "ada"
        assert body["has_password"] is False
        assert body["is_instance_admin"] is False

    users = await _users_by_sub(db_session, "sub-ada-0001")
    assert len(users) == 1
    user = users[0]
    assert user.password_hash is None
    assert user.email == "ada@example.com"
    assert user.display_name == "Ada Example"
    member_rows = await db_session.scalar(select(func.count()).select_from(WorkspaceMember))
    project_rows = await db_session.scalar(select(func.count()).select_from(ProjectMember))
    assert member_rows == 0 and project_rows == 0


async def test_oidc_returning_subject_reuses_same_account(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        first, _ = await run_flow(client, wire_fake_issuer)
        assert first.status_code == 302, first.text
    async with oidc_client(app) as client:
        second, _ = await run_flow(client, wire_fake_issuer)
        assert second.status_code == 302, second.text
    users = await _users_by_sub(db_session, "sub-ada-0001")
    assert len(users) == 1


async def test_oidc_next_target_round_trips_and_evil_next_falls_back(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer, next_path="/inbox?unread=1")
        assert callback.status_code == 302
        assert callback.headers["location"] == "/inbox?unread=1"
    async with oidc_client(app) as client:
        callback, _ = await run_flow(
            client, wire_fake_issuer, next_path="https://evil.example/phish"
        )
        assert callback.status_code == 302
        assert callback.headers["location"] == "/"


async def test_oidc_different_sub_same_email_creates_distinct_account(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 302, callback.text
    wire_fake_issuer.subject = "sub-other-0002"
    wire_fake_issuer.claims_overrides = {"preferred_username": "ada-other"}
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 302, callback.text
    first = await _users_by_sub(db_session, "sub-ada-0001")
    second = await _users_by_sub(db_session, "sub-other-0002")
    assert len(first) == 1 and len(second) == 1
    assert first[0].id != second[0].id
    # Phase 1: no email auto-link; the taken email is dropped, not shared.
    assert second[0].email is None


async def test_oidc_claims_cannot_escalate_privileges(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    wire_fake_issuer.claims_overrides = {
        "groups": ["admin", "owner"],
        "roles": ["instance_admin"],
        "is_instance_admin": True,
        "role": "owner",
    }
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 302, callback.text
    users = await _users_by_sub(db_session, "sub-ada-0001")
    assert len(users) == 1
    assert users[0].is_instance_admin is False
    assert users[0].is_disabled is False


async def test_oidc_username_collision_with_password_account_suffixes(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    from tests.auth_helpers import create_real_user

    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    password_user = await create_real_user(db_session, "ada", email="ada@example.com")
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 302, callback.text
    users = await _users_by_sub(db_session, "sub-ada-0001")
    assert len(users) == 1
    assert users[0].id != password_user.id
    assert users[0].username != "ada"
    assert users[0].email is None
    refreshed = await db_session.get(User, password_user.id)
    assert refreshed is not None and refreshed.oidc_subject is None


# --- callback rejections --------------------------------------------------------


async def test_oidc_disabled_user_callback_fails_closed_without_session(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    db_session.add(
        User(
            username="ada",
            display_name="Ada Example",
            email="ada@example.com",
            password_hash=None,
            oidc_subject="sub-ada-0001",
            is_disabled=True,
        )
    )
    await db_session.commit()
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 403, callback.text
        assert callback.json()["code"] == "account_disabled"
        assert not client.cookies.get("dispatch_session")
        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 401


async def test_oidc_state_mismatch_and_missing_cookie_rejected(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        login = await client.get("/api/v1/auth/oidc/login")
        assert login.status_code == 302
        callback_url = wire_fake_issuer.authorize_url(login.headers["location"])
        tampered = callback_url.replace("state=", "state=tampered-", 1)
        rejected = await client.get(tampered)
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["code"] == "oidc_state_invalid"
        # Non-ASCII state input: coded 400, never compare_digest TypeError/500.
        non_ascii = await client.get(callback_url.replace("state=", "state=%C3%A9tat-"))
        assert non_ascii.status_code == 400, non_ascii.text
        assert non_ascii.json()["code"] == "oidc_state_invalid"
    async with oidc_client(app) as client:
        forged = await client.get(f"{REDIRECT_URI}?code=whatever&state=whatever")
        assert forged.status_code == 400
        assert forged.json()["code"] == "oidc_state_invalid"
    assert await _users_by_sub(db_session, "sub-ada-0001") == []


async def test_oidc_pkce_verifier_mismatch_rejected_at_exchange(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        login = await client.get("/api/v1/auth/oidc/login")
        assert login.status_code == 302
        query = {k: v[0] for k, v in parse_qs(urlsplit(login.headers["location"]).query).items()}
        other_challenge = _b64url(hashlib.sha256(b"attacker-verifier").digest())
        forged_url = wire_fake_issuer.issue_code_for_challenge(
            challenge=other_challenge, state=query["state"], nonce=query["nonce"]
        )
        callback = await client.get(forged_url)
        assert callback.status_code == 502, callback.text
        assert callback.json()["code"] == "oidc_exchange_failed"
        assert not client.cookies.get("dispatch_session")
    assert await _users_by_sub(db_session, "sub-ada-0001") == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "http://other-issuer.test"},
        {"aud": "some-other-client"},
        {"nonce": "not-the-sent-nonce"},
        {"sub": None},
    ],
)
async def test_oidc_bad_claims_rejected_without_session(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
    overrides: dict[str, Any],
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    wire_fake_issuer.claims_overrides = overrides
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 502, callback.text
        assert callback.json()["code"] == "oidc_token_invalid"
        assert not client.cookies.get("dispatch_session")
    assert await _users_by_sub(db_session, "sub-ada-0001") == []


async def test_oidc_expired_and_bad_signature_tokens_rejected(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    wire_fake_issuer.claims_overrides = {"exp": int(time.time()) - 3600}
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 502, callback.text
    wire_fake_issuer.reset()
    wire_fake_issuer.signing_key = wire_fake_issuer.wrong_key
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 502, callback.text
        assert callback.json()["code"] == "oidc_token_invalid"
    assert await _users_by_sub(db_session, "sub-ada-0001") == []


async def test_oidc_provider_error_param_rejected(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        login = await client.get("/api/v1/auth/oidc/login")
        assert login.status_code == 302
        callback = await client.get(f"{REDIRECT_URI}?error=access_denied&state=x")
        assert callback.status_code == 400
        assert callback.json()["code"] == "oidc_error"


# --- coexistence with password auth --------------------------------------------


async def test_oidc_password_login_coexists_and_oidc_only_user_gets_generic_401(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    from tests.auth_helpers import create_real_user

    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    await create_real_user(db_session, "alice")
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 302, callback.text
    async with real_client(app) as client:
        ok = await login_request(client, "alice", STRONG_PASSWORD)
        assert ok.status_code == 200, ok.text
    async with real_client(app) as client:
        oidc_only = await login_request(client, "ada", STRONG_PASSWORD)
        unknown = await login_request(client, "nosuchuser", STRONG_PASSWORD)
        assert oidc_only.status_code == 401
        assert error_identity(oidc_only.json()) == error_identity(unknown.json())
        assert oidc_only.json()["code"] == "invalid_credentials"


async def test_oidc_only_user_change_password_fails_closed(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        callback, _ = await run_flow(client, wire_fake_issuer)
        assert callback.status_code == 302, callback.text
        csrf = client.cookies.get("dispatch_csrf")
        response = await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "x" * 16, "new_password": STRONG_PASSWORD},
            headers={"X-CSRF-Token": csrf or ""},
        )
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "no_password_set"
    assert verify_password(None, STRONG_PASSWORD) is False


# --- disabled posture, probe, setup gate ---------------------------------------


async def test_oidc_config_probe_reports_enabled(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    _wire(app, session_factory)
    async with oidc_client(app) as client:
        probe = await client.get("/api/v1/auth/oidc/config")
        assert probe.status_code == 200
        assert probe.json() == {"enabled": True}


async def test_oidc_disabled_endpoints_404_and_discovery_never_fetched(
    database_url: str,
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disabled_app = create_app(Settings(database_url=database_url))
    _wire(disabled_app, session_factory)
    await seed_setup_completed(db_session)
    calls: list[str] = []

    async def counting_discovery(issuer_url: str) -> None:
        calls.append(issuer_url)
        raise AssertionError("discovery must not be fetched while disabled")

    monkeypatch.setattr(oidc, "fetch_discovery", counting_discovery)
    async with oidc_client(disabled_app) as client:
        probe = await client.get("/api/v1/auth/oidc/config")
        assert probe.status_code == 200
        assert probe.json() == {"enabled": False}
        login = await client.get("/api/v1/auth/oidc/login")
        assert login.status_code == 404, login.text
        callback = await client.get("/api/v1/auth/oidc/callback?code=x&state=y")
        assert callback.status_code == 404, callback.text
    assert calls == []


async def test_oidc_login_blocked_until_setup_completed(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    async with oidc_client(app) as client:
        login = await client.get("/api/v1/auth/oidc/login")
        assert login.status_code == 403, login.text
        assert login.json()["code"] == "setup_incomplete"


async def test_oidc_canonical_aliases_match_v1_protection(
    database_url: str,
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Canonical config probe is public even before setup (same allowlist).
    _wire(app, session_factory)
    async with oidc_client(app) as client:
        probe = await client.get("/api/auth/oidc/config")
        assert probe.status_code == 200
        assert probe.json() == {"enabled": True}
        login = await client.get("/api/auth/oidc/login")
        assert login.status_code == 403, login.text
        assert login.json()["code"] == "setup_incomplete"

    # Disabled OIDC rejects canonical aliases the same as v1.
    disabled_app = create_app(Settings(database_url=database_url))
    _wire(disabled_app, session_factory)
    await seed_setup_completed(db_session)
    calls: list[str] = []

    async def counting_discovery(issuer_url: str) -> None:
        calls.append(issuer_url)
        raise AssertionError("discovery must not be fetched while disabled")

    monkeypatch.setattr(oidc, "fetch_discovery", counting_discovery)
    async with oidc_client(disabled_app) as client:
        probe = await client.get("/api/auth/oidc/config")
        assert probe.status_code == 200
        assert probe.json() == {"enabled": False}
        login = await client.get("/api/auth/oidc/login")
        assert login.status_code == 404, login.text
        callback = await client.get("/api/auth/oidc/callback?code=x&state=y")
        assert callback.status_code == 404, callback.text
    assert calls == []


async def test_oidc_canonical_alias_full_flow(
    app: FastAPI,
    session_factory: async_sessionmaker[AsyncSession],
    override_get_session: None,
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        login = await client.get("/api/auth/oidc/login")
        assert login.status_code == 302, login.text
        callback_url = wire_fake_issuer.authorize_url(login.headers["location"])
        # The provider redirects to the configured redirect_uri; the
        # canonical callback alias must accept the same state-bound flow.
        canonical_callback = callback_url.replace(
            "/api/v1/auth/oidc/callback", "/api/auth/oidc/callback", 1
        )
        callback = await client.get(canonical_callback)
        assert callback.status_code == 302, callback.text
        assert callback.headers["location"] == "/"
        assert client.cookies.get("dispatch_session")
        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == "ada"


async def test_oidc_canonical_redirect_uri_end_to_end(
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
    wire_fake_issuer: FakeIssuer,
) -> None:
    base = Settings(database_url=_test_database_url(), settings_key=SETTINGS_KEY)
    app = create_app(base)
    async with session_factory() as db:
        await update_settings(
            db,
            expected_revision=0,
            raw_values={
                "oidc_enabled": True,
                "oidc_issuer_url": ISSUER,
                "oidc_client_id": CLIENT_ID,
                "oidc_client_secret": CLIENT_SECRET,
                "oidc_redirect_uri": CANONICAL_REDIRECT_URI,
            },
            actor_user_id=None,
            settings_key=base.settings_key,
        )
        app.state.settings = await load_effective_settings(db, base)
    _wire(app, session_factory)
    await seed_setup_completed(db_session)
    async with oidc_client(app) as client:
        login = await client.get("/api/auth/oidc/login")
        assert login.status_code == 302, login.text
        query = {
            key: value[0]
            for key, value in parse_qs(urlsplit(login.headers["location"]).query).items()
        }
        assert query["redirect_uri"] == CANONICAL_REDIRECT_URI
        callback_url = wire_fake_issuer.authorize_url(login.headers["location"])
        assert callback_url.startswith(CANONICAL_REDIRECT_URI + "?")
        callback = await client.get(callback_url)
        assert callback.status_code == 302, callback.text
        assert callback.headers["location"] == "/"
        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200


# --- schema pins -----------------------------------------------------------------


async def test_oidc_schema_partial_unique_subject_and_nullable_password(
    db_session: AsyncSession,
) -> None:
    db_session.add_all(
        [
            User(username="pw1", display_name="Pw One", password_hash=None, oidc_subject=None),
            User(username="pw2", display_name="Pw Two", password_hash=None, oidc_subject=None),
            User(
                username="sso1",
                display_name="Sso One",
                password_hash=None,
                oidc_subject="sub-dup",
            ),
        ]
    )
    await db_session.commit()
    db_session.add(
        User(
            username="sso2",
            display_name="Sso Two",
            password_hash=None,
            oidc_subject="sub-dup",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


# --- unit pins: token validation, state cookie, discovery ------------------------


def _unit_claims(fake: FakeIssuer, **overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "sub-unit",
        "nonce": "nonce-unit",
        "iat": now,
        "exp": now + 300,
    }
    claims.update(overrides)
    return claims


def _doc() -> oidc.OidcDiscoveryDoc:
    return oidc.OidcDiscoveryDoc(
        issuer=ISSUER,
        authorization_endpoint=f"{ISSUER}/authorize",
        token_endpoint=f"{ISSUER}/token",
        jwks_uri=f"{ISSUER}/jwks.json",
        userinfo_endpoint=f"{ISSUER}/userinfo",
        metadata={},
    )


async def _validate_unit(
    monkeypatch: pytest.MonkeyPatch,
    fake: FakeIssuer,
    token: str,
    *,
    nonce: str = "nonce-unit",
) -> dict[str, Any]:
    """Validate through real Authlib, fetching JWKS from the fake issuer."""
    monkeypatch.setattr(
        "app.auth.oidc._make_transport",
        lambda: httpx.MockTransport(fake.handler),
    )
    return await oidc.validate_id_token(
        token,
        _doc(),
        nonce=nonce,
        client_id=CLIENT_ID,
        now=float(time.time()),
    )


async def test_validate_id_token_accepts_rs384_and_aud_list(
    fake_issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Multi-audience tokens need a matching azp (OIDC Core 3.1.3.7).
    token = fake_issuer.sign(
        _unit_claims(fake_issuer, aud=["other", CLIENT_ID], azp=CLIENT_ID), alg="RS384"
    )
    claims = await _validate_unit(monkeypatch, fake_issuer, token)
    assert claims["sub"] == "sub-unit"


async def test_validate_id_token_rejects_hs256_and_unknown_kid(
    fake_issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    oct_key = OctKey.import_key(b"0123456789abcdef0123456789abcdef")
    hs_token = fake_issuer.sign(_unit_claims(fake_issuer), alg="HS256", key=oct_key)
    with pytest.raises(oidc.InvalidIdTokenError):
        await _validate_unit(monkeypatch, fake_issuer, hs_token)
    unknown_kid = jose_jwt.encode(
        {"alg": "RS256", "kid": "no-such-key", "typ": "JWT"},
        _unit_claims(fake_issuer),
        fake_issuer.key,
        algorithms=["RS256"],
    )
    with pytest.raises(oidc.InvalidIdTokenError):
        await _validate_unit(monkeypatch, fake_issuer, unknown_kid)


async def test_validate_id_token_azp_rules(
    fake_issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def validate(claims: dict[str, Any]) -> dict[str, Any]:
        return await _validate_unit(monkeypatch, fake_issuer, fake_issuer.sign(claims))

    # Multiple audiences without azp: rejected (OIDC Core 3.1.3.7).
    with pytest.raises(oidc.InvalidIdTokenError, match="azp"):
        await validate(_unit_claims(fake_issuer, aud=[CLIENT_ID, "other"]))
    # Multiple audiences, wrong azp: rejected.
    with pytest.raises(oidc.InvalidIdTokenError, match="azp"):
        await validate(_unit_claims(fake_issuer, aud=[CLIENT_ID, "other"], azp="other"))
    # Multiple audiences, correct azp: passes.
    passed = await validate(_unit_claims(fake_issuer, aud=[CLIENT_ID, "other"], azp=CLIENT_ID))
    assert passed["sub"] == "sub-unit"
    # Single audience with mismatched azp: rejected whenever azp is present.
    with pytest.raises(oidc.InvalidIdTokenError, match="azp"):
        await validate(_unit_claims(fake_issuer, azp="other"))
    # An empty azp is present-but-wrong: Dispatch's stricter local rule is
    # preserved (Authlib's default would accept a falsy azp).
    with pytest.raises(oidc.InvalidIdTokenError, match="azp"):
        await validate(_unit_claims(fake_issuer, azp=""))
    # Single audience without azp: passes (unchanged pin).
    assert (await validate(_unit_claims(fake_issuer)))["sub"] == "sub-unit"


async def test_validate_id_token_rejects_non_ascii_nonce(
    fake_issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A non-ASCII nonce claim must fail closed as InvalidIdTokenError
    # (the caller's 502 path), never compare_digest's TypeError.
    token = fake_issuer.sign(_unit_claims(fake_issuer, nonce="nonce-\u00e9"))
    with pytest.raises(oidc.InvalidIdTokenError):
        await _validate_unit(monkeypatch, fake_issuer, token)


def test_validated_next_rejects_control_chars() -> None:
    assert _validated_next("/foo\x00bar") == "/"
    assert _validated_next("/foo\x7fbar") == "/"
    assert _validated_next("/foo\x01bar") == "/"
    assert _validated_next("/foo\x1fbar") == "/"
    assert _validated_next("/inbox?x=\x02") == "/"
    # Existing urlsplit behavior retained: tab/CR/LF are stripped.
    assert _validated_next("/inbox\r\n") == "/inbox"
    assert _validated_next("/inbox") == "/inbox"


def test_validated_next_rejects_oidc_auth_paths() -> None:
    assert _validated_next("/api/v1/auth/oidc/login") == "/"
    assert _validated_next("/api/v1/auth/oidc/callback?code=x") == "/"
    assert _validated_next("/api/auth/oidc/login") == "/"
    assert _validated_next("/api/auth/oidc/callback?code=x") == "/"
    assert _validated_next("/api/auth/oidc/config") == "/"


def test_state_cookie_roundtrip_tamper_and_expiry() -> None:
    secret = b"s" * 32
    value = oidc.encode_state_cookie(
        {"state": "st", "verifier": "v", "nonce": "n", "next": "/inbox"},
        secret,
        now=1_000.0,
    )
    decoded = oidc.decode_state_cookie(value, secret, now=1_100.0)
    assert decoded is not None and decoded["state"] == "st"
    assert oidc.decode_state_cookie(value[:-2] + "xx", secret, now=1_100.0) is None
    # Non-ASCII signature: coded rejection (None), not TypeError.
    assert oidc.decode_state_cookie(value[:-2] + "\u00e9\u00e9", secret, now=1_100.0) is None
    assert oidc.decode_state_cookie(value, secret, now=1_000.0 + 301) is None
    assert oidc.decode_state_cookie("garbage", secret, now=1_100.0) is None


async def test_discovery_transport_failure_is_coded_not_unhandled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Authlib imports httpx eagerly (httpx is a declared runtime dependency),
    # so the former lazy-import defense is gone by design; a provider
    # transport failure must still surface as the coded discovery error (the
    # route maps it to 502), never a raw exception.
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("provider unreachable", request=request)

    monkeypatch.setattr("app.auth.oidc._make_transport", lambda: httpx.MockTransport(handler))
    with pytest.raises(oidc.OidcDiscoveryError):
        await oidc.fetch_discovery(ISSUER)


async def test_discovery_issuer_mismatch_rejected(
    fake_issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_issuer.discovery_issuer = "http://evil-issuer.test"
    monkeypatch.setattr(
        "app.auth.oidc._make_transport",
        lambda: httpx.MockTransport(fake_issuer.handler),
    )
    with pytest.raises(oidc.OidcDiscoveryError):
        await oidc.fetch_discovery(ISSUER)
