"""Organizations: making them, who is in them, and invite links.

Anyone signed in may make an organization and becomes its first admin. An admin invites people with a link:
it works once, for a week, and only its hash is stored. Someone without an account makes one with it.
"""

import asyncio
import secrets
from datetime import datetime, timedelta

import structlog
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.boards import Created, Name, PersonOut, check_role, new_project
from app.db import Db
from app.login_api import start_login
from app.models import Invite, Label, Org, OrgMember, Project, Role, Task, User, task_labels
from app.schema import OneLine
from app.security import CurrentUser, PageOrKey, hash_password, new_user_problem, now, token_hash

router = APIRouter()
log = structlog.get_logger()

INVITE_LASTS = timedelta(days=7)
NO_INVITE = "This invite link was used, taken back or is too old. Ask for a new one."


# ---- shapes ----
class MemberOut(PersonOut):
    role: Role


class InviteOut(BaseModel):
    id: int
    role: Role
    invited_by: str
    expires_at: datetime


class OrgPage(BaseModel):
    id: int
    name: str
    role: Role
    members: list[MemberOut]
    invites: list[InviteOut]  # open ones; only admins see them


class MoveIn(BaseModel):
    into: int


class RoleIn(BaseModel):
    role: Role


class NewInvite(InviteOut):
    token: str  # shown once


class Token(BaseModel):
    token: str = Field(min_length=1, max_length=100)


class InviteFor(BaseModel):
    org: str
    role: Role
    invited_by: str


class SignUp(Token):
    username: OneLine = Field(max_length=50)
    name: OneLine = Field(min_length=1, max_length=100)
    password: str = Field(max_length=200)


# ---- access and membership ----
async def org_for(
    db: AsyncSession, user: User, org_id: int, need: Role, *, lock: bool = False
) -> tuple[Org, Role]:
    """`lock` first, then the role: two admins who change each other at once must not both succeed."""
    if lock:
        await db.scalar(select(Org.id).where(Org.id == org_id).with_for_update())
    row = (
        await db.execute(
            select(Org, OrgMember.role)
            .join(OrgMember, OrgMember.org_id == Org.id)
            .where(Org.id == org_id, OrgMember.user_id == user.id)
        )
    ).first()
    if row is None:
        raise HTTPException(404, "No such organization")
    org, role = row
    check_role(role, need)
    return org, Role(role)


async def put_member(db: AsyncSession, org_id: int, user_id: int, role: Role | None) -> None:
    """Add, change or (None) remove someone. Who is no longer an admin has no open invites and no status
    page either."""
    if role is None:
        await db.execute(delete(OrgMember).where(OrgMember.org_id == org_id, OrgMember.user_id == user_id))
        projects = select(Project.id).where(Project.org_id == org_id)
        await db.execute(
            update(Task)
            .where(Task.assignee_id == user_id, Task.project_id.in_(projects), Task.done_at.is_(None))
            .values(assignee_id=None)
        )
    else:
        await db.merge(OrgMember(org_id=org_id, user_id=user_id, role=role))
    if role != Role.ADMIN:
        await db.execute(delete(Invite).where(Invite.org_id == org_id, Invite.created_by_id == user_id))
        await db.execute(
            update(Org)
            .where(Org.id == org_id, Org.status_by_id == user_id)
            .values(status_address=None, status_by_id=None)
        )


