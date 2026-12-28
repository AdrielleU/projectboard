"""Claude asks to change an organization, and its person approves it with a code."""

import asyncio
import time
from typing import Any

import pyotp
import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, text

from app import mfa
from app.config import get_settings
from app.db import engine, sessionmaker
from app.models import User
from tests.conftest import NewClient, SignIn
from tests.test_boards import ok, project, task
from tests.test_mcp import key
from tests.test_orgs import join, make


async def code(username: str = "ada") -> str:
    """A fresh one: forgets that the current one was used."""
    async with sessionmaker()() as db:
        user = (await db.scalars(select(User).where(User.username == username))).one()
        user.totp_step = None
        await db.commit()
        return pyotp.TOTP(mfa.plain(user.totp_secret or "")).at(int(time.time()))


async def waiting(client: AsyncClient) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = await ok(client.get("/api/approvals"))
    return found


class Claude:
    """Someone's key, used as hooks/board.py does."""

    def __init__(self, client: AsyncClient, key: str) -> None:
        self.client, self.headers = client, {"Authorization": f"Bearer {key}"}

    async def send(self, change: str, org: str, **more: str) -> Response:
        body = {"change": change, "org": org} | more
        return await self.client.post("/api/approvals", json=body, headers=self.headers)

    async def ask(self, change: str, org: str, **more: str) -> str:
        return str((await ok(self.send(change, org, **more)))["text"])


async def approve(client: AsyncClient, ids: list[int], with_code: str) -> Response:
    return await client.post("/api/approvals/approve", json={"ids": ids, "code": with_code})


async def names(client: AsyncClient) -> list[str]:
    return [o["name"] for o in await ok(client.get("/api/orgs"))]


async def test_one_code_approves_what_was_on_screen(sign_in: SignIn, new_client: NewClient) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    _, small, _ = [await make(ada, name) for name in ("Acme", "Small", "Empty")]
    await join(ada, bob, small)
    await task(ada, await project(ada), "x")
    claude = Claude(new_client(), await key(ada))
    await claude.ask("rename", "Acme", new_name=" Big ")
    asked = await claude.ask("move", "Small", into="Acme")
    for _ in range(2):  # asking again is not a second request
        await claude.ask("delete", "Empty")
    texts = [r["text"] for r in await waiting(ada)]
    assert texts == [
        "Rename Acme to Big",
        "Move everything in Small (0 projects and 0 tasks) into Acme. Small is gone afterwards."
        " 1 person loses access to it.",
        "Delete Empty with everything in it: 0 projects and 0 tasks. Nothing brings it back.",
    ]
    assert asked == texts[1]
    assert await names(ada) == ["Acme", "Empty", "Small"]  # asking did nothing

    ids = [r["id"] for r in await waiting(ada)]
    assert await waiting(bob) == []
    assert (await approve(bob, ids, await code("bob"))).status_code == 409
    assert (await bob.delete(f"/api/approvals/{ids[0]}")).status_code == 404
    assert (await approve(ada, ids, "000000x")).status_code == 422
    assert len(await names(ada)) == 3

    right = await code()
    assert (await approve(ada, ids, right)).status_code == 204
    assert await names(ada) == ["Big"] and await waiting(ada) == []
    assert (await approve(ada, ids, right)).status_code == 422  # used up


async def test_a_key_asks_and_looks_and_nothing_more(sign_in: SignIn, new_client: NewClient) -> None:
    ada = await sign_in()
    await make(ada)
    claude = Claude(new_client(), await key(ada))
    await claude.ask("delete", "Acme")
    seen = (await ok(claude.client.get("/api/approvals", headers=claude.headers)))[0]
    assert seen == (await waiting(ada))[0]
    body = {"ids": [seen["id"]], "code": await code()}
    for method, path in (("POST", "/api/approvals/approve"), ("DELETE", f"/api/approvals/{seen['id']}")):
        answer = await claude.client.request(method, path, json=body, headers=claude.headers)
        assert answer.status_code == 401  # not even with the right code
    for wrong in ("pb_wrong", await key(ada, "sessions"), await key(ada, "notices")):
        assert (await Claude(new_client(), wrong).send("delete", "Acme")).status_code == 401
    assert (await Claude(ada, "").send("delete", "Acme")).status_code == 401  # a login is not a key
    assert await names(ada) == ["Acme"]


