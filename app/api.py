import secrets
from datetime import datetime, timedelta
from typing import Literal

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import case, delete, select
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db import Db
from app.lamp import Lamp, Light, switch_on
from app.models import AgentKey, ClaudeSession, LampSwitch, Purpose, State
from app.notify import key_ending
from app.schema import OneLine, Out
from app.security import (
    AdminUser,
    AgentUser,
    CurrentUser,
    now,
    token_hash,
)

router = APIRouter()
log = structlog.get_logger()

FORGET_AFTER = timedelta(days=7)  # finished sessions are deleted after this


# ---- Claude sessions ----
class SessionEvent(BaseModel):
    session_id: OneLine = Field(min_length=1, max_length=100)
    state: State
    project: OneLine = Field(max_length=200)
    host: OneLine = Field(max_length=100)


class SessionOut(Out):
    session_id: str
    project: str
    host: str
    state: State
    state_since: datetime
    last_seen_at: datetime


@router.post("/session-events", status_code=204)
async def session_event(event: SessionEvent, user: AgentUser, db: Db, request: Request) -> None:
    at = now()
    new = insert(ClaudeSession).values(
        user_id=user.id, state_since=at, last_seen_at=at, **event.model_dump(mode="json")
    )
    same_state = ClaudeSession.state == new.excluded.state
    await db.execute(
        new.on_conflict_do_update(
            index_elements=["user_id", "session_id"],
            set_={
                "project": new.excluded.project,
                "host": new.excluded.host,
                "state": new.excluded.state,
                "state_since": case((same_state, ClaudeSession.state_since), else_=at),
                "last_seen_at": at,
            },
        )
    )
    await db.execute(delete(ClaudeSession).where(ClaudeSession.last_seen_at < at - FORGET_AFTER))
    await db.commit()
    if user.is_admin:
        lamp: Lamp = request.app.state.lamp
        await lamp.refresh(event=True)


@router.get("/sessions")
async def list_sessions(user: CurrentUser, db: Db) -> list[SessionOut]:
    """Your own sessions that are still alive, the ones that need you first."""
    cutoff = now() - timedelta(minutes=get_settings().session_stale_minutes)
    order = case({"attention": 0, "working": 1, "done": 2}, value=ClaudeSession.state, else_=3)
    rows = await db.scalars(
        select(ClaudeSession)
        .where(
            ClaudeSession.user_id == user.id,
            ClaudeSession.state != State.ENDED,
            ClaudeSession.last_seen_at > cutoff,
        )
        .order_by(order, ClaudeSession.project, ClaudeSession.session_id)
    )
    return [SessionOut.model_validate(row) for row in rows]


# ---- lamp ----
class LampIn(BaseModel):
    enabled: bool


class LampOut(BaseModel):
    enabled: bool
    connected: bool  # a lamp address is set; it says nothing about the lamp answering
    showing: Light | None  # the last thing sent to the lamp
    state: Light  # what is true now, also while the switch is off


async def lamp_view(request: Request, db: Db) -> LampOut:
    lamp: Lamp = request.app.state.lamp
    return LampOut(
        enabled=await switch_on(db),
        connected=lamp.ip is not None,
        showing=lamp.shown,
        state=await lamp.target(db),
    )


@router.get("/lamp")
async def get_lamp(_: AdminUser, request: Request, db: Db) -> LampOut:
    return await lamp_view(request, db)


@router.put("/lamp")
async def set_lamp(body: LampIn, user: AdminUser, request: Request, db: Db) -> LampOut:
    await db.execute(
        insert(LampSwitch)
        .values(id=1, enabled=body.enabled)
        .on_conflict_do_update(index_elements=["id"], set_={"enabled": body.enabled})
    )
    await db.commit()
    log.info("lamp_switch", enabled=body.enabled, username=user.username)
    await request.app.state.lamp.refresh(event=True)
    return await lamp_view(request, db)


# ---- status page ----
class StatusOut(BaseModel):
    state: Light


@router.get("/status")
async def get_status(request: Request, db: Db) -> StatusOut:
    """The only data anyone can read without a login, so one word: no names, titles or counts."""
    if not get_settings().status_page:
        raise HTTPException(404, "The status page is off on this server.")
    lamp: Lamp = request.app.state.lamp
    return StatusOut(state=await lamp.target(db))


# ---- agent keys ----
class KeyIn(BaseModel):
    name: OneLine = Field(min_length=1, max_length=100)
    purpose: Purpose = Purpose.SESSIONS
    days: Literal[30, 60, 90] = 90


class KeyOut(Out):
    id: int
    name: str
    purpose: Purpose
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    ending: bool = False  # ends within a week or has ended, and no newer key took its place


class NewKeyOut(KeyOut):
    key: str  # shown once, never stored


@router.get("/keys")
async def list_keys(user: CurrentUser, db: Db) -> list[KeyOut]:
    rows = await db.scalars(select(AgentKey).where(AgentKey.user_id == user.id).order_by(AgentKey.id))
    ending = set(await db.scalars(select(AgentKey.id).where(AgentKey.user_id == user.id, key_ending(now()))))
    return [KeyOut.model_validate(row).model_copy(update={"ending": row.id in ending}) for row in rows]


@router.post("/keys", status_code=201)
async def create_key(body: KeyIn, user: CurrentUser, db: Db) -> NewKeyOut:
    token = "pb_" + secrets.token_urlsafe(32)
    key = AgentKey(
        user_id=user.id,
        name=body.name,
        purpose=body.purpose,
        token_hash=token_hash(token),
        expires_at=now() + timedelta(days=body.days),
    )
    db.add(key)
    await db.commit()
    await db.refresh(key)
    log.info("key_created", key_id=key.id, username=user.username)
    return NewKeyOut(**KeyOut.model_validate(key).model_dump(), key=token)


@router.delete("/keys/{key_id}", status_code=204)
async def revoke_key(key_id: int, user: CurrentUser, db: Db) -> None:
    gone = await db.scalar(
        delete(AgentKey).where(AgentKey.id == key_id, AgentKey.user_id == user.id).returning(AgentKey.id)
    )
    if gone is None:
        raise HTTPException(404, "No such key")
    await db.commit()
    log.info("key_revoked", key_id=key_id, username=user.username)
