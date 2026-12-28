"""Orgs, projects, columns, tasks and comments.

Everything belongs to an org, and every request goes through `project_for` or `task_for`: someone
outside the org gets "not found", someone with too low a role gets "not allowed".
"""

from datetime import date, datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Select, and_, case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, selectinload

from app.config import get_settings
from app.db import Db
from app.models import Comment, Label, Org, OrgMember, Project, Role, Status, Task, User
from app.schema import ManyLines, OneLine, Out
from app.security import CurrentUser, PageOrKey, now

router = APIRouter()
log = structlog.get_logger()

RANK = {Role.READ: 0, Role.WRITE: 1, Role.ADMIN: 2}
DONE_SHOWN = 30  # finished tasks on a board; the rest are found by search


def today() -> date:
    return datetime.now(get_settings().timezone).date()


# ---- access ----
def check_role(role: str, need: Role) -> None:
    if RANK[Role(role)] < RANK[need]:
        raise HTTPException(403, f"This needs the {need} role in this organization")


async def project_for(db: AsyncSession, user: User, project_id: int, need: Role) -> tuple[Project, Role]:
    row = (
        await db.execute(
            select(Project, OrgMember.role)
            .join(OrgMember, OrgMember.org_id == Project.org_id)
            .where(Project.id == project_id, OrgMember.user_id == user.id)
        )
    ).first()
    if row is None:
        raise HTTPException(404, "No such project")
    project, role = row
    check_role(role, need)
    return project, Role(role)


async def task_for(db: AsyncSession, user: User, task_id: int, need: Role) -> tuple[Task, Project, Role]:
    row = (
        await db.execute(
            select(Task, Project, OrgMember.role)
            .join(Project, Project.id == Task.project_id)
            .join(OrgMember, OrgMember.org_id == Project.org_id)
            .where(Task.id == task_id, OrgMember.user_id == user.id)
            .options(selectinload(Task.labels), selectinload(Task.assignee), selectinload(Task.created_by))
        )
    ).first()
    if row is None:
        raise HTTPException(404, "No such task")
    task, project, role = row
    check_role(role, need)
    return task, project, Role(role)


# ---- shapes ----
class Progress(BaseModel):
    total: int = 0
    done: int = 0
    late: int = 0
    next_due: date | None = None  # the first deadline that has not passed yet

    def add(self, other: Progress) -> None:
        self.total += other.total
        self.done += other.done
        self.late += other.late
        if other.next_due:
            self.next_due = min(self.next_due or other.next_due, other.next_due)


class ProjectOut(BaseModel):
    id: int
    parent_id: int | None
    name: str
    progress: Progress  # projects below this one included


class TaskRef(BaseModel):
    id: int
    title: str
    done: bool


class ObjectiveOut(TaskRef):
    progress: Progress


class OrgOut(BaseModel):
    id: int
    name: str
    role: Role
    projects: list[ProjectOut]
    objectives: list[ObjectiveOut]


class PersonOut(Out):
    username: str
    name: str


class Card(BaseModel):
    id: int
    status_id: int
    title: str
    is_objective: bool
    priority: int
    due_on: date | None
    late: bool
    assignee: PersonOut | None
    labels: list[str]
    parent: TaskRef | None
    subtasks: int
    subtasks_done: int
    comments: int


class StatusOut(Out):
    id: int
    name: str
    is_done: bool


class BoardOut(BaseModel):
    id: int
    org: str
    name: str
    path: list[str]  # names of the projects above this one
    description: str
    role: Role
    progress: Progress
    statuses: list[StatusOut]
    cards: list[Card]  # in board order; only the latest DONE_SHOWN finished ones
    members: list[PersonOut]
    labels: list[str]


class CommentOut(BaseModel):
    id: int
    author: str
    via: str | None  # the name of the key, when Claude wrote it for the author
    body: str
    created_at: datetime


class TaskOut(BaseModel):
    card: Card
    description: str
    project_id: int
    project: str
    org: str
    role: Role
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    done_at: datetime | None
    statuses: list[StatusOut]
    subtasks: list[TaskRef]
    comments: list[CommentOut]
    members: list[PersonOut]
    labels: list[str]


