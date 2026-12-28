"""Passwords, login cookies and agent keys."""

import asyncio
import hashlib
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated

import structlog
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Db
from app.models import AgentKey, Login, Purpose, User

log = structlog.get_logger()

COOKIE = "projectboard_login"
MIN_PASSWORD = 12
MAX_FAILURES = 5
FAILURE_WINDOW = 15 * 60  # seconds

_hasher = PasswordHasher()
# Checked when the username doesn't exist, so a wrong name takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


def now() -> datetime:
    return datetime.now(UTC)


def token_hash(token: str) -> str:
    # Plain SHA-256 is fine here: tokens are 256 random bits, not passwords people choose.
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def new_user_problem(username: str, password: str) -> str:
    """What is wrong with a new login, or nothing."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,49}", username):
        return "The username may have a-z, 0-9, dot, dash and underscore, up to 50 characters"
    if len(password) < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters"
    return ""


def _verify(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except Argon2Error, InvalidHashError:
        return False


async def password_ok(user: User | None, password: str) -> bool:
    # In a thread: Argon2 is slow on purpose and would hold up every other request.
    good = await asyncio.to_thread(_verify, user.password_hash if user else _DUMMY_HASH, password)
    return good and user is not None


class FailureLimit:
    """Blocks a username after too many wrong passwords or codes. In memory: the app runs as one process."""

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}

    def start(self, username: str) -> float | None:
        """Count a try before it is checked. None: too many, don't even check it."""
        at = time.monotonic()
        cutoff = at - FAILURE_WINDOW
        self._failures = {
            name: kept for name, times in self._failures.items() if (kept := [t for t in times if t > cutoff])
        }
        tries = self._failures.setdefault(username, [])
        if len(tries) >= MAX_FAILURES:
            return None
        tries.append(at)
        return at

    def take_back(self, username: str, attempt: float) -> None:
        if attempt in (tries := self._failures.get(username, [])):
            tries.remove(attempt)

    def clear(self, username: str) -> None:
        self._failures.pop(username, None)


login_failures = FailureLimit()


async def any_login(request: Request, db: Db) -> Login:
    """Also a login that still has to set up the second step."""
    token = request.cookies.get(COOKIE)
    if token:
        login = await db.get(Login, token_hash(token))
        if login and login.expires_at > now():
            return login
    raise HTTPException(401, "Please sign in")


AnyLogin = Annotated[Login, Depends(any_login)]


async def current_user(login: AnyLogin) -> User:
    if not login.verified:
        raise HTTPException(403, "Set up your authenticator app first")
    return login.user


CurrentUser = Annotated[User, Depends(current_user)]


async def admin_user(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Only an admin can do this")
    return user


async def key_for(purposes: set[Purpose], db: AsyncSession, authorization: str) -> AgentKey:
    scheme, _, token = authorization.partition(" ")
    key = None
    if scheme.lower() == "bearer" and token:
        key = await db.scalar(select(AgentKey).where(AgentKey.token_hash == token_hash(token)))
    if key is None:
        reason = "unknown"
    elif key.expires_at <= now():
        reason = "expired"
    elif key.purpose not in purposes:
        reason = "made for something else"
    else:
        if key.last_used_at is None or now() - key.last_used_at > timedelta(minutes=1):
            await db.execute(update(AgentKey).where(AgentKey.id == key.id).values(last_used_at=now()))
        return key
    log.warning("key_refused", reason=reason, key_id=key.id if key else None, wanted=sorted(purposes))
    raise HTTPException(401, "This key is missing, wrong, expired, revoked or made for something else")


async def agent_user(db: Db, authorization: Annotated[str, Header()] = "") -> User:
    # One key per computer is enough: the one that opens the tasks also reports the sessions.
    return (await key_for({Purpose.SESSIONS, Purpose.TASKS}, db, authorization)).user


async def notice_key(db: Db, authorization: Annotated[str, Header()] = "") -> AgentKey:
    return await key_for({Purpose.NOTICES}, db, authorization)


async def task_key(db: Db, authorization: Annotated[str, Header()] = "") -> AgentKey:
    key = await key_for({Purpose.TASKS}, db, authorization)
    await db.commit()  # last_used_at; the tools work in a session of their own
    return key


async def page_or_key(request: Request, db: Db, authorization: Annotated[str, Header()] = "") -> User:
    """Signed in on the page, or with the key of their computer (the commands in hooks/)."""
    if authorization:
        return (await key_for({Purpose.TASKS}, db, authorization)).user
    return await current_user(await any_login(request, db))


PageOrKey = Annotated[User, Depends(page_or_key)]


async def lamp_admin(user: PageOrKey) -> User:
    return await admin_user(user)


AgentUser = Annotated[User, Depends(agent_user)]
LampAdmin = Annotated[User, Depends(lamp_admin)]
NoticeKey = Annotated[AgentKey, Depends(notice_key)]
TaskKey = Annotated[AgentKey, Depends(task_key)]
