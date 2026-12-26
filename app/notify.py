"""Email and push. A message is stored first and sent after, so a restart or a mail server that is
down for a while loses nothing.

Quiet on purpose: things that happen together become one message, a Claude session has to wait a
minute for its person first, and deadlines come at most once a day.
"""

import asyncio
import json
import smtplib
import ssl
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from enum import StrEnum
from urllib.parse import urlsplit

import structlog
from pywebpush import WebPushException, webpush
from sqlalchemy import ColumnElement, and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.config import Settings
from app.lamp import DAY_STARTS, notice_open
from app.models import (
    AgentKey,
    ClaudeSession,
    Delivery,
    Notice,
    OrgMember,
    Project,
    PushDevice,
    State,
    Task,
    User,
)
from app.security import now

log = structlog.get_logger()

CHECK_EVERY = 15  # seconds
SESSION_WAITS = timedelta(minutes=1)
TOO_OLD = {"session": timedelta(hours=1)}  # not worth sending after this; everything else: a day
RETRY_MINUTES = (1, 5, 15, 60, 240)
ALWAYS = ("test", "key")  # events nobody can switch off
KEY_WARNING = timedelta(days=7)
SHOWN = 5  # lines in one message
SEND_TIMEOUT = 15  # seconds
# Browsers choose the address push messages go to. Only the real push services are accepted, or
# someone could make this server call addresses inside our network.
PUSH_HOSTS = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    ".push.apple.com",
    ".notify.windows.com",
)


class Event(StrEnum):
    APPROVAL = "approval"
    ALERT = "alert"
    DEADLINE = "deadline"
    SESSION = "session"


class DeviceGoneError(Exception):
    """The browser no longer takes messages: permission withdrawn, or app removed."""


def push_host_ok(endpoint: str) -> bool:
    url = urlsplit(endpoint)
    host = url.hostname or ""
    return (
        url.scheme == "https"
        and url.netloc == host  # no port, no user
        and any(host.endswith(known) if known.startswith(".") else host == known for known in PUSH_HOSTS)
    )


# ---- what to tell ----
def lines(items: Sequence[str]) -> str:
    more = len(items) - SHOWN
    return "\n".join([*items[:SHOWN], *([f"and {more} more"] if more > 0 else [])])


def heading(count: int, one: str, many: str) -> str:
    return one if count == 1 else f"{count} {many}"


async def queue(
    db: AsyncSession, settings: Settings, user: User, event: str, title: str, body: str, path: str = "/"
) -> list[Delivery]:
    """One delivery per place this person wants this kind of message. ALWAYS goes to all of them."""
    at = now()
    targets: list[int | None] = []
    if settings.email_ready and user.email and event in (*user.email_events, *ALWAYS):
        targets.append(None)
    if settings.push_ready and event in (*user.push_events, *ALWAYS):
        targets += await db.scalars(select(PushDevice.id).where(PushDevice.user_id == user.id))
    new = [
        Delivery(
            user_id=user.id,
            device_id=device,
            event=event,
            title=title[:200],
            body=body,
            path=path,
            created_at=at,
            try_at=at,
        )
        for device in targets
    ]
    db.add_all(new)
    return new


async def collect_notices(db: AsyncSession, settings: Settings, user: User) -> None:
    fresh = list(
        await db.scalars(
            select(Notice)
            .where(Notice.user_id == user.id, Notice.urgent, Notice.told_at.is_(None), notice_open(now()))
            .order_by(Notice.id)
            .with_for_update()
        )
    )
    for event, one, many in (
        (Event.APPROVAL, "An approval is waiting", "approvals are waiting"),
        (Event.ALERT, "Alert", "alerts"),
    ):
        mine = [notice for notice in fresh if notice.kind == event]
        if mine:
            body = lines([f"{notice.title} ({notice.source})" for notice in mine])
            await queue(db, settings, user, event, heading(len(mine), one, many), body)
    for notice in fresh:
        notice.told_at = now()