# ---- progress ----
async def progress_by(
    db: AsyncSession,
    group: InstrumentedAttribute[int] | InstrumentedAttribute[int | None],
    tasks: Select[int],
) -> dict[int, Progress]:
    """Progress of the tasks in `tasks`, grouped by a Task column. Objectives count through their subtasks."""
    is_open = Task.done_at.is_(None)
    rows = await db.execute(
        select(
            group,
            func.count(),
            func.count(Task.done_at),
            func.count().filter(is_open, Task.due_on < today()),
            func.min(Task.due_on).filter(is_open, Task.due_on >= today()),
        )
        .where(Task.id.in_(tasks), ~Task.is_objective)
        .group_by(group)
    )
    return {
        key: Progress(total=total, done=done, late=late, next_due=due)
        for key, total, done, late, due in rows
        if key is not None
    }


def roll_up(projects: list[Project], own: dict[int, Progress]) -> dict[int, Progress]:
    """Each project's progress with everything below it."""
    children: dict[int | None, list[int]] = {}
    for project in projects:
        children.setdefault(project.parent_id, []).append(project.id)
    totals: dict[int, Progress] = {}

    def visit(project_id: int) -> Progress:
        total = own.get(project_id, Progress()).model_copy()
        for child in children.get(project_id, []):
            total.add(visit(child))
        totals[project_id] = total
        return total

    for project in projects:
        if project.id not in totals:
            visit(project.id)
    return totals


@router.get("/orgs")
async def list_orgs(user: CurrentUser, db: Db) -> list[OrgOut]:
    memberships = (
        await db.execute(
            select(Org, OrgMember.role)
            .join(OrgMember, OrgMember.org_id == Org.id)
            .where(OrgMember.user_id == user.id)
            .order_by(Org.name)
        )
    ).all()
    org_ids = [org.id for org, _ in memberships]
    projects = list(
        await db.scalars(
            select(Project)
            .where(Project.org_id.in_(org_ids), ~Project.archived)
            .order_by(Project.name, Project.id)
        )
    )
    in_orgs = select(Task.id).join(Project, Project.id == Task.project_id).where(Project.org_id.in_(org_ids))
    totals = roll_up(projects, await progress_by(db, Task.project_id, in_orgs))
    of_objective = await progress_by(db, Task.parent_id, in_orgs.where(Task.parent_id.is_not(None)))
    objectives = (
        await db.execute(
            select(Project.org_id, Task)
            .join(Project, Project.id == Task.project_id)
            .where(Project.org_id.in_(org_ids), Task.is_objective, ~Project.archived)
            .order_by(Task.due_on.nulls_last(), Task.id)
        )
    ).all()
    return [
        OrgOut(
            id=org.id,
            name=org.name,
            role=Role(role),
            projects=[
                ProjectOut(id=p.id, parent_id=p.parent_id, name=p.name, progress=totals[p.id])
                for p in projects
                if p.org_id == org.id
            ],
            objectives=[
                ObjectiveOut(
                    id=t.id,
                    title=t.title,
                    done=t.done_at is not None,
                    progress=of_objective.get(t.id, Progress()),
                )
                for org_id, t in objectives
                if org_id == org.id
            ],
        )
        for org, role in memberships
    ]


# ---- deadlines and search ----
class FoundTask(TaskRef):
    project: str
    org: str
    due_on: date | None
    late: bool


def found(rows: list[tuple[Task, str, str]]) -> list[FoundTask]:
    return [
        FoundTask(
            id=task.id,
            title=task.title,
            done=task.done_at is not None,
            project=project,
            org=org,
            due_on=task.due_on,
            late=is_late(task),
        )
        for task, project, org in rows
    ]


def my_tasks(user: User) -> Select[Task, str, str]:
    return (
        select(Task, Project.name, Org.name)
        .join(Project, Project.id == Task.project_id)
        .join(Org, Org.id == Project.org_id)
        .join(OrgMember, OrgMember.org_id == Org.id)
        .where(OrgMember.user_id == user.id)
    )


