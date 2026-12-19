"""DB-free Authlib flow conformance for ``app.auth.oidc``.

Drives the real Authlib client through an ``httpx.MockTransport`` fake
issuer (no database, no network, no wall-clock sleeps beyond a single
``time.time()`` for token freshness) and pins the host-visible protocol
behavior: discovery, PKCE, authorize-URL encoding, token exchange, JWKS,
id_token validation and userinfo.
"""

from __future__ import annotations

import base64
import hashlib
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from joserfc import jwt as jose_jwt
from joserfc.jwk import RSAKey

from app.auth import oidc

ISSUER = "http://issuer.test"
CLIENT_ID = "dispatch-web"
CLIENT_SECRET = "fake-client-secret-for-tests"
REDIRECT_URI = "http://testserver/api/v1/auth/oidc/callback"
NONCE = "nonce-flow-conformance"
KID = "flow-key-1"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class FakeProvider:
    """Minimal OIDC issuer served through httpx.MockTransport."""

    def __init__(self) -> None:
        self.key = RSAKey.generate_key(2048)
        self.discovery_issuer = ISSUER
        self.discovery_overrides: dict[str, Any] = {}
        self.token_response: dict[str, Any] | None = None
        self.token_status = 200
        self.userinfo_response: dict[str, Any] | None = None
        self.userinfo_status = 200
        self.jwks_override: dict[str, Any] | None = None
        self.last_token_form: dict[str, str] = {}
        self.last_userinfo_auth = ""

    @property
    def jwks(self) -> dict[str, Any]:
        public = self.key.as_dict(private=False)
        public.update({"kid": KID, "use": "sig"})
        return {"keys": [public]}

    def discovery(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "issuer": self.discovery_issuer,
            "authorization_endpoint": f"{ISSUER}/authorize",
            "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks.json",
            "userinfo_endpoint": f"{ISSUER}/userinfo",
            "id_token_signing_alg_values_supported": ["RS256"],
        }
        metadata.update(self.discovery_overrides)
        return metadata

    def id_token(self) -> str:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "sub-flow-0001",
            "nonce": NONCE,
            "iat": now - 5,
            "exp": now + 300,
            "preferred_username": "ada",
            "email": "ada@example.com",
        }
        return jose_jwt.encode(
            {"alg": "RS256", "kid": KID, "typ": "JWT"},
            claims,
            self.key,
            algorithms=["RS256"],
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(200, json=self.discovery())
        if path == "/jwks.json":
            return httpx.Response(
                200, json=self.jwks if self.jwks_override is None else self.jwks_override
            )
        if path == "/token" and request.method == "POST":
            self.last_token_form = {
                key: values[0] for key, values in parse_qs(request.content.decode("utf-8")).items()
            }
            if self.token_response is not None:
                return httpx.Response(self.token_status, json=self.token_response)
            return httpx.Response(
                200,
                json={
                    "access_token": "access-flow",
                    "id_token": self.id_token(),
                    "token_type": "Bearer",
                    "expires_in": 300,
                },
            )
        if path == "/userinfo":
            self.last_userinfo_auth = request.headers.get("authorization", "")
            if self.userinfo_response is not None:
                return httpx.Response(self.userinfo_status, json=self.userinfo_response)
            return httpx.Response(200, json={"sub": "sub-flow-0001", "name": "Ada"})
        return httpx.Response(404, json={"error": "not_found"})


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr(oidc, "_make_transport", lambda: httpx.MockTransport(fake.handler))
    return fake


async def test_discovery_token_jwks_id_token_and_userinfo_flow(
    provider: FakeProvider,
) -> None:
    doc = await oidc.fetch_discovery(ISSUER)
    assert doc.issuer == ISSUER
    assert doc.token_endpoint == f"{ISSUER}/token"

    verifier, challenge = oidc.new_pkce_pair()
    authorize_url = oidc.build_authorize_url(
        doc,
        client_id=CLIENT_ID,
        redirect_uri=REDIRECT_URI,
        state="state-flow",
        nonce=NONCE,
        challenge=challenge,
    )
    params = {k: v[0] for k, v in parse_qs(urlsplit(authorize_url).query).items()}
    assert params["response_type"] == "code"
    assert params["client_id"] == CLIENT_ID
    assert params["code_challenge"] == challenge
    assert params["code_challenge_method"] == "S256"
    assert params["nonce"] == NONCE
    expected_challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    assert expected_challenge == challenge

    token = await oidc.exchange_code(
        doc,
        code="good-code",
        code_verifier=verifier,
        redirect_uri=REDIRECT_URI,
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
    )
    assert provider.last_token_form["grant_type"] == "authorization_code"
    assert provider.last_token_form["code"] == "good-code"
    assert provider.last_token_form["code_verifier"] == verifier
    assert provider.last_token_form["redirect_uri"] == REDIRECT_URI
    assert provider.last_token_form["client_id"] == CLIENT_ID
    assert provider.last_token_form["client_secret"] == CLIENT_SECRET

    claims = await oidc.validate_id_token(
        token["id_token"], doc, nonce=NONCE, client_id=CLIENT_ID, now=time.time()
    )
    assert claims["sub"] == "sub-flow-0001"

    userinfo = await oidc.fetch_userinfo(doc, token["access_token"])
    assert userinfo == {"sub": "sub-flow-0001", "name": "Ada"}
    assert provider.last_userinfo_auth == "Bearer access-flow"


async def test_discovery_rejects_issuer_mismatch_and_bad_documents(
    provider: FakeProvider,
) -> None:
    provider.discovery_issuer = "http://evil-issuer.test"
    with pytest.raises(oidc.OidcDiscoveryError, match="issuer does not match"):
        await oidc.fetch_discovery(ISSUER)
    provider.discovery_issuer = ISSUER
    provider.discovery_overrides = {"token_endpoint": ""}
    with pytest.raises(oidc.OidcDiscoveryError, match="missing token_endpoint"):
        await oidc.fetch_discovery(ISSUER)
    provider.discovery_overrides = {"id_token_signing_alg_values_supported": ["HS256"]}
    with pytest.raises(oidc.OidcDiscoveryError, match="no allowed id_token signing"):
        await oidc.fetch_discovery(ISSUER)


async def test_exchange_code_maps_provider_errors(provider: FakeProvider) -> None:
    doc = await oidc.fetch_discovery(ISSUER)
    provider.token_status = 400
    provider.token_response = {"error": "invalid_grant"}
    with pytest.raises(oidc.OidcTokenError, match="token exchange failed"):
        await oidc.exchange_code(
            doc,
            code="bad",
            code_verifier="v" * 43,
            redirect_uri=REDIRECT_URI,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
        )
    # Parity change pinned: Authlib rejects any "error" key, including falsy
    # values; the retired local client returned {"error": ""} as a token.
    provider.token_status = 200
    provider.token_response = {"error": ""}
    with pytest.raises(oidc.OidcTokenError, match="token endpoint returned an error response"):
        await oidc.exchange_code(
            doc,
            code="bad",
            code_verifier="v" * 43,
            redirect_uri=REDIRECT_URI,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
        )


async def test_jwks_and_userinfo_fail_closed(provider: FakeProvider) -> None:
    doc = await oidc.fetch_discovery(ISSUER)
    provider.jwks_override = {"keys": []}
    with pytest.raises(oidc.OidcTokenError, match="JWKS document has no keys"):
        await oidc.fetch_jwks(doc)
    provider.jwks_override = None
    provider.userinfo_status = 401
    provider.userinfo_response = {"error": "invalid_token"}
    with pytest.raises(oidc.OidcTokenError, match="userinfo request failed"):
        await oidc.fetch_userinfo(doc, "bad-token")
    no_userinfo = oidc.OidcDiscoveryDoc(
        issuer=doc.issuer,
        authorization_endpoint=doc.authorization_endpoint,
        token_endpoint=doc.token_endpoint,
        jwks_uri=doc.jwks_uri,
        userinfo_endpoint=None,
        metadata=doc.metadata,
    )
    with pytest.raises(oidc.OidcTokenError, match="no userinfo endpoint"):
        await oidc.fetch_userinfo(no_userinfo, "token")
