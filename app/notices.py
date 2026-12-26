"""What other systems say is waiting: approvals from other apps, alerts from monitoring.

A sender reports each thing as open or closed under its own `ref`, and may repeat itself: the same
report twice changes nothing. A key made for this can only report; it can't read anything.
"""

import re
from datetime import datetime, timedelta
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Db
from app.lamp import Lamp, notice_open
from app.models import Notice, NoticeKind, User
from app.schema import OneLine, Out, one_line
from app.security import CurrentUser, NoticeKey, now

router = APIRouter()
log = structlog.get_logger()

FORGET_AFTER = timedelta(days=7)  # closed notices are deleted after this
# Alertmanager repeats an open alert at least once a day and never says that a warning is over, so an
# alert it stops mentioning is dropped after this.
ALERT_LASTS = timedelta(hours=36)

LINK = r"^https?://[^\s]+$"
Link = Annotated[str, Field(max_length=500, pattern=LINK)]


class NoticeIn(BaseModel):
    ref: OneLine = Field(min_length=1, max_length=200)
    kind: NoticeKind
    title: OneLine = Field(min_length=1, max_length=300)
    link: Link | None = None
    open: bool = True
    urgent: bool = True  # false: listed on the board, but the lamp stays as it is
    expires_at: AwareDatetime | None = None


async def save(db: AsyncSession, user: User, source: str, notice: NoticeIn) -> None:
    at = now()
    mine = {"user_id": user.id, "source": source, "ref": notice.ref}
    shown = notice.model_dump(include={"kind", "title", "link", "urgent", "expires_at"})
    if notice.open:
        await db.execute(insert(Notice).values(**mine, **shown, opened_at=at).on_conflict_do_nothing())
    row = await db.scalar(select(Notice).filter_by(**mine).with_for_update())
    if row is None:
        return  # closed before we ever heard of it
    if not notice.open:
        row.closed_at = row.closed_at or at
        return
    if row.closed_at or (row.expires_at and row.expires_at <= at):  # it came back
        row.opened_at, row.closed_at, row.dismissed_at, row.told_at = at, None, None, None
    for name, value in shown.items():
        setattr(row, name, value)


async def finish(db: AsyncSession, user: User, request: Request) -> None:
    old = now() - FORGET_AFTER
    await db.execute(delete(Notice).where(or_(Notice.closed_at < old, Notice.expires_at < old)))
    await db.commit()
    if user.is_admin:
        lamp: Lamp = request.app.state.lamp
        await lamp.refresh(event=True)


@router.put("/notices", status_code=204)
async def report_notice(body: NoticeIn, key: NoticeKey, db: Db, request: Request) -> None:
    await save(db, key.user, key.name, body)
    await finish(db, key.user, request)


# ---- Alertmanager's webhook (only the fields used here) ----
class Alert(BaseModel):
    status: Literal["firing", "resolved"]
    fingerprint: OneLine = Field(min_length=1, max_length=100)
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}


class Alerts(BaseModel):
    alerts: list[Alert] = Field(max_length=500)
    externalURL: str = ""  # Alertmanager's own name for it


@router.post("/alertmanager", status_code=204)
async def alertmanager(body: Alerts, key: NoticeKey, db: Db, request: Request) -> None:
    # A strange value in one field must not lose the alerts: leave the link out, or name it "Alert".
    link = body.externalURL if len(body.externalURL) <= 500 and re.fullmatch(LINK, body.externalURL) else None
    # In a fixed order, so that two reports at once can't block each other.
    for alert in sorted(body.alerts, key=lambda alert: alert.fingerprint):
        name = one_line(alert.labels.get("alertname", "")) or "Alert"
        text = one_line(alert.annotations.get("summary") or alert.labels.get("instance", ""))
        await save(
            db,
            key.user,
            key.name,
            NoticeIn(
                ref=alert.fingerprint,
                kind=NoticeKind.ALERT,
                title=f"{name}: {text}"[:300] if text else name[:300],
                link=link,
                open=alert.status == "firing",
                # Like the alert rules themselves: only a warning is not worth interrupting for.
                urgent=alert.labels.get("severity") != "warning",
                expires_at=now() + ALERT_LASTS,
            ),
        )
    await finish(db, key.user, request)


# ---- on the board ----
class NoticeOut(Out):
    id: int
    source: str
    kind: NoticeKind
    title: str
    link: str | None
    urgent: bool
    opened_at: datetime


@router.get("/notices")
async def list_notices(user: CurrentUser, db: Db) -> list[NoticeOut]:
    """Your own open notices, urgent ones first, then the oldest."""
    rows = await db.scalars(
        select(Notice)
        .where(Notice.user_id == user.id, notice_open(now()))
        .order_by(Notice.urgent.desc(), Notice.opened_at, Notice.id)
    )
    return [NoticeOut.model_validate(row) for row in rows]


@router.post("/notices/{notice_id}/dismiss", status_code=204)
async def dismiss(notice_id: int, user: CurrentUser, db: Db, request: Request) -> None:
    """Hide it here. It changes nothing in the system that sent it, and it returns if it happens again."""
    found = await db.scalar(
        update(Notice)
        .where(Notice.id == notice_id, Notice.user_id == user.id)
        .values(dismissed_at=now())
        .returning(Notice.id)
    )
    if found is None:
        raise HTTPException(404, "No such notice")
    await finish(db, user, request)