@router.get("/deadlines")
async def deadlines(user: CurrentUser, db: Db) -> list[FoundTask]:
    """Open tasks with a deadline, the most urgent first."""
    query = my_tasks(user).where(Task.due_on.is_not(None), Task.done_at.is_(None), ~Project.archived)
    rows = await db.execute(query.order_by(Task.due_on, Task.priority.desc(), Task.id).limit(20))
    return found([(task, project, org) for task, project, org in rows])


@router.get("/search")
async def search(
    user: CurrentUser, db: Db, q: Annotated[OneLine, Query(min_length=1, max_length=200)]
) -> list[FoundTask]:
    """By number ("308" or "#308") or by words in the title."""
    number = q.removeprefix("#")
    if number.isascii() and number.isdigit() and int(number) < 2**31:
        match = Task.id == int(number)
    else:
        match = and_(*(Task.title.icontains(word, autoescape=True) for word in q.split()))
    rows = await db.execute(
        my_tasks(user).where(match).order_by(Task.done_at.is_not(None), Task.id.desc()).limit(20)
    )
    return found([(task, project, org) for task, project, org in rows])


# ---- boards ----
def is_late(task: Task) -> bool:
    return task.done_at is None and task.due_on is not None and task.due_on < today()


async def cards(db: AsyncSession, tasks: list[Task]) -> list[Card]:
    """Needs labels and assignee loaded."""
    ids = [task.id for task in tasks]
    subtasks = {
        parent: (total, done)
        for parent, total, done in await db.execute(
            select(Task.parent_id, func.count(), func.count(Task.done_at))
            .where(Task.parent_id.in_(ids))
            .group_by(Task.parent_id)
        )
    }
    comments: dict[int, int] = {
        task_id: count
        for task_id, count in await db.execute(
            select(Comment.task_id, func.count()).where(Comment.task_id.in_(ids)).group_by(Comment.task_id)
        )
    }
    parents = {
        row.id: TaskRef(id=row.id, title=row.title, done=row.done_at is not None)
        for row in await db.execute(
            select(Task.id, Task.title, Task.done_at).where(Task.id.in_({t.parent_id for t in tasks}))
        )
    }
    return [
        Card(
            id=task.id,
            status_id=task.status_id,
            title=task.title,
            is_objective=task.is_objective,
            priority=task.priority,
            due_on=task.due_on,
            late=is_late(task),
            assignee=PersonOut.model_validate(task.assignee) if task.assignee else None,
            labels=[label.name for label in task.labels],
            parent=parents.get(task.parent_id) if task.parent_id else None,
            subtasks=subtasks.get(task.id, (0, 0))[0],
            subtasks_done=subtasks.get(task.id, (0, 0))[1],
            comments=comments.get(task.id, 0),
        )
        for task in tasks
    ]


async def statuses_of(db: AsyncSession, project_id: int) -> list[Status]:
    return list(
        await db.scalars(
            select(Status).where(Status.project_id == project_id).order_by(Status.is_done, Status.position)
        )
    )


async def members_of(db: AsyncSession, org_id: int) -> list[PersonOut]:
    rows = await db.scalars(
        select(User)
        .join(OrgMember, OrgMember.user_id == User.id)
        .where(OrgMember.org_id == org_id)
        .order_by(User.name)
    )
    return [PersonOut.model_validate(row) for row in rows]


async def label_names(db: AsyncSession, org_id: int) -> list[str]:
    return list(await db.scalars(select(Label.name).where(Label.org_id == org_id).order_by(Label.name)))


