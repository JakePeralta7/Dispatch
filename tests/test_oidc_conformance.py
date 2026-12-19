"""Dispatch OIDC conformance gate for the Authlib-backed mechanics.

This module pins the id_token, azp, state-cookie and PKCE security cases of
``app.auth.oidc`` that are not already covered by ``tests/test_oidc.py``.
EAB-4 moved the protocol mechanics to Authlib 1.9.12; the case table stays
the behavioral contract and must never be weakened to accommodate a library
change (deliberate parity changes are pinned and commented).

No database, no network and no wall clock are needed: every ``now`` is
injected, the RSA key is local, and JWKS is served by a monkeypatched
``fetch_jwks`` (the transport path is covered by
``tests/test_oidc_flow_conformance.py``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import pytest
from joserfc import jwt as jose_jwt
from joserfc.jwk import RSAKey

from app.auth import oidc

ISSUER = "http://issuer.test"
CLIENT_ID = "dispatch-web"
KID = "conformance-key-1"

_RSA_KEY = RSAKey.generate_key(2048)
_JWKS: dict[str, Any] = {"keys": [dict(_RSA_KEY.as_dict(private=False), kid=KID, use="sig")]}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign(
    claims: dict[str, Any],
    *,
    alg: str = "RS256",
    key: Any = None,
    kid: str = KID,
) -> str:
    return jose_jwt.encode(
        {"alg": alg, "kid": kid, "typ": "JWT"},
        claims,
        _RSA_KEY if key is None else key,
        algorithms=[alg],
    )


def _header_token(header: dict[str, Any]) -> str:
    """A token whose header is given verbatim and whose body is empty JSON."""
    return _b64url(json.dumps(header).encode("utf-8")) + ".e30."


def _claims(**overrides: Any) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "sub-conformance",
        "nonce": "nonce-unit",
        "iat": 995,
        "exp": 1300,
    }
    claims.update(overrides)
    return claims


def _without(*names: str) -> dict[str, Any]:
    claims = _claims()
    for name in names:
        claims.pop(name)
    return claims


def _doc(issuer: str = ISSUER) -> oidc.OidcDiscoveryDoc:
    return oidc.OidcDiscoveryDoc(
        issuer=issuer,
        authorization_endpoint=f"{issuer}/authorize",
        token_endpoint=f"{issuer}/token",
        jwks_uri=f"{issuer}/jwks.json",
        userinfo_endpoint=f"{issuer}/userinfo",
        metadata={},
    )


async def _validate(
    monkeypatch: pytest.MonkeyPatch,
    token: str,
    *,
    now: float,
    expected_nonce: str = "nonce-unit",
    jwks: dict[str, Any] | None = None,
    issuer: str = ISSUER,
    audience: str = CLIENT_ID,
) -> dict[str, Any]:
    async def fake_fetch_jwks(doc: oidc.OidcDiscoveryDoc) -> dict[str, Any]:
        assert doc.jwks_uri == f"{issuer}/jwks.json"
        return _JWKS if jwks is None else jwks

    monkeypatch.setattr(oidc, "fetch_jwks", fake_fetch_jwks)
    return await oidc.validate_id_token(
        token,
        _doc(issuer),
        nonce=expected_nonce,
        client_id=audience,
        now=now,
    )


def _signed_cookie(body: object, secret: bytes) -> str:
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return f"{_b64url(raw)}.{hmac.new(secret, raw, hashlib.sha256).hexdigest()}"


# --- id_token matrix ---------------------------------------------------------


async def test_valid_token_returns_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    claims = await _validate(monkeypatch, _sign(_claims(iat=995, exp=1300)), now=1000.0)
    assert isinstance(claims, dict)
    assert claims["sub"] == "sub-conformance"
    assert claims["iss"] == ISSUER
    assert claims["aud"] == CLIENT_ID


async def test_algorithm_allowlist_rejects_none_lowercase_and_missing_alg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for header in ({"alg": "none"}, {"alg": "rs256", "kid": KID}, {"kid": KID}):
        with pytest.raises(oidc.InvalidIdTokenError, match="algorithm is not allowed"):
            await _validate(monkeypatch, _header_token(header), now=1000.0)


async def test_issuer_must_match_modulo_one_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claims = await _validate(monkeypatch, _sign(_claims(iss=ISSUER + "/")), now=1000.0)
    assert claims["sub"] == "sub-conformance"
    for bad_issuer in ("http://other-issuer.test", 123, None):
        with pytest.raises(oidc.InvalidIdTokenError, match="issuer mismatch"):
            await _validate(monkeypatch, _sign(_claims(iss=bad_issuer)), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="issuer mismatch"):
        await _validate(monkeypatch, _sign(_without("iss")), now=1000.0)


async def test_audience_must_contain_the_client_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for aud in ("other", ["other", "second"], 123):
        with pytest.raises(oidc.InvalidIdTokenError, match="aud"):
            await _validate(monkeypatch, _sign(_claims(aud=aud)), now=1000.0)
    # Multiple audiences without azp: rejected (OIDC Core 3.1.3.7).
    with pytest.raises(oidc.InvalidIdTokenError, match="azp mismatch"):
        await _validate(monkeypatch, _sign(_claims(aud=[CLIENT_ID, "other"])), now=1000.0)


async def test_expiry_leeway_boundary_and_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Authlib/joserfc rejects exp exactly at now - leeway (<=), while the
    # former local validator accepted it (now > exp + leeway): expiry is
    # deliberately stricter after the Authlib migration.
    with pytest.raises(oidc.InvalidIdTokenError, match="expired"):
        await _validate(monkeypatch, _sign(_claims(exp=940)), now=1000.0)
    assert (await _validate(monkeypatch, _sign(_claims(exp=941)), now=1000.0))[
        "sub"
    ] == "sub-conformance"
    with pytest.raises(oidc.InvalidIdTokenError, match="expired"):
        await _validate(monkeypatch, _sign(_claims(exp=939)), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="expired or has no exp"):
        await _validate(monkeypatch, _sign(_without("exp")), now=1000.0)
    for bad_exp in (True, "1000"):
        with pytest.raises(oidc.InvalidIdTokenError, match="expired or has no exp"):
            await _validate(monkeypatch, _sign(_claims(exp=bad_exp)), now=1000.0)


async def test_nbf_and_iat_future_leeway_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await _validate(monkeypatch, _sign(_claims(nbf=1060)), now=1000.0))[
        "sub"
    ] == "sub-conformance"
    with pytest.raises(oidc.InvalidIdTokenError, match="not yet valid"):
        await _validate(monkeypatch, _sign(_claims(nbf=1061)), now=1000.0)
    assert (await _validate(monkeypatch, _sign(_claims(iat=1060)), now=1000.0))[
        "sub"
    ] == "sub-conformance"
    with pytest.raises(oidc.InvalidIdTokenError, match="issued in the future"):
        await _validate(monkeypatch, _sign(_claims(iat=1061)), now=1000.0)
    # Non-numeric nbf/iat are ignored; a missing iat is accepted.
    assert await _validate(monkeypatch, _sign(_claims(nbf="soon", iat="then")), now=1000.0)
    assert await _validate(monkeypatch, _sign(_without("iat")), now=1000.0)


async def test_subject_and_nonce_are_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for sub in (None, "", 123):
        with pytest.raises(oidc.InvalidIdTokenError, match="no subject"):
            await _validate(monkeypatch, _sign(_claims(sub=sub)), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="no subject"):
        await _validate(monkeypatch, _sign(_without("sub")), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="nonce mismatch"):
        await _validate(monkeypatch, _sign(_without("nonce")), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="nonce mismatch"):
        await _validate(monkeypatch, _sign(_claims(nonce="wrong-nonce")), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="nonce mismatch"):
        await _validate(monkeypatch, _sign(_claims()), now=1000.0, expected_nonce="")


async def test_azp_rules_are_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    # A present azp must equal the client id even for a single audience; an
    # empty azp is present-but-wrong (stricter than Authlib's default, which
    # skips falsy azp values) and duplicate audiences still need azp.
    with pytest.raises(oidc.InvalidIdTokenError, match="azp mismatch"):
        await _validate(monkeypatch, _sign(_claims(azp="")), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="azp mismatch"):
        await _validate(monkeypatch, _sign(_claims(azp=123)), now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="azp mismatch"):
        await _validate(monkeypatch, _sign(_claims(aud=[CLIENT_ID, CLIENT_ID])), now=1000.0)
    claims = await _validate(
        monkeypatch,
        _sign(_claims(aud=[CLIENT_ID, CLIENT_ID], azp=CLIENT_ID)),
        now=1000.0,
    )
    assert claims["sub"] == "sub-conformance"


async def test_alg_confusion_and_wrong_key_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A correctly-shaped RS256 header signed by a different RSA key must fail
    # signature verification, and an unsigned alg=none token never reaches
    # verification (header allowlist first).
    other = RSAKey.generate_key(2048)
    confused = jose_jwt.encode(
        {"alg": "RS256", "kid": KID, "typ": "JWT"},
        _claims(),
        other,
        algorithms=["RS256"],
    )
    with pytest.raises(oidc.InvalidIdTokenError):
        await _validate(monkeypatch, confused, now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError, match="algorithm is not allowed"):
        await _validate(monkeypatch, _header_token({"alg": "none"}), now=1000.0)


async def test_malformed_tokens_fail_as_invalid_id_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    non_json_header = _b64url(b"not-json") + ".e30.sig"
    list_header = _b64url(b"[1,2]") + ".e30.sig"
    for token in ("", "garbage", "a.b", non_json_header, list_header):
        with pytest.raises(oidc.InvalidIdTokenError):
            await _validate(monkeypatch, token, now=1000.0)
    with pytest.raises(oidc.InvalidIdTokenError):
        await _validate(monkeypatch, _sign(_claims()), now=1000.0, jwks={"keys": []})


# --- state cookie matrix -----------------------------------------------------


def test_state_cookie_expiry_boundary_and_body_validation() -> None:
    secret = b"conformance-secret-" + b"s" * 17
    payload = {"state": "st", "verifier": "v", "nonce": "n", "next": "/inbox"}
    value = oidc.encode_state_cookie(payload, secret, now=1000.0)
    decoded = oidc.decode_state_cookie(value, secret, now=1299.0)
    assert decoded == {**payload, "exp": 1300}
    assert oidc.decode_state_cookie(value, secret, now=1300.0) is None
    # Correctly signed but non-dict JSON body, bool exp and bad base64 payload.
    non_dict = _signed_cookie(["not-a-dict"], secret)
    bool_exp = _signed_cookie({"exp": True}, secret)
    assert oidc.decode_state_cookie(non_dict, secret, now=1000.0) is None
    assert oidc.decode_state_cookie(bool_exp, secret, now=1000.0) is None
    assert oidc.decode_state_cookie("!!!." + "0" * 64, secret, now=1000.0) is None


# --- PKCE --------------------------------------------------------------------


def test_pkce_pair_is_s256() -> None:
    verifier, challenge = oidc.new_pkce_pair()
    assert challenge == _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    assert verifier.isascii() and len(verifier) == 43
    assert all(char.isalnum() or char in "-_" for char in verifier)
    assert oidc.new_pkce_pair() != (verifier, challenge)
