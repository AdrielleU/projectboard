"""An organization's status page: one word and its colour, for anyone with the address, without a login.

It shows the Claude sessions of the admin who turned it on, and only theirs: nobody else's work is made
public by someone else's choice. It goes off when they stop being an admin there (`put_member`).
"""

import re
from datetime import datetime, timedelta

import structlog
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import Db
from app.lamp import Light, most_urgent
from app.models import ClaudeSession, Org, Role, User
from app.orgs import org_for
from app.security import CurrentUser, now

router = APIRouter()
log = structlog.get_logger()

ADDRESS = r"[a-z0-9]([a-z0-9-]{0,48}[a-z0-9])?"


class PageOut(BaseModel):
    address: str
    shows: str  # whose Claude sessions
    state: Light


class OrgStatus(BaseModel):
    allowed: bool  # by the server's STATUS_PAGE
    page: PageOut | None  # None: it is off


class PageIn(BaseModel):
    address: str | None = Field(max_length=50)

    @field_validator("address")
    @classmethod
    def fits_in_a_link(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(ADDRESS, value):
            raise ValueError("a-z, 0-9 and dashes only")
        return value


class PublicStatus(BaseModel):
    org: str
    state: Light


async def state_of(db: AsyncSession, user_id: int, at: datetime) -> Light:
    alive = at - timedelta(minutes=get_settings().session_stale_minutes)
    return most_urgent(
        set(
            await db.scalars(
                select(ClaudeSession.state).where(
                    ClaudeSession.user_id == user_id, ClaudeSession.last_seen_at > alive
                )
            )
        )
    )


@router.get("/orgs/{org_id}/status")
async def get_org_status(org_id: int, user: CurrentUser, db: Db) -> OrgStatus:
    org, _ = await org_for(db, user, org_id, Role.READ)
    page = None
    if org.status_address and org.status_by_id:
        shows = await db.get_one(User, org.status_by_id)
        page = PageOut(
            address=org.status_address, shows=shows.name, state=await state_of(db, shows.id, now())
        )
    return OrgStatus(allowed=get_settings().status_page, page=page)


@router.put("/orgs/{org_id}/status", status_code=204)
async def set_page(org_id: int, body: PageIn, user: CurrentUser, db: Db) -> None:
    """Turn the page on under this address, with your own sessions; or (null) turn it off."""
    await put_page(db, user, org_id, body.address)
    await db.commit()
    log.info("status_page", org_id=org_id, on=body.address is not None, username=user.username)


def check_allowed() -> None:
    if not get_settings().status_page:
        raise HTTPException(409, "Status pages are off on this server")


async def put_page(db: AsyncSession, user: User, org_id: int, address: str | None) -> None:
    org, _ = await org_for(db, user, org_id, Role.ADMIN, lock=True)
    if address:
        check_allowed()
    org.status_address = address
    org.status_by_id = user.id if address else None
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "This address is taken. Choose another one.") from None


async def page_at(db: AsyncSession, address: str) -> tuple[Org, int]:
    org = None
    if get_settings().status_page:
        org = await db.scalar(select(Org).where(Org.status_address == address))
    if org is None or org.status_by_id is None:  # the same answer for "off" and "never existed"
        raise HTTPException(404, "There is no status page at this address.")
    return org, org.status_by_id


@router.get("/status/{address}")
async def get_status(address: str, db: Db) -> PublicStatus:
    """What anyone can read without a login: the organization's name and one word. No titles, no counts."""
    org, user_id = await page_at(db, address)
    return PublicStatus(org=org.name, state=await state_of(db, user_id, now()))


@router.get("/status/{address}/manifest")
async def get_manifest(address: str, db: Db) -> dict[str, object]:
    """Makes "Add to Home Screen" on a phone keep this page, and not the board's first page."""
    org, _ = await page_at(db, address)
    page = f"/status/{address}"
    return {
        "id": page,
        "name": f"{org.name} status",
        "short_name": org.name,
        "start_url": page,
        "scope": page,
        "display": "standalone",
        "background_color": "#fafaf9",
        "theme_color": "#fafaf9",
        "icons": [
            {"src": f"/icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png"}
            for size in (192, 512)
        ],
    }