@router.get("/projects/{project_id}")
async def get_board(project_id: int, user: CurrentUser, db: Db) -> BoardOut:
    project, role = await project_for(db, user, project_id, Role.READ)
    everything = list(await db.scalars(select(Project).where(Project.org_id == project.org_id)))
    by_id = {p.id: p for p in everything}
    path: list[str] = []
    above = by_id.get(project.parent_id or 0)
    while above:
        path.insert(0, above.name)
        above = by_id.get(above.parent_id or 0)

    here = select(Task).where(Task.project_id == project_id)
    load = (selectinload(Task.labels), selectinload(Task.assignee))
    unfinished = await db.scalars(
        here.where(Task.done_at.is_(None)).order_by(Task.position, Task.id).options(*load)
    )
    finished = await db.scalars(
        here.where(Task.done_at.is_not(None))
        .order_by(Task.done_at.desc(), Task.id.desc())
        .limit(DONE_SHOWN)
        .options(*load)
    )
    in_project = select(Task.id).where(Task.project_id == project_id)
    return BoardOut(
        id=project.id,
        org=(await db.get_one(Org, project.org_id)).name,
        name=project.name,
        path=path,
        description=project.description,
        role=role,
        progress=(await progress_by(db, Task.project_id, in_project)).get(project_id, Progress()),
        statuses=[StatusOut.model_validate(s) for s in await statuses_of(db, project_id)],
        cards=await cards(db, [*unfinished, *finished]),
        members=await members_of(db, project.org_id),
        labels=await label_names(db, project.org_id),
    )


class Name(BaseModel):
    name: OneLine = Field(min_length=1, max_length=100)


class ProjectIn(Name):
    parent_id: int | None = None


class ProjectPatch(BaseModel):
    name: OneLine | None = Field(default=None, min_length=1, max_length=100)
    archived: bool | None = None


class Created(BaseModel):
    id: int


async def new_project(db: AsyncSession, org_id: int, name: str, parent_id: int | None = None) -> Project:
    project = Project(org_id=org_id, parent_id=parent_id, name=name)
    db.add(project)
    await db.flush()
    for position, column in enumerate(("To-Do", "Doing", "Done")):
        db.add(Status(project_id=project.id, name=column, position=position, is_done=column == "Done"))
    return project


@router.post("/orgs/{org_id}/projects", status_code=201)
async def create_project(org_id: int, body: ProjectIn, user: PageOrKey, db: Db) -> Created:
    role = await db.scalar(
        select(OrgMember.role).where(OrgMember.org_id == org_id, OrgMember.user_id == user.id)
    )
    if role is None:
        raise HTTPException(404, "No such organization")
    check_role(role, Role.ADMIN)
    if body.parent_id is not None:
        parent = await db.get(Project, body.parent_id)
        if parent is None or parent.org_id != org_id:
            raise HTTPException(400, "The project above must be in the same org")
    project = await new_project(db, org_id, body.name, body.parent_id)
    await db.commit()
    return Created(id=project.id)


@router.patch("/projects/{project_id}", status_code=204)
async def change_project(project_id: int, body: ProjectPatch, user: CurrentUser, db: Db) -> None:
    project, _ = await project_for(db, user, project_id, Role.ADMIN)
    if body.name:
        project.name = body.name
    if body.archived is not None:
        project.archived = body.archived
    await db.commit()


@router.post("/projects/{project_id}/statuses", status_code=201)
async def create_status(project_id: int, body: Name, user: CurrentUser, db: Db) -> Created:
    """A new column, just before the done column."""
    await project_for(db, user, project_id, Role.ADMIN)
    last = await db.scalar(select(func.max(Status.position)).where(Status.project_id == project_id))
    status = Status(project_id=project_id, name=body.name, position=(last or 0) + 1)
    db.add(status)
    await db.commit()
    return Created(id=status.id)


async def status_for(db: AsyncSession, user: User, status_id: int) -> Status:
    status = await db.get(Status, status_id)
    if status is None:
        raise HTTPException(404, "No such column")
    await project_for(db, user, status.project_id, Role.ADMIN)
    return status


@router.patch("/statuses/{status_id}", status_code=204)
async def rename_status(status_id: int, body: Name, user: CurrentUser, db: Db) -> None:
    status = await status_for(db, user, status_id)
    status.name = body.name
    await db.commit()


