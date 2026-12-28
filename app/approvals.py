"""Changes to organizations that Claude asks for (hooks/board.py) and a person approves.

Claude's key can only ask. The person reads on the board, in the board's own words, what would happen, and
approves it with a code from their authenticator app. So a leaked key, or a text that misleads Claude, changes
no organization, and Claude never gets to see a code.
"""

from datetime import datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import mfa
from app.db import Db
from app.login_api import TOO_MANY, WRONG_CODE, CodeIn, locked
from app.models import Org, OrgChange, OrgMember, OrgRequest, Project, Role, Task, User
from app.orgs import delete_all, move_all, org_for
from app.schema import OneLine
from app.security import CurrentUser, PageOrKey, TaskKey, login_failures, now
from app.status import ADDRESS, check_allowed, put_page

router = APIRouter()
log = structlog.get_logger()

LASTS = timedelta(days=1)
MOST = 10  # open ones per person
CHANGED = "This list has changed. Look at it again."


class RequestOut(BaseModel):
    id: int
    text: str
    asked_by: str
    expires_at: datetime


class Ask(BaseModel):
    """Organizations by name, as the person sees them."""

    change: OrgChange
    org: OneLine = Field(max_length=100)
    new_name: OneLine = Field("", max_length=100)
    into: OneLine = Field("", max_length=100)
    address: str = Field("", max_length=50, pattern=f"^({ADDRESS})?$")  # of the status page; empty: off


class Approve(CodeIn):
    ids: list[int] = Field(min_length=1, max_length=MOST)  # the ones the person was looking at


def many(count: int, one: str, more: str) -> str:
    return f"{count} {one if count == 1 else more}"


async def in_words(db: AsyncSession, user: User, request: OrgRequest) -> str:
    """What approving it would do now. Refused when the person is no longer an admin of the orgs in it."""
    org, _ = await org_for(db, user, request.org_id, Role.ADMIN)
    if request.change == OrgChange.RENAME:
        return f"Rename {org.name} to {request.name}"
    if request.change == OrgChange.STATUS:
        if not request.name:
            return f"Turn off the status page of {org.name}"
        return (
            f"Turn on the status page of {org.name} at /status/{request.name}."
            " Without a login, it shows whether your Claude is working."
        )
    projects = select(Project.id).where(Project.org_id == org.id)
    boards = await db.scalar(select(func.count()).where(Project.org_id == org.id)) or 0
    tasks = await db.scalar(select(func.count()).where(Task.project_id.in_(projects))) or 0
    content = f"{many(boards, 'project', 'projects')} and {many(tasks, 'task', 'tasks')}"
    if request.change == OrgChange.DELETE or request.into_id is None:
        return f"Delete {org.name} with everything in it: {content}. Nothing brings it back."
    into, _ = await org_for(db, user, request.into_id, Role.ADMIN)
    there = select(OrgMember.user_id).where(OrgMember.org_id == into.id)
    lost = await db.scalar(
        select(func.count()).where(OrgMember.org_id == org.id, OrgMember.user_id.not_in(there))
    )
    text = f"Move everything in {org.name} ({content}) into {into.name}. {org.name} is gone afterwards."
    return f"{text} {many(lost, 'person loses', 'people lose')} access to it." if lost else text


async def named(db: AsyncSession, user: User, name: str) -> int:
    mine = select(OrgMember.org_id).where(OrgMember.user_id == user.id)
    found = list(await db.scalars(select(Org.id).where(Org.id.in_(mine), Org.name == name)))
    if not found:
        raise HTTPException(404, f"You are in no organization with the name {name!r}")
    if len(found) > 1:
        raise HTTPException(
            409, f"You are in {len(found)} organizations with the name {name!r}. Rename one first."
        )
    return found[0]


