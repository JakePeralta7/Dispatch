"""OIDC -> Dispatch MFA handoff redirects (pure, no issuer or database)."""

from __future__ import annotations

from app.api.oidc import post_login_location
from app.services.mfa import LoginMfaDecision


def test_plain_login_keeps_the_validated_target() -> None:
    assert post_login_location("/inbox?unread=1", LoginMfaDecision()) == "/inbox?unread=1"


def test_pending_second_factor_returns_to_the_challenge_page() -> None:
    location = post_login_location("/inbox?unread=1", LoginMfaDecision(challenge_required=True))
    assert location == "/login?mfa=1&next=%2Finbox%3Funread%3D1"


def test_setup_required_lands_on_the_app_shell() -> None:
    assert (
        post_login_location("/settings", LoginMfaDecision(setup_required=True)) == "/?mfa_setup=1"
    )
