"""Signing in: password first, then a code. The first time, setting the code up."""

import secrets
from datetime import timedelta
from typing import Literal

import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import mfa
from app.config import get_settings
from app.db import Db
from app.models import Login, RecoveryCode, User
from app.schema import Out, one_line
from app.security import COOKIE, AnyLogin, CurrentUser, login_failures, now, password_ok, token_hash

router = APIRouter()
log = structlog.get_logger()

SETUP_TIME = timedelta(minutes=15)  # how long a login lasts that may only set up the second step
TOO_MANY = "Too many wrong tries. Try again in 15 minutes."
WRONG_CODE = "This code is wrong or was used before. Wait for the next one."


class LoginIn(BaseModel):
    username: str = Field(max_length=50)
    password: str = Field(max_length=200)
    code: str = Field(default="", max_length=30)


class LoginOut(BaseModel):
    next: Literal["code", "setup", "board"]


class UserOut(Out):
    username: str
    name: str
    is_admin: bool


class MeOut(UserOut):
    mfa_ready: bool


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)


class SetupOut(BaseModel):
    qr: str
    key: str  # the same, for typing over


class RecoveryOut(BaseModel):
    recovery_codes: list[str]  # shown once, stored as hashes


class MfaOut(BaseModel):
    recovery_codes_left: int


async def start_login(db: AsyncSession, response: Response, user: User, *, verified: bool) -> None:
    settings = get_settings()
    lifetime = timedelta(hours=settings.login_hours) if verified else SETUP_TIME
    token = secrets.token_urlsafe(32)
    await db.execute(delete(Login).where(Login.expires_at < now()))
    db.add(
        Login(token_hash=token_hash(token), user_id=user.id, expires_at=now() + lifetime, verified=verified)
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )


async def locked(db: AsyncSession, user: User) -> User:
    """Read again and held until the commit, so that one code can't be used by two requests."""
    return await db.get_one(User, user.id, with_for_update=True, populate_existing=True)


@router.post("/login")
async def sign_in(body: LoginIn, response: Response, db: Db) -> LoginOut:
    username = one_line(body.username).lower()
    # Counted before checking: many tries sent at the same moment must not all slip through.
    attempt = login_failures.start(username)
    if attempt is None:
        raise HTTPException(429, TOO_MANY)
    user = await db.scalar(select(User).where(User.username == username))
    if not await password_ok(user, body.password) or user is None:
        log.warning("login_failed", username=username, step="password")
        raise HTTPException(401, "Wrong username or password")

    user = await locked(db, user)
    if user.totp_secret is None:
        login_failures.clear(username)
        await start_login(db, response, user, verified=False)
        await db.commit()
        log.info("login_needs_setup", username=username)
        return LoginOut(next="setup")
    if not body.code:
        # Takes back only this try. Clearing them all would give someone who knows the password
        # endless tries at the code.
        login_failures.take_back(username, attempt)
        return LoginOut(next="code")
    if not await mfa.check(db, user, body.code):
        log.warning("login_failed", username=username, step="code")
        raise HTTPException(401, WRONG_CODE)
    login_failures.clear(username)
    await start_login(db, response, user, verified=True)
    await db.commit()
    log.info("login_ok", username=username)
    return LoginOut(next="board")


@router.post("/logout", status_code=204)
async def sign_out(request: Request, response: Response, db: Db) -> None:
    if token := request.cookies.get(COOKIE):
        await db.execute(delete(Login).where(Login.token_hash == token_hash(token)))
        await db.commit()
    response.delete_cookie(COOKIE)


@router.get("/me")
async def me(login: AnyLogin) -> MeOut:
    shown = UserOut.model_validate(login.user).model_dump()
    return MeOut(**shown, mfa_ready=login.verified)


# ---- setting it up ----
@router.post("/mfa/setup")
async def set_up(login: AnyLogin, db: Db) -> SetupOut:
    """Asking again gives the same secret, so reloading the page does not spoil a scanned code."""
    if login.verified or login.user.totp_secret:
        raise HTTPException(409, "The second step is already set up. Sign in again.")
    if login.pending_secret is None:
        login.pending_secret = mfa.new_secret()
        await db.commit()
    return SetupOut(
        qr=mfa.qr_code(login.pending_secret, login.user.username), key=mfa.plain(login.pending_secret)
    )


@router.post("/mfa/confirm")
async def confirm(body: CodeIn, login: AnyLogin, response: Response, db: Db) -> RecoveryOut:
    user = await locked(db, login.user)
    if login.verified or user.totp_secret or login.pending_secret is None:
        raise HTTPException(409, "The second step is already set up. Sign in again.")
    step = mfa.matching_step(login.pending_secret, mfa.tidy(body.code), None)
    if step is None:
        raise HTTPException(422, "This code does not match. Check that your phone's clock is right.")
    user.totp_secret, user.totp_step = login.pending_secret, step
    codes = await mfa.new_recovery_codes(db, user)
    # Whoever else signed in with just the password is out.
    await db.execute(delete(Login).where(Login.user_id == user.id))
    await start_login(db, response, user, verified=True)
    await db.commit()
    log.info("mfa_set_up", username=user.username)
    return RecoveryOut(recovery_codes=codes)


@router.get("/mfa")
async def mfa_state(user: CurrentUser, db: Db) -> MfaOut:
    count = select(func.count()).select_from(RecoveryCode).where(RecoveryCode.user_id == user.id)
    return MfaOut(recovery_codes_left=await db.scalar(count) or 0)


@router.post("/mfa/replace", status_code=204)
async def replace(body: CodeIn, user: CurrentUser, response: Response, db: Db) -> None:
    """A new phone: needs a code from the old one, or a recovery code. Setting up starts over."""
    if login_failures.start(user.username) is None:
        raise HTTPException(429, TOO_MANY)
    user = await locked(db, user)
    if not await mfa.check(db, user, body.code):
        log.warning("mfa_replace_failed", username=user.username)
        raise HTTPException(422, WRONG_CODE)
    login_failures.clear(user.username)
    await mfa.forget(db, user)
    await db.execute(delete(Login).where(Login.user_id == user.id))
    await start_login(db, response, user, verified=False)
    await db.commit()
    log.info("mfa_replaced", username=user.username)
