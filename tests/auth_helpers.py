"""Real-auth HTTP helpers shared by the Task 6 tests."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password
from app.models import SetupState, User, utcnow

STRONG_PASSWORD = "Correct-Horse-Battery-99!"
OTHER_PASSWORD = "Tr0ub4dor-and-Three-Words-99"


@asynccontextmanager
async def real_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


def csrf_headers(client: httpx.AsyncClient) -> dict[str, str]:
    token = client.cookies.get("dispatch_csrf")
    return {"X-CSRF-Token": token} if token else {}


async def prime_csrf(client: httpx.AsyncClient) -> httpx.Response:
    response = await client.get("/api/v1/auth/csrf")
    assert response.status_code == 200, response.text
    return response


async def bootstrap_request(
    client: httpx.AsyncClient,
    setup_token: str,
    *,
    username: str = "root-admin",
    password: str = STRONG_PASSWORD,
    display_name: str = "Root Admin",
) -> httpx.Response:
    await prime_csrf(client)
    return await client.post(
        "/api/v1/setup/bootstrap",
        json={
            "setup_token": setup_token,
            "username": username,
            "display_name": display_name,
            "password": password,
        },
        headers=csrf_headers(client),
    )


async def login_request(client: httpx.AsyncClient, username: str, password: str) -> httpx.Response:
    await prime_csrf(client)
    return await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers=csrf_headers(client),
    )


async def create_real_user(
    db: AsyncSession,
    username: str,
    *,
    password: str = STRONG_PASSWORD,
    is_instance_admin: bool = False,
    is_disabled: bool = False,
    email: str | None = None,
    display_name: str | None = None,
) -> User:
    user = User(
        username=username,
        email=email,
        display_name=display_name or username,
        password_hash=hash_password(password),
        is_instance_admin=is_instance_admin,
        is_disabled=is_disabled,
    )
    db.add(user)
    await db.commit()
    return user


async def seed_setup_completed(db: AsyncSession) -> SetupState:
    state = await db.get(SetupState, 1)
    if state is None:
        state = SetupState(id=1, completed_at=utcnow())
        db.add(state)
    else:
        state.completed_at = utcnow()
    await db.commit()
    return state


def tokens_from_caplog(caplog) -> list[str]:
    tokens: list[str] = []
    for record in caplog.records:
        match = re.search(r"setup_token=(\S+)", record.getMessage())
        if match:
            tokens.append(match.group(1))
    return tokens