@router.delete("/statuses/{status_id}", status_code=204)
async def delete_status(status_id: int, user: CurrentUser, db: Db) -> None:
    status = await status_for(db, user, status_id)
    # Locked, so that no task can slip into the column between the check and the delete.
    await db.scalar(select(Status.id).where(Status.id == status_id).with_for_update())
    if await db.scalar(select(func.count()).where(Task.status_id == status_id)):
        raise HTTPException(409, "Move the tasks out of this column first")
    siblings = await statuses_of(db, status.project_id)
    if status.is_done or len(siblings) <= 2:
        raise HTTPException(409, "A board needs a done column and at least one other")
    await db.delete(status)
    await db.commit()


# ---- tasks ----
Priority = Annotated[int, Field(ge=0, le=5)]
Labels = Annotated[list[Annotated[OneLine, Field(min_length=1, max_length=50)]], Field(max_length=20)]


class TaskIn(BaseModel):
    title: OneLine = Field(min_length=1, max_length=500)
    description: ManyLines = Field(default="", max_length=50_000)
    status_id: int | None = None  # the first column
    parent_id: int | None = None
    priority: Priority = 0
    due_on: date | None = None
    assignee: str | None = None
    labels: Labels = []


class TaskPatch(BaseModel):
    """Only the fields that are sent change."""

    title: OneLine = Field(default="", min_length=1, max_length=500)
    description: ManyLines = Field(default="", max_length=50_000)
    is_objective: bool = False
    priority: Priority = 0
    due_on: date | None = None
    assignee: str | None = None
    labels: Labels = []


class Move(BaseModel):
    status_id: int
    before_id: int | None = None  # None: at the bottom


async def set_labels(db: AsyncSession, task: Task, org_id: int, names: list[str]) -> None:
    wanted = {name.lower(): name for name in names}
    if wanted:
        await db.execute(
            insert(Label)
            .values([{"org_id": org_id, "name": name} for name in wanted.values()])
            .on_conflict_do_nothing()
        )
    rows = await db.scalars(select(Label).where(Label.org_id == org_id, func.lower(Label.name).in_(wanted)))
    task.labels = list(rows)


async def set_assignee(db: AsyncSession, task: Task, org_id: int, username: str | None) -> None:
    member = await db.scalar(
        select(User.id)
        .join(OrgMember, OrgMember.user_id == User.id)
        .where(OrgMember.org_id == org_id, User.username == username)
    )
    if username is not None and member is None:
        raise HTTPException(400, "Only people in this org can be assigned")
    task.assignee_id = member


@router.post("/projects/{project_id}/tasks", status_code=201)
async def create_task(project_id: int, body: TaskIn, user: CurrentUser, db: Db) -> Created:
    project, _ = await project_for(db, user, project_id, Role.WRITE)
    if body.parent_id is not None:
        _, parent_project, _ = await task_for(db, user, body.parent_id, Role.WRITE)
        if parent_project.org_id != project.org_id:
            raise HTTPException(400, "The parent task must be in the same org")
    statuses = await statuses_of(db, project_id)
    status = next((s for s in statuses if s.id == body.status_id), None) if body.status_id else statuses[0]
    if status is None:
        raise HTTPException(400, "That column is not on this board")
    last = await db.scalar(select(func.max(Task.position)).where(Task.status_id == status.id))
    task = Task(
        project_id=project_id,
        status_id=status.id,
        parent_id=body.parent_id,
        title=body.title,
        description=body.description,
        priority=body.priority,
        due_on=body.due_on,
        position=(last or 0) + 1,
        created_by_id=user.id,
        done_at=now() if status.is_done else None,
    )
    await set_labels(db, task, project.org_id, body.labels)
    await set_assignee(db, task, project.org_id, body.assignee)
    db.add(task)
    await db.commit()
    return Created(id=task.id)


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, user: CurrentUser, db: Db) -> TaskOut:
    task, project, role = await task_for(db, user, task_id, Role.READ)
    subtasks = await db.scalars(select(Task).where(Task.parent_id == task_id).order_by(Task.id))
    comments = await db.scalars(
        select(Comment)
        .where(Comment.task_id == task_id)
        .order_by(Comment.created_at, Comment.id)
        .options(selectinload(Comment.author))
    )
    [card] = await cards(db, [task])
    return TaskOut(
        card=card,
        description=task.description,
        project_id=project.id,
        project=project.name,
        org=(await db.get_one(Org, project.org_id)).name,
        role=role,
        created_by=task.created_by.name if task.created_by else None,
        created_at=task.created_at,
        updated_at=task.updated_at,
        done_at=task.done_at,
        statuses=[StatusOut.model_validate(s) for s in await statuses_of(db, project.id)],
        subtasks=[TaskRef(id=t.id, title=t.title, done=t.done_at is not None) for t in subtasks],
        comments=[
            CommentOut(
                id=c.id,
                author=c.author.name if c.author else "Deleted user",
                via=c.via,
                body=c.body,
                created_at=c.created_at,
            )
            for c in comments
        ],
        members=await members_of(db, project.org_id),
        labels=await label_names(db, project.org_id),
    )


