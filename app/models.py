from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(200))
    # Admins control the lamp, and only their Claude sessions light it.
    is_admin: Mapped[bool] = mapped_column(default=False)
    email: Mapped[str | None] = mapped_column(String(254))
    # Which events (app/notify.py) go to each channel.
    email_events: Mapped[list[str]] = mapped_column(ARRAY(String(10)), server_default="{approval,deadline}")
    push_events: Mapped[list[str]] = mapped_column(
        ARRAY(String(10)), server_default="{alert,approval,deadline,session}"
    )
    deadlines_told_on: Mapped[date | None]
    totp_secret: Mapped[str | None] = mapped_column(String(300))  # encrypted, see app/mfa.py
    totp_step: Mapped[int | None]  # the last one used
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Login(Base):
    """A signed-in browser. Only the hash of the cookie is stored."""

    __tablename__ = "logins"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime]
    # False: only the password was right, and all it may do is set up the second step.
    verified: Mapped[bool]
    pending_secret: Mapped[str | None] = mapped_column(String(300))  # encrypted; until it is confirmed
    user: Mapped[User] = relationship(lazy="joined")


class RecoveryCode(Base):
    """Works once instead of a code from the phone. Only its hash is stored."""

    __tablename__ = "recovery_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))


class Purpose(StrEnum):
    SESSIONS = "sessions"  # a computer reports its Claude sessions, and nothing else
    NOTICES = "notices"  # an app reports approvals and alerts
    TASKS = "tasks"  # the same, and Claude reads and changes tasks with the rights of the key's owner


class AgentKey(Base):
    """A key that lets a computer or an app in, for its purpose only."""

    __tablename__ = "agent_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    purpose: Mapped[str] = mapped_column(String(10), server_default=Purpose.SESSIONS)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    told_at: Mapped[datetime | None]  # when a message about its end went out
    user: Mapped[User] = relationship(lazy="joined")


class State(StrEnum):
    ATTENTION = "attention"
    WORKING = "working"
    DONE = "done"
    IDLE = "idle"
    ENDED = "ended"


class ClaudeSession(Base):
    __tablename__ = "claude_sessions"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    project: Mapped[str] = mapped_column(String(200))
    host: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(20))
    state_since: Mapped[datetime]
    last_seen_at: Mapped[datetime] = mapped_column(index=True)
    told_at: Mapped[datetime | None]  # when a message about "needs you" went out


class LampSwitch(Base):
    """One row: the on/off switch for every lamp notification."""

    __tablename__ = "lamp_switch"
    __table_args__ = (CheckConstraint("id = 1", name="one_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    enabled: Mapped[bool]


class NoticeKind(StrEnum):
    APPROVAL = "approval"
    ALERT = "alert"


class Notice(Base):
    """Something another system says is waiting. `source` is the name of the key that reported it, so
    a new key with the same name carries on where the old one stopped."""

    __tablename__ = "notices"
    __table_args__ = (UniqueConstraint("user_id", "source", "ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(100))
    ref: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(300))
    link: Mapped[str | None] = mapped_column(String(500))
    urgent: Mapped[bool]
    opened_at: Mapped[datetime]
    expires_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    dismissed_at: Mapped[datetime | None]
    told_at: Mapped[datetime | None]  # when a message about it went out


class PushDevice(Base):
    """A browser that agreed to get push messages."""

    __tablename__ = "push_devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    endpoint: Mapped[str] = mapped_column(String(2000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime]


class Delivery(Base):
    """A message that still has to go out. Deleted once it has."""

    __tablename__ = "deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("push_devices.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime]
    try_at: Mapped[datetime]
    tries: Mapped[int] = mapped_column(default=0)


# ---- boards ----
class Role(StrEnum):
    READ = "read"
    WRITE = "write"  # tasks and comments
    ADMIN = "admin"  # projects and columns too


class Org(Base):
    __tablename__ = "orgs"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    # Where its status page is, /status/ADDRESS. None: it has none.
    status_address: Mapped[str | None] = mapped_column(String(50), unique=True)
    # Whose Claude sessions it shows.
    status_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class OrgMember(Base):
    __tablename__ = "org_members"

    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String(10))


class Invite(Base):
    """A link that lets one person into an org. Only the hash of its token is stored. Deleted once used."""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]


class OrgChange(StrEnum):
    RENAME = "rename"
    MOVE = "move"  # everything in it into another org
    DELETE = "delete"
    STATUS = "status"  # its status page on or off


class OrgRequest(Base):
    """A change to an org that Claude asked for. Deleted once its person has approved or refused it."""

    __tablename__ = "org_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    asked_by: Mapped[str] = mapped_column(String(100))  # the key's name
    change: Mapped[str] = mapped_column(String(10))
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))
    into_id: Mapped[int | None] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))
    # The new name, or the address of the status page (None: off).
    name: Mapped[str | None] = mapped_column(String(100))
    expires_at: Mapped[datetime]


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    archived: Mapped[bool] = mapped_column(default=False)


class Status(Base):
    """A column on a project's board. Exactly one per project is the done column."""

    __tablename__ = "statuses"
    __table_args__ = (Index("one_done_status", "project_id", unique=True, postgresql_where=text("is_done")),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int]
    is_done: Mapped[bool] = mapped_column(default=False)


task_labels = Table(
    "task_labels",
    Base.metadata,
    Column("task_id", ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("label_id", ForeignKey("labels.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (CheckConstraint("priority BETWEEN 0 AND 5", name="priority_range"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("statuses.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str] = mapped_column(Text, default="")  # Markdown
    is_objective: Mapped[bool] = mapped_column(default=False)
    priority: Mapped[int] = mapped_column(default=0)  # 0 none, 1 low, 2 medium, 3 high, 4 urgent, 5 do now
    due_on: Mapped[date | None] = mapped_column(index=True)
    position: Mapped[int] = mapped_column(default=0)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    done_at: Mapped[datetime | None]  # set while the task is in the done column

    labels: Mapped[list[Label]] = relationship(secondary=task_labels, order_by="Label.name")
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])


class Label(Base):
    __tablename__ = "labels"
    __table_args__ = (Index("one_label_name_per_org", "org_id", text("lower(name)"), unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(50))


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    via: Mapped[str | None] = mapped_column(String(100))  # the key's name, when Claude wrote it
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    author: Mapped[User | None] = relationship()