async def test_all_or_nothing(sign_in: SignIn, new_client: NewClient) -> None:
    ada = await sign_in()
    await make(ada)
    await make(ada, "Small")
    claude = Claude(new_client(), await key(ada))
    await claude.ask("rename", "Acme", new_name="Big")
    await claude.ask("delete", "Small")
    await claude.ask("move", "Small", into="Acme")
    ids = [r["id"] for r in await waiting(ada)]
    used = await code()
    assert (await approve(ada, ids, used)).status_code == 404  # it can't be moved once it is deleted
    assert await names(ada) == ["Acme", "Small"] and len(await waiting(ada)) == 3
    assert (await approve(ada, ids[:1], used)).status_code == 422  # the code is used up all the same

    await ok(ada.delete(f"/api/approvals/{ids[1]}"))
    assert (await approve(ada, ids, await code())).status_code == 409  # not what is there now
    answers = await asyncio.gather(*(approve(ada, [ids[0], ids[2]], c) for c in [await code()] * 2))
    assert sorted(a.status_code for a in answers) == [204, 422]
    assert await names(ada) == ["Big"]


async def test_who_may_ask(sign_in: SignIn, new_client: NewClient) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme = await make(ada)
    for name in ("Own", "Twin", "Twin"):
        await make(bob, name)
    await make(ada, "Hers")
    await join(ada, bob, acme)
    claude = Claude(new_client(), await key(bob))
    for expected, change, org, more in (
        (403, "rename", "Acme", {"new_name": "x"}),
        (403, "delete", "Acme", {}),
        (403, "move", "Own", {"into": "Acme"}),
        (404, "delete", "Hers", {}),
        (404, "move", "Own", {"into": "Hers"}),
        (409, "delete", "Twin", {}),
        (422, "move", "Own", {"into": "Own"}),
        (422, "move", "Own", {}),
        (422, "rename", "Own", {"new_name": " "}),
        (422, "sell", "Own", {}),
    ):
        assert (await claude.send(change, org, **more)).status_code == expected, (change, org, more)
    for n in range(10):
        await claude.ask("rename", "Own", new_name=f"n{n}")
    assert (await claude.send("delete", "Own")).status_code == 409
    assert len(await waiting(bob)) == 10 and await waiting(ada) == []


async def test_requests_end(sign_in: SignIn, new_client: NewClient) -> None:
    """After a day, and when the person is no longer an admin."""
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme = await make(ada)
    await join(ada, bob, acme, "admin")
    claude = Claude(new_client(), await key(bob))
    await claude.ask("delete", "Acme")
    [request] = await waiting(bob)
    await ok(ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "write"}))
    assert await waiting(bob) == []
    assert (await approve(bob, [request["id"]], await code("bob"))).status_code == 403
    await ok(ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "admin"}))
    assert len(await waiting(bob)) == 1
    async with engine().begin() as db:
        await db.execute(text("UPDATE org_requests SET expires_at = now()"))
    assert await waiting(bob) == []
    assert (await approve(bob, [request["id"]], await code("bob"))).status_code == 409
    await claude.ask("delete", "Acme")
    assert len(await waiting(bob)) == 1
    assert await names(ada) == ["Acme"]


async def test_guessing_the_code_is_stopped(sign_in: SignIn) -> None:
    ada = await sign_in()
    for _ in range(5):
        assert (await approve(ada, [1], "wrong")).status_code == 422
    assert (await approve(ada, [1], await code())).status_code == 429


@pytest.mark.parametrize("ids", [[], list(range(11))])
async def test_odd_lists_are_refused(sign_in: SignIn, ids: list[int]) -> None:
    assert (await approve(await sign_in(), ids, "123456")).status_code == 422


async def test_the_status_page_can_be_asked_for(
    sign_in: SignIn, new_client: NewClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada = await sign_in()
    for name in ("Acme", "Other"):
        await make(ada, name)
    claude = Claude(new_client(), await key(ada))
    assert (await claude.send("status", "Acme", address="acme")).status_code == 409  # off on this server
    monkeypatch.setattr(get_settings(), "status_page", True)
    assert (await claude.send("status", "Acme", address="No Good")).status_code == 422

    async def go(org: str, address: str) -> int:
        await claude.ask("status", org, address=address)
        return (await approve(ada, [(await waiting(ada))[-1]["id"]], await code())).status_code

    assert "at /status/acme. Without a login" in await claude.ask("status", "Acme", address="acme")
    assert (await new_client().get("/api/status/acme")).status_code == 404
    assert await go("Acme", "acme") == 204
    assert (await ok(new_client().get("/api/status/acme")))["org"] == "Acme"
    assert await go("Other", "acme") == 409  # taken
    assert await go("Acme", "") == 204
    assert (await new_client().get("/api/status/acme")).status_code == 404