async def collect_sessions(db: AsyncSession, settings: Settings, user: User) -> None:
    at = now()
    waiting = list(
        await db.scalars(
            select(ClaudeSession)
            .where(
                ClaudeSession.user_id == user.id,
                ClaudeSession.state == State.ATTENTION,
                ClaudeSession.state_since <= at - SESSION_WAITS,
                ClaudeSession.last_seen_at > at - timedelta(minutes=settings.session_stale_minutes),
                or_(ClaudeSession.told_at.is_(None), ClaudeSession.told_at < ClaudeSession.state_since),
            )
            .order_by(ClaudeSession.state_since)
        )
    )
    if waiting:
        title = heading(len(waiting), "Claude needs you", "Claude sessions need you")
        await queue(db, settings, user, Event.SESSION, title, lines([s.project for s in waiting]))
    for session in waiting:
        session.told_at = at


def key_ending(at: datetime) -> ColumnElement[bool]:
    """Ends within a week or has ended. A newer key with the same name and purpose took its place."""
    newer = aliased(AgentKey)
    return and_(
        AgentKey.expires_at <= at + KEY_WARNING,
        ~exists().where(
            newer.user_id == AgentKey.user_id,
            newer.name == AgentKey.name,
            newer.purpose == AgentKey.purpose,
            newer.expires_at > AgentKey.expires_at,
        ),
    )


async def collect_keys(db: AsyncSession, settings: Settings, user: User) -> None:
    """A week before a key ends, and once more when it has. Goes everywhere, whatever was chosen: an
    app whose key ended goes silent, and silence looks like "nothing is waiting"."""
    at = now()
    keys = list(
        await db.scalars(
            select(AgentKey)
            .where(
                AgentKey.user_id == user.id,
                key_ending(at),
                or_(
                    AgentKey.told_at.is_(None),
                    and_(AgentKey.expires_at <= at, AgentKey.told_at < AgentKey.expires_at),
                ),
            )
            .order_by(AgentKey.expires_at)
        )
    )
    if not keys:
        return

    def line(key: AgentKey) -> str:
        ended = "ended" if key.expires_at <= at else "ends"
        return f"{key.name}: {ended} {key.expires_at.astimezone(settings.timezone):%d %b}"

    title = heading(len(keys), "A key needs replacing", "keys need replacing")
    body = lines([line(key) for key in keys]) + "\nMake a new one with the same name."
    await queue(db, settings, user, "key", title, body, "/keys")
    for key in keys:
        key.told_at = at


async def collect_deadlines(db: AsyncSession, settings: Settings, user: User) -> None:
    """In the morning, when something is due that day. Late tasks are listed along with it, and by
    themselves on Mondays only: a daily reminder of the same thing stops being read."""
    local = now().astimezone(settings.timezone)
    today = local.date()
    if local.hour < DAY_STARTS or user.deadlines_told_on == today:
        return
    user.deadlines_told_on = today
    tasks = list(
        await db.scalars(
            select(Task)
            .join(Project, Project.id == Task.project_id)
            .join(OrgMember, OrgMember.org_id == Project.org_id)
            .where(
                OrgMember.user_id == user.id,
                or_(Task.assignee_id.is_(None), Task.assignee_id == user.id),
                Task.due_on <= today,
                Task.done_at.is_(None),
                Project.archived.is_(False),
            )
            .order_by(Task.due_on.desc(), Task.id)
        )
    )
    monday = today.weekday() == 0
    if not tasks or not (monday or any(task.due_on == today for task in tasks)):
        return

    def line(task: Task) -> str:
        due: date | None = task.due_on
        when = "today" if due == today or due is None else f"late since {due:%d %b}"
        return f"#{task.id} {task.title} ({when})"

    title = heading(len(tasks), "A task is due", "tasks are due")
    path = f"/tasks/{tasks[0].id}" if len(tasks) == 1 else "/"
    await queue(db, settings, user, Event.DEADLINE, title, lines([line(task) for task in tasks]), path)