@router.patch("/tasks/{task_id}", status_code=204)
async def change_task(task_id: int, body: TaskPatch, user: CurrentUser, db: Db) -> None:
    task, project, _ = await task_for(db, user, task_id, Role.WRITE)
    changes = body.model_dump(exclude_unset=True)
    if "labels" in changes:
        await set_labels(db, task, project.org_id, changes.pop("labels"))
    if "assignee" in changes:
        await set_assignee(db, task, project.org_id, changes.pop("assignee"))
    for field, value in changes.items():
        setattr(task, field, value)
    task.updated_at = now()
    await db.commit()


@router.post("/tasks/{task_id}/move", status_code=204)
async def move_task(task_id: int, body: Move, user: CurrentUser, db: Db) -> None:
    task, project, _ = await task_for(db, user, task_id, Role.WRITE)
    # One move at a time per project, so two people dragging can't mix up the order.
    await db.scalar(select(Project.id).where(Project.id == project.id).with_for_update())
    status = await db.get(Status, body.status_id)
    if status is None or status.project_id != project.id:
        raise HTTPException(400, "That column is not on this board")

    if status.is_done:  # sorted by when they were finished, so there is no position to set
        task.done_at = task.done_at or now()
    else:
        order = list(
            await db.scalars(
                select(Task.id)
                .where(Task.status_id == status.id, Task.id != task_id)
                .order_by(Task.position, Task.id)
            )
        )
        at = order.index(body.before_id) if body.before_id in order else len(order)
        order.insert(at, task_id)
        places = {id_: place for place, id_ in enumerate(order)}
        await db.execute(
            update(Task)
            .where(Task.id.in_(places))
            .values(position=case(places, value=Task.id))
            .execution_options(synchronize_session=False)
        )
        task.done_at = None
    if task.status_id != status.id:
        task.status_id = status.id
        task.updated_at = now()
    await db.commit()


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: int, user: CurrentUser, db: Db) -> None:
    """For good. Its subtasks stay, without a parent."""
    await task_for(db, user, task_id, Role.WRITE)
    await db.execute(delete(Task).where(Task.id == task_id))
    await db.commit()
    log.info("task_deleted", task_id=task_id, username=user.username)


class CommentIn(BaseModel):
    body: ManyLines = Field(min_length=1, max_length=20_000)


async def comment_on(
    db: AsyncSession, user: User, task_id: int, body: CommentIn, via: str | None = None
) -> Created:
    task, _, _ = await task_for(db, user, task_id, Role.WRITE)
    comment = Comment(task_id=task_id, author_id=user.id, via=via, body=body.body)
    db.add(comment)
    task.updated_at = now()
    await db.commit()
    return Created(id=comment.id)


@router.post("/tasks/{task_id}/comments", status_code=201)
async def add_comment(task_id: int, body: CommentIn, user: CurrentUser, db: Db) -> Created:
    return await comment_on(db, user, task_id, body)
