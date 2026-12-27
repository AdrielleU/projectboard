"""An organization's status page: one word and its colour, for anyone with the address, without a login.

Claude sessions and notices belong to a person, not to an organization. So each person says which of their
folders (sessions) and apps (notices) count for which organization. Nothing counts until they do.
"""

import re
from datetime import datetime, timedelta

import structlog
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, delete, select, union
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import Db
from app.lamp import Light, most_urgent, notice_open
from app.models import (
    AgentKey,
    ClaudeSession,
    Notice,
    Org,
    OrgMember,
    Project,
    Purpose,
    Role,
    SourceKind,
    StatusSource,
    Task,
    User,
)
from app.orgs import org_for
from app.schema import OneLine
from app.security import CurrentUser, now

router = APIRouter()
log = structlog.get_logger()

ADDRESS = r"[a-z0-9]([a-z0-9-]{0,48}[a-z0-9])?"


class SourceOut(BaseModel):
    kind: SourceKind
    name: str
    org_id: int | None  # the organization it counts for
    org: str | None


class OrgStatus(BaseModel):
    allowed: bool  # by the server's STATUS_PAGE
    address: str | None  # None: this organization has no page
    state: Light
    sources: list[SourceOut]  # your own only


class PageIn(BaseModel):
    address: str | None = Field(max_length=50)

    @field_validator("address")
    @classmethod
    def fits_in_a_link(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(ADDRESS, value):
            raise ValueError("a-z, 0-9 and dashes only")
        return value


class SourceIn(BaseModel):
    kind: SourceKind
    name: OneLine = Field(min_length=1, max_length=200)
    counts: bool


class PublicStatus(BaseModel):
    org: str
    state: Light


async def state_of(db: AsyncSession, org_id: int, at: datetime) -> Light:
    """Like the lamp, but only what counts for this organization, from people who may work in it."""
    settings = get_settings()
    # Whoever may only look must not be able to put an alert on the organization's page.
    worker = and_(
        OrgMember.org_id == StatusSource.org_id,
        OrgMember.user_id == StatusSource.user_id,
        OrgMember.role != Role.READ,
    )
    sessions = (
        select(ClaudeSession.state)
        .join(
            StatusSource,
            and_(
                StatusSource.user_id == ClaudeSession.user_id,
                StatusSource.kind == SourceKind.FOLDER,
                StatusSource.name == ClaudeSession.project,
            ),
        )
        .join(OrgMember, worker)
        .where(
            StatusSource.org_id == org_id,
            ClaudeSession.last_seen_at > at - timedelta(minutes=settings.session_stale_minutes),
        )
    )
    notices = (
        select(Notice.kind)
        .join(
            StatusSource,
            and_(
                StatusSource.user_id == Notice.user_id,
                StatusSource.kind == SourceKind.APP,
                StatusSource.name == Notice.source,
            ),
        )
        .join(OrgMember, worker)
        .where(StatusSource.org_id == org_id, Notice.urgent, notice_open(at))
    )
    found = set(await db.scalars(union(sessions, notices)))
    due_today = (
        select(Task.id)
        .join(Project, Project.id == Task.project_id)
        .where(
            Project.org_id == org_id,
            Project.archived.is_(False),
            Task.due_on == at.astimezone(settings.timezone).date(),
            Task.done_at.is_(None),
        )
    )
    if await db.scalar(select(due_today.exists())):
        found.add(Light.DEADLINE)
    return most_urgent(found)


async def sources_of(db: AsyncSession, user: User) -> list[SourceOut]:
    """The folders and apps this person has, and what they count for."""
    folders = await db.scalars(
        select(ClaudeSession.project).where(ClaudeSession.user_id == user.id, ClaudeSession.project != "")
    )
    apps = await db.scalars(
        union(
            select(Notice.source).where(Notice.user_id == user.id),
            select(AgentKey.name).where(AgentKey.user_id == user.id, AgentKey.purpose == Purpose.NOTICES),
        )
    )
    known: dict[tuple[SourceKind, str], tuple[int, str] | None] = {}
    known.update({(SourceKind.FOLDER, name): None for name in folders})
    known.update({(SourceKind.APP, name): None for name in apps})
    # Also those that were quiet for a while: they still count when they come back.
    for source, name in await db.execute(
        select(StatusSource, Org.name)
        .join(Org, Org.id == StatusSource.org_id)
        .where(StatusSource.user_id == user.id)
    ):
        known[SourceKind(source.kind), source.name] = (source.org_id, name)
    return [
        SourceOut(kind=kind, name=name, org_id=org[0] if org else None, org=org[1] if org else None)
        for (kind, name), org in sorted(known.items(), key=lambda item: item[0])
    ]


@router.get("/orgs/{org_id}/status")
async def get_org_status(org_id: int, user: CurrentUser, db: Db) -> OrgStatus:
    org, _ = await org_for(db, user, org_id, Role.READ)
    return OrgStatus(
        allowed=get_settings().status_page,
        address=org.status_address,
        state=await state_of(db, org_id, now()),
        sources=await sources_of(db, user),
    )


@router.put("/orgs/{org_id}/status/page", status_code=204)
async def set_page(org_id: int, body: PageIn, user: CurrentUser, db: Db) -> None:
    """Turn the page on under this address, move it, or (null) turn it off."""
    org, _ = await org_for(db, user, org_id, Role.ADMIN)
    if body.address and not get_settings().status_page:
        raise HTTPException(409, "Status pages are off on this server")
    org.status_address = body.address
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(409, "This address is taken. Choose another one.") from None
    log.info("status_page", org_id=org_id, on=body.address is not None, username=user.username)


@router.put("/orgs/{org_id}/status/source", status_code=204)
async def set_source(org_id: int, body: SourceIn, user: CurrentUser, db: Db) -> None:
    """One of your own folders or apps counts for this organization, and so for no other; or it stops."""
    await org_for(db, user, org_id, Role.WRITE, lock=True)
    mine = {"user_id": user.id, "kind": body.kind, "name": body.name}
    if body.counts:
        await db.execute(
            insert(StatusSource)
            .values(**mine, org_id=org_id)
            .on_conflict_do_update(index_elements=["user_id", "kind", "name"], set_={"org_id": org_id})
        )
    else:
        await db.execute(delete(StatusSource).filter_by(**mine, org_id=org_id))
    await db.commit()


@router.get("/status/{address}")
async def get_status(address: str, db: Db) -> PublicStatus:
    """What anyone can read without a login: the organization's name and one word. No titles, no counts."""
    org = None
    if get_settings().status_page:
        org = await db.scalar(select(Org).where(Org.status_address == address))
    if org is None:  # the same answer for "off" and "never existed"
        raise HTTPException(404, "There is no status page at this address.")
    return PublicStatus(org=org.name, state=await state_of(db, org.id, now()))