# ---- sending ----
def send_email(settings: Settings, to: str, title: str, body: str, path: str) -> None:
    message = EmailMessage()
    message["From"] = f"Project board <{settings.smtp_user}>"
    message["To"] = to
    message["Subject"] = title
    message["Auto-Submitted"] = "auto-generated"  # so that out-of-office replies stay away
    message.set_content(f"{body}\n\n{settings.public_url}{path}\n")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=SEND_TIMEOUT) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(settings.smtp_user, settings.smtp_password.get_secret_value())
        smtp.send_message(message)


def send_push(settings: Settings, device: PushDevice, message: dict[str, str]) -> None:
    try:
        webpush(
            {"endpoint": device.endpoint, "keys": {"p256dh": device.p256dh, "auth": device.auth}},
            json.dumps(message),
            vapid_private_key=settings.vapid_private_key.get_secret_value(),
            vapid_claims={"sub": settings.public_url},
            ttl=3600,  # seconds the push service keeps it for a phone that is off
            headers={"Urgency": "high"},
            timeout=SEND_TIMEOUT,
        )
    except WebPushException as error:
        if error.response is not None and error.response.status_code in (404, 410):
            raise DeviceGoneError from error
        raise


async def deliver(db: AsyncSession, settings: Settings, delivery: Delivery) -> str:
    """Try once. Returns "" or what went wrong, without addresses or keys."""
    user = await db.get_one(User, delivery.user_id)
    device = await db.get(PushDevice, delivery.device_id) if delivery.device_id else None
    kind = "push" if delivery.device_id else "email"
    problem = ""
    try:
        if device:
            message = {
                "title": delivery.title,
                "body": delivery.body,
                "path": delivery.path,
                "tag": delivery.event,
            }
            await asyncio.to_thread(send_push, settings, device, message)
        elif kind == "email" and user.email:
            await asyncio.to_thread(
                send_email, settings, user.email, delivery.title, delivery.body, delivery.path
            )
    except DeviceGoneError:
        await db.delete(device)  # its waiting messages go with it
        await db.commit()
        log.info("push_device_gone", user_id=user.id)
        return "This browser no longer accepts messages, so it was removed"
    except smtplib.SMTPAuthenticationError:
        problem = "The mail server refused the login"
    except smtplib.SMTPRecipientsRefused:
        problem = "The mail server refused the address"
    except Exception as error:
        # The type only: the text of these errors can hold a push address or an email address.
        problem = f"Sending failed ({type(error).__name__})"

    if not problem:
        log.info("message_sent", channel=kind, message=delivery.event, user_id=user.id)
        await db.delete(delivery)
    else:
        log.warning(
            "message_failed", channel=kind, message=delivery.event, tries=delivery.tries + 1, problem=problem
        )
        if delivery.tries >= len(RETRY_MINUTES):
            await db.delete(delivery)
        else:
            delivery.try_at = now() + timedelta(minutes=RETRY_MINUTES[delivery.tries])
            delivery.tries += 1
    await db.commit()
    return problem


def too_old(delivery: Delivery, at: datetime) -> bool:
    return at - delivery.created_at > TOO_OLD.get(delivery.event, timedelta(days=1))


class Notifier:
    def __init__(self, settings: Settings, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.settings = settings
        self._sessions = sessions

    async def collect(self) -> None:
        async with self._sessions() as db:
            for user in list(await db.scalars(select(User).order_by(User.id))):
                await collect_notices(db, self.settings, user)
                await collect_sessions(db, self.settings, user)
                await collect_keys(db, self.settings, user)
                await collect_deadlines(db, self.settings, user)
            await db.commit()

    async def send_waiting(self) -> None:
        async with self._sessions() as db:
            waiting = list(
                await db.scalars(select(Delivery.id).where(Delivery.try_at <= now()).order_by(Delivery.id))
            )
            for number in waiting:
                delivery = await db.get(Delivery, number)
                if delivery is None:  # its device was just removed
                    continue
                if too_old(delivery, now()):
                    await db.delete(delivery)
                    await db.commit()
                    continue
                await deliver(db, self.settings, delivery)

    async def watch(self) -> None:
        while True:
            try:
                await self.collect()
                await self.send_waiting()
            except Exception:
                log.exception("notify_check_failed")
            await asyncio.sleep(CHECK_EVERY)
