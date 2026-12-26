"""Each person's own notification settings."""

import time
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app import notify
from app.db import Db
from app.models import PushDevice, User
from app.notify import Event, Notifier
from app.schema import OneLine, Out
from app.security import CurrentUser, now

router = APIRouter(prefix="/notify")

MAX_DEVICES = 10
TEST_EVERY = 20  # seconds

Email = Annotated[OneLine, Field(max_length=254, pattern=r"^[^\s@<>,;:\"]+@[^\s@<>,;:\"]+\.[^\s@<>,;:\"]+$")]
Events = Annotated[list[Event], AfterValidator(lambda events: sorted(set(events)))]
Key = Annotated[str, Field(max_length=200, pattern=r"^[A-Za-z0-9_\-]+=*$")]


class DeviceOut(Out):
    id: int
    name: str
    created_at: datetime


class NotifyOut(BaseModel):
    email: str | None
    email_ready: bool  # the server can send email
    email_events: list[Event]
    push_key: str | None  # the browser needs it to subscribe; None: the server can't push
    push_events: list[Event]
    devices: list[DeviceOut]


class NotifyIn(BaseModel):
    email: Email | None
    email_events: Events
    push_events: Events


class DeviceIn(BaseModel):
    endpoint: str = Field(max_length=2000)
    p256dh: Key
    auth: Key
    name: OneLine = Field(min_length=1, max_length=100)


class TestResult(BaseModel):
    to: str
    problem: str  # empty: handed over to the mail server or push service


def notifier(request: Request) -> Notifier:
    found: Notifier = request.app.state.notifier
    return found


async def devices_of(db: Db, user: User) -> list[PushDevice]:
    query = select(PushDevice).where(PushDevice.user_id == user.id).order_by(PushDevice.id)
    return list(await db.scalars(query))


@router.get("")
async def get_notify(user: CurrentUser, db: Db, request: Request) -> NotifyOut:
    settings = notifier(request).settings
    return NotifyOut(
        email=user.email,
        email_ready=settings.email_ready,
        email_events=[Event(event) for event in user.email_events],
        push_key=settings.vapid_public_key if settings.push_ready else None,
        push_events=[Event(event) for event in user.push_events],
        devices=[DeviceOut.model_validate(device) for device in await devices_of(db, user)],
    )


@router.put("", status_code=204)
async def set_notify(body: NotifyIn, user: CurrentUser, db: Db) -> None:
    user.email = body.email
    user.email_events = [str(event) for event in body.email_events]
    user.push_events = [str(event) for event in body.push_events]
    await db.commit()


@router.post("/devices", status_code=204)
async def add_device(body: DeviceIn, user: CurrentUser, db: Db) -> None:
    if not notify.push_host_ok(body.endpoint):
        raise HTTPException(422, "This browser uses a push service the board does not know")
    known = {device.endpoint for device in await devices_of(db, user)}
    if body.endpoint not in known and len(known) >= MAX_DEVICES:
        raise HTTPException(409, f"You already have {MAX_DEVICES} browsers. Remove one first.")
    values = {"user_id": user.id, **body.model_dump()}
    # The same browser again, maybe with someone else signed in now: it belongs to who asked last.
    await db.execute(
        insert(PushDevice)
        .values(**values, created_at=now())
        .on_conflict_do_update(index_elements=["endpoint"], set_=values)
    )
    await db.commit()


@router.delete("/devices/{device_id}", status_code=204)
async def remove_device(device_id: int, user: CurrentUser, db: Db) -> None:
    gone = await db.scalar(
        delete(PushDevice)
        .where(PushDevice.id == device_id, PushDevice.user_id == user.id)
        .returning(PushDevice.id)
    )
    if gone is None:
        raise HTTPException(404, "No such browser")
    await db.commit()


last_test: dict[int, float] = {}  # in memory: the app runs as one process


@router.post("/test")
async def send_test(user: CurrentUser, db: Db, request: Request) -> list[TestResult]:
    if time.monotonic() - last_test.get(user.id, -TEST_EVERY) < TEST_EVERY:
        raise HTTPException(429, f"Wait {TEST_EVERY} seconds between two tests")
    last_test[user.id] = time.monotonic()
    settings = notifier(request).settings
    names = {device.id: device.name for device in await devices_of(db, user)}
    title, body = "Test from the project board", "If you can read this, it works."
    deliveries = await notify.queue(db, settings, user, "test", title, body)
    targets = [names[item.device_id] if item.device_id else "Email" for item in deliveries]
    await db.flush()
    results = []
    for target, delivery in zip(targets, deliveries, strict=True):
        delivery.tries = len(notify.RETRY_MINUTES)  # one try: the answer is on the screen
        results.append(TestResult(to=target, problem=await notify.deliver(db, settings, delivery)))
    return results