async def member_for(db: AsyncSession, org_id: int, username: str) -> tuple[User, Role]:
    row = (
        await db.execute(
            select(User, OrgMember.role)
            .join(OrgMember, OrgMember.user_id == User.id)
            .where(OrgMember.org_id == org_id, User.username == username)
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Nobody with this username is in the organization")
    return row[0], Role(row[1])


async def keep_an_admin(db: AsyncSession, org_id: int, leaving: User) -> None:
    others = select(func.count()).where(
        OrgMember.org_id == org_id, OrgMember.role == Role.ADMIN, OrgMember.user_id != leaving.id
    )
    if not await db.scalar(others):
        raise HTTPException(409, "An organization needs an admin. Make someone else an admin first.")


# ---- organizations ----
@router.post("/orgs", status_code=201)
async def create_org(body: Name, user: PageOrKey, db: Db) -> Created:
    org = Org(name=body.name)
    db.add(org)
    await db.flush()
    await put_member(db, org.id, user.id, Role.ADMIN)
    await db.commit()
    log.info("org_created", org_id=org.id, username=user.username)
    return Created(id=org.id)


@router.get("/orgs/{org_id}")
async def get_org(org_id: int, user: CurrentUser, db: Db) -> OrgPage:
    org, role = await org_for(db, user, org_id, Role.READ)
    members = await db.execute(
        select(User, OrgMember.role)
        .join(OrgMember, OrgMember.user_id == User.id)
        .where(OrgMember.org_id == org_id)
        .order_by(User.name, User.id)
    )
    invites: list[InviteOut] = []
    if role == Role.ADMIN:
        rows = await db.execute(
            select(Invite, User.name)
            .join(User, User.id == Invite.created_by_id)
            .where(Invite.org_id == org_id, Invite.expires_at > now())
            .order_by(Invite.id)
        )
        invites = [
            InviteOut(id=i.id, role=Role(i.role), invited_by=name, expires_at=i.expires_at)
            for i, name in rows
        ]
    return OrgPage(
        id=org.id,
        name=org.name,
        role=role,
        members=[MemberOut(username=u.username, name=u.name, role=Role(r)) for u, r in members],
        invites=invites,
    )


@router.patch("/orgs/{org_id}", status_code=204)
async def rename_org(org_id: int, body: Name, user: CurrentUser, db: Db) -> None:
    org, _ = await org_for(db, user, org_id, Role.ADMIN)
    org.name = body.name
    await db.commit()


@router.post("/orgs/{org_id}/delete", status_code=204)
async def delete_org(org_id: int, body: Name, user: CurrentUser, db: Db) -> None:
    """With everything in it. The name has to be typed, because nothing brings it back."""
    org, _ = await org_for(db, user, org_id, Role.ADMIN, lock=True)
    if body.name != org.name:
        raise HTTPException(422, "The name does not match. Nothing was deleted.")
    await delete_all(db, org_id)
    await db.commit()
    log.info("org_deleted", org_id=org_id, username=user.username)


async def delete_all(db: AsyncSession, org_id: int) -> None:
    projects = select(Project.id).where(Project.org_id == org_id)
    await db.execute(delete(Task).where(Task.project_id.in_(projects)))  # tasks hold on to their columns
    await db.execute(delete(Org).where(Org.id == org_id))


@router.post("/orgs/{org_id}/move", status_code=204)
async def move_org(org_id: int, body: MoveIn, user: CurrentUser, db: Db) -> None:
    """Everything in it goes into another organization, and then it is gone."""
    await move_all(db, user, org_id, body.into)
    await db.commit()
    log.info("org_moved", org_id=org_id, into=body.into, username=user.username)


async def move_all(db: AsyncSession, user: User, org_id: int, into: int) -> None:
    """All projects at once, because tasks in one project can belong to an objective in another. They end up
    below a project with the old organization's name. People do not move: they would see all of the other one.
    """
    if into == org_id:
        raise HTTPException(422, "Choose another organization")
    found = {}
    for id_ in sorted((org_id, into)):  # always in this order, or two moves could wait for each other
        found[id_], _ = await org_for(db, user, id_, Role.ADMIN, lock=True)
    old = found[org_id]
    mine = select(Project.id).where(Project.org_id == org_id)

    # Labels: use the other organization's label of the same name, or take ours along.
    theirs = {
        name: id_
        for id_, name in await db.execute(
            select(Label.id, func.lower(Label.name)).where(Label.org_id == into)
        )
    }
    for label_id, name in (
        await db.execute(select(Label.id, func.lower(Label.name)).where(Label.org_id == org_id))
    ).all():
        if name in theirs:
            same = select(task_labels.c.task_id, literal(theirs[name])).where(
                task_labels.c.label_id == label_id
            )
            await db.execute(
                insert(task_labels).from_select(["task_id", "label_id"], same).on_conflict_do_nothing()
            )
            await db.execute(delete(Label).where(Label.id == label_id))
        else:
            await db.execute(update(Label).where(Label.id == label_id).values(org_id=into))

    # Nobody keeps an open task that they can't see any more.
    there = select(OrgMember.user_id).where(OrgMember.org_id == into)
    await db.execute(
        update(Task)
        .where(Task.project_id.in_(mine), Task.done_at.is_(None), Task.assignee_id.not_in(there))
        .values(assignee_id=None)
        .execution_options(synchronize_session=False)
    )

    top = select(Project.name).where(Project.org_id == org_id, Project.parent_id.is_(None))
    names = list(await db.scalars(top))
    if names and [name.lower() for name in names] != [old.name.lower()]:  # else it has that name already
        group = await new_project(db, into, old.name)
        await db.execute(
            update(Project)
            .where(Project.org_id == org_id, Project.parent_id.is_(None))
            .values(parent_id=group.id)
        )
    await db.execute(update(Project).where(Project.org_id == org_id).values(org_id=into))
    await db.execute(delete(Org).where(Org.id == org_id))


# ---- people ----
@router.patch("/orgs/{org_id}/members/{username}", status_code=204)
async def change_member(org_id: int, username: str, body: RoleIn, user: CurrentUser, db: Db) -> None:
    await org_for(db, user, org_id, Role.ADMIN, lock=True)
    person, _ = await member_for(db, org_id, username)
    if body.role != Role.ADMIN:
        await keep_an_admin(db, org_id, person)
    await put_member(db, org_id, person.id, body.role)
    await db.commit()
    log.info("member_changed", org_id=org_id, member=username, role=body.role, username=user.username)


@router.delete("/orgs/{org_id}/members/{username}", status_code=204)
async def remove_member(org_id: int, username: str, user: CurrentUser, db: Db) -> None:
    """An admin removes someone, or anyone leaves. Their open tasks here belong to nobody afterwards."""
    need = Role.READ if username == user.username else Role.ADMIN
    await org_for(db, user, org_id, need, lock=True)
    person, role = await member_for(db, org_id, username)
    if role == Role.ADMIN:
        await keep_an_admin(db, org_id, person)
    await put_member(db, org_id, person.id, None)
    await db.commit()
    log.info("member_removed", org_id=org_id, member=username, username=user.username)


# ---- invites ----
@router.post("/orgs/{org_id}/invites", status_code=201)
async def create_invite(org_id: int, body: RoleIn, user: CurrentUser, db: Db) -> NewInvite:
    await org_for(db, user, org_id, Role.ADMIN, lock=True)
    await db.execute(delete(Invite).where(Invite.expires_at < now()))
    token = secrets.token_urlsafe(32)
    invite = Invite(
        org_id=org_id,
        role=body.role,
        created_by_id=user.id,
        token_hash=token_hash(token),
        expires_at=now() + INVITE_LASTS,
    )
    db.add(invite)
    await db.commit()
    log.info("invite_created", org_id=org_id, invite_id=invite.id, role=body.role, username=user.username)
    return NewInvite(
        id=invite.id, role=body.role, invited_by=user.name, expires_at=invite.expires_at, token=token
    )


@router.delete("/orgs/{org_id}/invites/{invite_id}", status_code=204)
async def take_back_invite(org_id: int, invite_id: int, user: CurrentUser, db: Db) -> None:
    await org_for(db, user, org_id, Role.ADMIN)
    gone = await db.scalar(
        delete(Invite).where(Invite.id == invite_id, Invite.org_id == org_id).returning(Invite.id)
    )
    if gone is None:
        raise HTTPException(404, "No such invite")
    await db.commit()


async def invite_for(db: AsyncSession, token: str, *, lock: bool = False) -> tuple[Invite, Org]:
    """`lock` it to use it: it works only once. The org comes first, as everywhere else, or two requests
    could wait for each other."""
    query = select(Invite).where(Invite.token_hash == token_hash(token), Invite.expires_at > now())
    invite = await db.scalar(query)
    if invite and lock:
        await db.scalar(select(Org.id).where(Org.id == invite.org_id).with_for_update())
        invite = await db.scalar(query.with_for_update().execution_options(populate_existing=True))
    if invite is None:
        raise HTTPException(404, NO_INVITE)
    return invite, await db.get_one(Org, invite.org_id)


async def use_invite(db: AsyncSession, invite: Invite, user: User) -> None:
    await put_member(db, invite.org_id, user.id, Role(invite.role))
    await db.delete(invite)


@router.post("/invites/look")
async def look_at_invite(body: Token, db: Db) -> InviteFor:
    """No login needed: the link itself is the secret. A POST, so that it stays out of logs."""
    invite, org = await invite_for(db, body.token)
    inviter = await db.get_one(User, invite.created_by_id)
    return InviteFor(org=org.name, role=Role(invite.role), invited_by=inviter.name)


@router.post("/invites/accept")
async def accept_invite(body: Token, user: CurrentUser, db: Db) -> Created:
    invite, org = await invite_for(db, body.token, lock=True)
    if await db.get(OrgMember, (org.id, user.id)):
        raise HTTPException(409, f"You are in {org.name} already")
    await use_invite(db, invite, user)
    await db.commit()
    log.info("invite_used", org_id=org.id, invite_id=invite.id, username=user.username)
    return Created(id=org.id)


@router.post("/invites/sign-up", status_code=204)
async def sign_up(body: SignUp, response: Response, db: Db) -> None:
    """A new account. It can do nothing until its authenticator app is set up, like every first sign-in."""
    invite, org = await invite_for(db, body.token, lock=True)
    username = body.username.lower()
    if problem := new_user_problem(username, body.password):
        raise HTTPException(422, problem)
    password_hash = await asyncio.to_thread(hash_password, body.password)
    user = User(username=username, name=body.name, password_hash=password_hash)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, f"The username {username} is taken") from None
    await use_invite(db, invite, user)
    await start_login(db, response, user, verified=False)
    await db.commit()
    log.info("invite_used", org_id=org.id, invite_id=invite.id, username=username, new_account=True)
