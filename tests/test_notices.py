import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app import lamp as lamp_module
from app.cli import set_member
from app.db import engine
from app.main import app
from tests.conftest import FakeLamp, SignIn, report

RED, YELLOW, PURPLE, ORANGE, CYAN, PINK, ICE = (
    "ff0000",
    "ffc800",
    "a000ff",
    "ff4a00",
    "00e5ff",
    "ff0090",
    "b0f0ff",
)
Headers = dict[str, str]


async def notice_key(owner: AsyncClient, name: str = "billing") -> Headers:
    created = await owner.post("/api/keys", json={"name": name, "purpose": "notices"})
    assert created.json()["purpose"] == "notices"
    return {"Authorization": f"Bearer {created.json()['key']}"}


async def send(client: AsyncClient, headers: Headers, **change: Any) -> None:
    body = {"ref": "deploy-1", "kind": "approval", "title": "Deploy 3.44.0?"} | change
    response = await client.put("/api/notices", json=body, headers=headers)
    assert response.status_code == 204, response.text


async def titles(client: AsyncClient) -> list[str]:
    return [notice["title"] for notice in (await client.get("/api/notices")).json()]


async def sql(statement: str) -> None:
    async with engine().begin() as db:
        await db.execute(text(statement))


async def test_an_approval_opens_changes_and_closes(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada = await sign_in()
    key = await notice_key(ada)
    await send(ada, key, link="https://tm.example/approvals/1")
    [notice] = (await ada.get("/api/notices")).json()
    assert (notice["source"], notice["link"]) == ("billing", "https://tm.example/approvals/1")
    await send(ada, key, title="Deploy 3.44.1?")
    [changed] = (await ada.get("/api/notices")).json()
    assert (changed["title"], changed["opened_at"]) == ("Deploy 3.44.1?", notice["opened_at"])
    assert fake_lamp.colors() == [PURPLE]
    await send(ada, key, open=False)
    await send(ada, key, open=False, ref="never-seen")
    assert await titles(ada) == []
    assert fake_lamp.colors() == [ICE]


async def test_a_new_key_with_the_same_name_carries_on(sign_in: SignIn) -> None:
    ada = await sign_in()
    await send(ada, await notice_key(ada))
    await send(ada, await notice_key(ada, "shop"), open=False)  # another app's "deploy-1"
    assert len(await titles(ada)) == 1
    await send(ada, await notice_key(ada), open=False)
    assert await titles(ada) == []


async def test_dismissed_until_it_happens_again(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    key = await notice_key(ada)
    await send(ada, key)
    [notice] = (await ada.get("/api/notices")).json()
    assert (await bob.post(f"/api/notices/{notice['id']}/dismiss")).status_code == 404
    assert (await ada.post(f"/api/notices/{notice['id']}/dismiss")).status_code == 204
    await send(ada, key)  # the app only repeats itself
    assert await titles(ada) == []
    assert fake_lamp.colors() == [PURPLE, ICE]
    await send(ada, key, open=False)
    await send(ada, key)
    assert len(await titles(ada)) == 1


async def test_it_expires_by_itself(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada = await sign_in()
    key = await notice_key(ada)
    await send(ada, key, expires_at=(datetime.now(UTC) + timedelta(minutes=5)).isoformat())
    assert len(await titles(ada)) == 1
    await sql("UPDATE notices SET expires_at = now() - interval '1 second'")
    assert await titles(ada) == []
    await send(ada, key)
    assert len(await titles(ada)) == 1
    await sql("UPDATE notices SET closed_at = now() - interval '8 days'")
    await send(ada, key, ref="other")
    async with engine().begin() as db:
        assert await db.scalar(text("SELECT count(*) FROM notices")) == 1  # the old one is gone


async def test_a_key_does_one_thing(sign_in: SignIn, new_client: Any) -> None:
    ada = await sign_in()
    notices = await notice_key(ada)
    sessions = {"Authorization": f"Bearer {(await ada.post('/api/keys', json={'name': 'pc'})).json()['key']}"}
    outside = new_client()
    body = {"ref": "r", "kind": "alert", "title": "t"}
    assert (await outside.put("/api/notices", json=body)).status_code == 401
    assert (await outside.put("/api/notices", json=body, headers=sessions)).status_code == 401
    assert (await outside.post("/api/alertmanager", json={"alerts": []}, headers=sessions)).status_code == 401
    event = {"session_id": "s", "state": "idle", "project": "p", "host": "h"}
    assert (await outside.post("/api/session-events", json=event, headers=notices)).status_code == 401
    for path in ("notices", "orgs", "keys", "sessions"):
        assert (await outside.get(f"/api/{path}", headers=notices)).status_code == 401


@pytest.mark.parametrize(
    "bad",
    [
        {"link": "javascript:alert(1)"},
        {"title": "  "},
        {"ref": ""},
        {"kind": "party"},
        {"expires_at": "2026-12-25T10:00:00"},
    ],
)
async def test_bad_notices_are_refused(sign_in: SignIn, bad: dict[str, str]) -> None:
    ada = await sign_in()
    body = {"ref": "r", "kind": "alert", "title": "t"} | bad
    response = await ada.put("/api/notices", json=body, headers=await notice_key(ada))
    assert response.status_code == 422


def alerts(*items: tuple[str, str, str]) -> dict[str, Any]:
    """In the shape of Alertmanager's webhook, version 4."""
    return {
        "version": "4",
        "groupKey": '{}:{alertname="X"}',
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "board",
        "externalURL": "https://alerts.example",
        "alerts": [
            {
                "status": status,
                "labels": {"alertname": name, "instance": "nas", "severity": severity},
                "annotations": {"summary": "nas does not answer"},
                "startsAt": "2026-12-25T10:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "",
                "fingerprint": name,
            }
            for name, severity, status in items
        ],
    }


async def test_alertmanager(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada = await sign_in()
    key = await notice_key(ada, "monitoring")

    async def post(*items: tuple[str, str, str]) -> None:
        response = await ada.post("/api/alertmanager", json=alerts(*items), headers=key)
        assert response.status_code == 204, response.text

    await post(("DiskLow", "warning", "firing"))
    assert await titles(ada) == ["DiskLow: nas does not answer"]
    assert fake_lamp.colors() == [ICE]  # a warning is listed, but it does not take over the lamp
    await post(("InstanceDown", "critical", "firing"), ("DiskLow", "warning", "firing"))
    assert await titles(ada) == ["InstanceDown: nas does not answer", "DiskLow: nas does not answer"]
    await report(ada, "attention")
    assert fake_lamp.colors() == [RED]
    await post(("InstanceDown", "critical", "resolved"))
    assert await titles(ada) == ["DiskLow: nas does not answer"]
    assert fake_lamp.colors() == [YELLOW]


async def test_other_peoples_notices_never_light_the_lamp(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await send(bob, await notice_key(bob))
    await app.state.lamp.refresh(event=False)
    assert (await titles(ada), len(await titles(bob))) == ([], 1)
    assert fake_lamp.colors() == []


async def test_a_deadline_today_shows_when_nothing_else_does(
    sign_in: SignIn, fake_lamp: FakeLamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada = await sign_in()
    assert await set_member("Acme", "ada", "admin") == ""
    org = (await ada.get("/api/orgs")).json()[0]["id"]
    project = (await ada.post(f"/api/orgs/{org}/projects", json={"name": "Web"})).json()["id"]
    clock = datetime(2027, 1, 5, 7, 59, tzinfo=UTC)
    monkeypatch.setattr(lamp_module, "now", lambda: clock)

    async def add(title: str, due_on: str) -> int:
        task: int = (await ada.post(f"/api/projects/{project}/tasks", json={"title": title})).json()["id"]
        assert (await ada.patch(f"/api/tasks/{task}", json={"due_on": due_on})).status_code == 204
        return task

    await add("Late", "2027-01-04")
    await app.state.lamp.refresh(event=True)
    assert fake_lamp.colors() == [ICE]  # late is not today

    task = await add("Today", "2027-01-05")
    await app.state.lamp.refresh(event=False)
    assert fake_lamp.colors() == []  # too early to light it by itself
    clock = datetime(2027, 1, 5, 8, 0, tzinfo=UTC)
    await app.state.lamp.refresh(event=False)
    assert fake_lamp.colors() == [PINK]

    assert (await ada.delete(f"/api/tasks/{task}")).status_code == 204
    await app.state.lamp.refresh(event=False)
    assert fake_lamp.colors() == [ICE]


def test_the_database_matches_the_models() -> None:
    done = subprocess.run([sys.executable, "-m", "alembic", "check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


async def test_strange_alerts_are_not_lost(sign_in: SignIn) -> None:
    ada = await sign_in()
    headers = await notice_key(ada, "monitoring")
    alert = {"status": "firing", "labels": {"alertname": " "}, "annotations": {"summary": "\n"}}
    for number, address in enumerate(("not an address", "https://a b", "https://a/" + "x" * 600, "")):
        body = {"alerts": [alert | {"fingerprint": f"f{number}"}], "externalURL": address}
        assert (await ada.post("/api/alertmanager", json=body, headers=headers)).status_code == 204, address
    shown = (await ada.get("/api/notices")).json()
    assert [(notice["title"], notice["link"]) for notice in shown] == [("Alert", None)] * 4
