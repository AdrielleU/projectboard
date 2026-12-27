"""The Govee lamp. This is the only place that talks to it, so one switch covers everything.

The most urgent thing wins, so one session's "working" can't hide another session's "needs you", or
an alert. The order is the order of `Light`.

It speaks Govee's LAN Control: JSON over UDP to port 4003. The lamp
never answers a command, so "sent" does not prove that it changed.
"""

import asyncio
import json
import socket
from datetime import datetime, timedelta
from enum import StrEnum
from ipaddress import IPv4Address
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import ClaudeSession, LampSwitch, Notice, OrgMember, Project, Task, User
from app.security import now

log = structlog.get_logger()

CONTROL_PORT = 4003
COMMAND_GAP = 0.05  # seconds between two packets, so they arrive in order
CHECK_EVERY = 15  # seconds

DAY_STARTS = 8  # hour; before it, a deadline lights the lamp only when something else happens


class Light(StrEnum):
    """What the lamp can show, the most urgent first."""

    ALERT = "alert"
    ATTENTION = "attention"
    APPROVAL = "approval"
    WORKING = "working"
    DONE = "done"
    DEADLINE = "deadline"  # last before idle: it lasts all day and must not hide the sessions
    IDLE = "idle"


COLORS: dict[Light, tuple[int, int, int]] = {
    Light.ALERT: (0xFF, 0x00, 0x00),
    Light.ATTENTION: (0xFF, 0xC8, 0x00),
    Light.APPROVAL: (0xA0, 0x00, 0xFF),
    Light.WORKING: (0xFF, 0x4A, 0x00),
    Light.DONE: (0x00, 0xE5, 0xFF),
    Light.DEADLINE: (0xFF, 0x00, 0x90),
    Light.IDLE: (0xB0, 0xF0, 0xFF),
}


def most_urgent(found: set[str]) -> Light:
    return next((light for light in Light if light in found), Light.IDLE)


def packets(state: Light) -> list[bytes]:
    r, g, b = COLORS[state]
    commands: list[tuple[str, dict[str, object]]] = [
        ("turn", {"value": 1}),
        ("colorwc", {"color": {"r": r, "g": g, "b": b}, "colorTemInKelvin": 0}),
    ]
    return [
        json.dumps({"msg": {"cmd": name, "data": data}}, separators=(",", ":")).encode()
        for name, data in commands
    ]


def notice_open(at: datetime) -> ColumnElement[bool]:
    return and_(
        Notice.closed_at.is_(None),
        Notice.dismissed_at.is_(None),
        or_(Notice.expires_at.is_(None), Notice.expires_at > at),
    )


async def switch_on(db: AsyncSession) -> bool:
    switch = await db.get(LampSwitch, 1)
    return switch is None or switch.enabled


class Lamp:
    def __init__(
        self,
        ip: IPv4Address | None,
        sessions: async_sessionmaker[AsyncSession],
        stale_minutes: int,
        timezone: ZoneInfo,
        port: int = CONTROL_PORT,
    ) -> None:
        self.ip = ip
        self.port = port
        self.shown: Light | None = None  # the last state sent since the switch was turned on
        self._sessions = sessions
        self._stale = timedelta(minutes=stale_minutes)
        self._timezone = timezone
        self._lock = asyncio.Lock()

    async def target(self, db: AsyncSession) -> Light:
        """Only what belongs to admins counts."""
        at = now()
        found: set[str] = set(
            await db.scalars(
                select(ClaudeSession.state)
                .join(User, User.id == ClaudeSession.user_id)
                .where(User.is_admin, ClaudeSession.last_seen_at > at - self._stale)
            )
        )
        found.update(
            await db.scalars(
                select(Notice.kind)
                .join(User, User.id == Notice.user_id)
                .where(User.is_admin, Notice.urgent, notice_open(at))
            )
        )
        # Due today only: a task that has been late for weeks would keep the lamp on for weeks.
        due_today = (
            select(Task.id)
            .join(Project, Project.id == Task.project_id)
            .join(OrgMember, OrgMember.org_id == Project.org_id)
            .join(User, User.id == OrgMember.user_id)
            .where(
                User.is_admin,
                or_(Task.assignee_id.is_(None), Task.assignee_id == User.id),
                Task.due_on == at.astimezone(self._timezone).date(),
                Task.done_at.is_(None),
                Project.archived.is_(False),
            )
        )
        if await db.scalar(select(due_today.exists())):
            found.add(Light.DEADLINE)
        return most_urgent(found)

    def leave_alone(self, state: Light) -> bool:
        """A timed check must not light a lamp someone switched off for the night, just because an old
        session went stale or a new day began."""
        if state not in (Light.IDLE, Light.DEADLINE):
            return False
        daytime = now().astimezone(self._timezone).hour >= DAY_STARTS
        return not (daytime and Light.DEADLINE in (state, self.shown))

    async def refresh(self, *, event: bool) -> None:
        """Show the current state if it changed. `event`: something just happened, not a timed check."""
        async with self._lock:
            async with self._sessions() as db:
                if not await switch_on(db):
                    self.shown = None
                    return
                state = await self.target(db)
            if self.ip is None or state == self.shown:
                return
            if not event and self.leave_alone(state):
                return
            try:
                await self._send(state)
            except OSError as error:
                log.warning("lamp_send_failed", state=state, error=str(error))
                return
            self.shown = state
            log.info("lamp_sent", state=state)

    async def _send(self, state: Light) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            for number, packet in enumerate(packets(state)):
                if number:
                    await asyncio.sleep(COMMAND_GAP)
                sock.sendto(packet, (str(self.ip), self.port))

    async def watch(self) -> None:
        while True:
            await asyncio.sleep(CHECK_EVERY)
            try:
                await self.refresh(event=False)
            except Exception:
                log.exception("lamp_check_failed")
