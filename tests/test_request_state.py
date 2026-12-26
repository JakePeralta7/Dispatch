"""Shared request-state helpers: settings fallback and throttle reuse."""

from __future__ import annotations

from types import SimpleNamespace

from app.auth.throttle import LoginThrottle
from app.config import Settings
from app.request_state import login_throttle_from_request, settings_from_request


def _request(**state: object) -> SimpleNamespace:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state)))


def test_settings_from_request_prefers_attached_settings() -> None:
    attached = Settings()
    request = _request(settings=attached)
    assert settings_from_request(request) is attached


def test_settings_from_request_falls_back_to_defaults() -> None:
    request = _request()
    settings = settings_from_request(request)
    assert isinstance(settings, Settings)
    assert settings_from_request(request) is not settings


def test_login_throttle_from_request_creates_and_stores_once() -> None:
    request = _request()
    first = login_throttle_from_request(request)
    second = login_throttle_from_request(request)
    assert isinstance(first, LoginThrottle)
    assert first is second
    assert request.app.state.login_throttle is first

    injected = LoginThrottle()
    injected_request = _request(login_throttle=injected)
    assert login_throttle_from_request(injected_request) is injected
