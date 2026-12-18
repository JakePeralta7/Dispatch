"""First-access setup: the database adapter around the setup-token policy.

The token lifecycle (mint, digest, constant-time verification, attempt
budget, completion) lives in the pure `app.auth.setup_token` policy. This
module owns what needs the process and the database: the setup advisory
lock, the singleton `SetupState` row, flushes, and the single bootstrap
log emission that the redaction exemption in `app.logging_config` pins.
"""

from __future__ import annotations

import logging

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.setup_token import MAX_SETUP_ATTEMPTS, SetupTokenPolicy
from app.models import SetupState, User, utcnow

logger = logging.getLogger("dispatch.auth.setup")

# Reserved advisory-lock key pair for setup. The two-integer
# pg_advisory_xact_lock(0, 0) sentinel cannot collide with Task 5's
# per-column locks, which key on (project_id, status_id) with serial ids
# starting at 1. Do not reuse (0, 0) for anything else.
SETUP_LOCK_KEY_1 = 0
SETUP_LOCK_KEY_2 = 0

SETUP_STATE_ID = 1

# One shared policy instance; `MAX_SETUP_ATTEMPTS` is re-exported above.
POLICY = SetupTokenPolicy(MAX_SETUP_ATTEMPTS)


async def acquire_setup_lock(db: AsyncSession) -> None:
    """Take the setup advisory lock for the caller's transaction."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:k1, :k2)"),
        {"k1": SETUP_LOCK_KEY_1, "k2": SETUP_LOCK_KEY_2},
    )


async def instance_admin_exists(db: AsyncSession) -> bool:
    return (
        await db.scalar(select(User.id).where(User.is_instance_admin.is_(True)).limit(1))
        is not None
    )


async def get_setup_state(db: AsyncSession) -> SetupState | None:
    return await db.get(SetupState, SETUP_STATE_ID)


async def is_setup_completed(db: AsyncSession) -> bool:
    """Completed once the marker is stamped, or an instance admin exists.

    The admin-exists arm keeps a directly-seeded or legacy admin from
    bricking the instance behind the fail-closed gate; bootstrap and the
    CLI always stamp the marker atomically with admin creation, so in
    normal operation both arms coincide.
    """
    state = await get_setup_state(db)
    if state is not None and state.completed_at is not None:
        return True
    return await instance_admin_exists(db)


async def needs_admin(db: AsyncSession) -> bool:
    return not await instance_admin_exists(db)


async def _mint_token(db: AsyncSession, state: SetupState) -> str:
    token = POLICY.mint(state)
    await db.flush()
    # The one and only place a setup token value is logged.
    logger.info("setup_token=%s", token)
    return token


async def ensure_setup_token(db: AsyncSession, *, rotate: bool = False) -> str | None:
    """Ensure a usable setup token exists, returning it only when minted.

    rotate=True (startup): while setup is incomplete, always mint a fresh
    token and reset attempts, so every boot yields a new logged token.

    rotate=False (status endpoint on-demand): mint only when no usable
    token exists yet - no singleton row, or a cleared hash with budget
    remaining (attempts < MAX_SETUP_ATTEMPTS). Never rotates an existing
    token, and never remints an exhausted budget; only a rotating ensure
    (next startup) revives an exhausted token.

    The caller owns the transaction (commit to persist). The setup
    advisory lock is taken first so concurrent ensures/bootstraps serialise.
    """
    await acquire_setup_lock(db)
    if await is_setup_completed(db):
        return None
    state = await get_setup_state(db)
    if state is None:
        state = SetupState(id=SETUP_STATE_ID, token_hash=None, attempts=0)
        db.add(state)
    if POLICY.should_mint(state, rotate=rotate):
        return await _mint_token(db, state)
    return None


async def run_startup_setup_hook(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Lifespan startup step: rotate-mint the setup token while incomplete."""
    async with session_factory() as db:
        await ensure_setup_token(db, rotate=True)
        await db.commit()


def verify_setup_token_value(state: SetupState | None, presented: str) -> bool:
    """Constant-time check of a presented token against the stored hash."""
    return POLICY.verify(state, presented)


async def record_failed_setup_attempt(db: AsyncSession, state: SetupState) -> None:
    """Persist one failed presentation against the global budget.

    At the budget the hash is cleared (attempts stays at the maximum);
    further presentations fail without incrementing until a rotating
    ensure mints again. Callers must commit for the increment to survive
    the failed request.
    """
    POLICY.record_failure(state)
    await db.flush()


def mark_setup_complete(state: SetupState) -> None:
    POLICY.complete(state, now=utcnow())