@router.post("/approvals", status_code=201)
async def ask(body: Ask, key: TaskKey, db: Db) -> RequestOut:
    """The same request again is the same one, with a new end."""
    user = key.user
    wanted: dict[str, Any] = {
        "user_id": user.id,
        "change": body.change,
        "org_id": await named(db, user, body.org),
    }
    if body.change == OrgChange.RENAME and not body.new_name:
        raise HTTPException(422, "To rename it, give the new name")
    if body.change == OrgChange.MOVE and body.into in ("", body.org):
        raise HTTPException(422, "To move it, name another organization that gets everything")
    wanted["into_id"] = await named(db, user, body.into) if body.change == OrgChange.MOVE else None
    wanted["name"] = body.new_name if body.change == OrgChange.RENAME else None
    if body.change == OrgChange.STATUS and body.address:
        check_allowed()
        wanted["name"] = body.address

    await locked(db, user)  # two at once must not both be the last one allowed
    await db.execute(delete(OrgRequest).where(OrgRequest.user_id == user.id, OrgRequest.expires_at <= now()))
    request = await db.scalar(select(OrgRequest).filter_by(**wanted))
    if request is None:
        if (await db.scalar(select(func.count()).where(OrgRequest.user_id == user.id)) or 0) >= MOST:
            raise HTTPException(409, f"{MOST} requests are waiting already. Answer them on the board first.")
        request = OrgRequest(**wanted)
    request.asked_by, request.expires_at = key.name, now() + LASTS
    text = await in_words(db, user, request)  # refuses what the person may not do
    db.add(request)
    await db.commit()
    log.info(
        "org_change_asked",
        request_id=request.id,
        change=request.change,
        org_id=request.org_id,
        key_id=key.id,
        username=user.username,
    )
    return RequestOut(id=request.id, text=text, asked_by=key.name, expires_at=request.expires_at)


@router.get("/approvals")
async def list_requests(user: PageOrKey, db: Db) -> list[RequestOut]:
    """Your own, the oldest first."""
    rows = await db.scalars(
        select(OrgRequest)
        .where(OrgRequest.user_id == user.id, OrgRequest.expires_at > now())
        .order_by(OrgRequest.id)
    )
    found = []
    for row in rows:
        try:
            text = await in_words(db, user, row)
        except HTTPException:  # no longer an admin there
            continue
        found.append(RequestOut(id=row.id, text=text, asked_by=row.asked_by, expires_at=row.expires_at))
    return found


async def carry_out(db: AsyncSession, user: User, request: OrgRequest) -> None:
    org, _ = await org_for(db, user, request.org_id, Role.ADMIN, lock=True)
    if request.change == OrgChange.RENAME and request.name:
        org.name = request.name
    elif request.change == OrgChange.MOVE and request.into_id:
        await move_all(db, user, org.id, request.into_id)
    elif request.change == OrgChange.DELETE:
        await delete_all(db, org.id)
    elif request.change == OrgChange.STATUS:
        await put_page(db, user, org.id, request.name)


@router.post("/approvals/approve", status_code=204)
async def approve(body: Approve, user: CurrentUser, db: Db) -> None:
    """All of them with one code, and either all of them happen or none."""
    if login_failures.start(user.username) is None:
        raise HTTPException(429, TOO_MANY)
    user = await locked(db, user)
    if not await mfa.check(db, user, body.code):
        log.warning("org_change_refused", reason="code", username=user.username)
        raise HTTPException(422, WRONG_CODE)
    login_failures.clear(user.username)
    await db.commit()  # the code is used up, whatever happens next

    mine = (OrgRequest.user_id == user.id, OrgRequest.id.in_(body.ids), OrgRequest.expires_at > now())
    requests = list(
        await db.scalars(select(OrgRequest).where(*mine).order_by(OrgRequest.id).with_for_update())
    )
    if len(requests) != len(set(body.ids)):
        raise HTTPException(409, CHANGED)
    # Every org first, in a fixed order, or two of these at once could wait for each other.
    orgs = {id_ for r in requests for id_ in (r.org_id, r.into_id) if id_}
    await db.execute(select(Org.id).where(Org.id.in_(orgs)).order_by(Org.id).with_for_update())
    await db.execute(delete(OrgRequest).where(*mine).execution_options(synchronize_session=False))
    for request in requests:
        await carry_out(db, user, request)
    await db.commit()
    for r in requests:
        log.info(
            "org_change_approved",
            request_id=r.id,
            change=r.change,
            org_id=r.org_id,
            into=r.into_id,
            asked_by=r.asked_by,
            username=user.username,
        )


@router.delete("/approvals/{request_id}", status_code=204)
async def refuse(request_id: int, user: CurrentUser, db: Db) -> None:
    mine = delete(OrgRequest).where(OrgRequest.id == request_id, OrgRequest.user_id == user.id)
    if await db.scalar(mine.returning(OrgRequest.id)) is None:
        raise HTTPException(404, CHANGED)
    await db.commit()
    log.info("org_change_refused", reason="person", request_id=request_id, username=user.username)
