"""Claude asks to change an organization, and its person approves it with a code."""

import asyncio
import time
from typing import Any

import pyotp
import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, text

from app import mfa
from app.db import engine, sessionmaker
from app.main import app
from app.mcp_api import running
from app.models import User
from tests.conftest import NewClient, SignIn
from tests.test_boards import ok, project, task
from tests.test_mcp import Claude, key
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


async def approve(client: AsyncClient, ids: list[int], with_code: str) -> Response:
    return await client.post("/api/approvals/approve", json={"ids": ids, "code": with_code})


async def names(client: AsyncClient) -> list[str]:
    return [o["name"] for o in await ok(client.get("/api/orgs"))]


async def test_one_code_approves_what_was_on_screen(sign_in: SignIn, new_client: NewClient) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme, small, empty = [await make(ada, name) for name in ("Acme", "Small", "Empty")]
    await join(ada, bob, small)
    await task(ada, await project(ada), "x")
    async with running(app):
        claude = Claude(new_client(), await key(ada))
        assert {o["id"] for o in (await claude.use("list_projects"))["orgs"]} == {acme, small, empty}
        await claude.use("ask_org_change", org_id=acme, change="rename", new_name=" Big ")
        asked = await claude.use("ask_org_change", org_id=small, change="move", into_org_id=acme)
        for _ in range(2):  # asking again is not a second request
            await claude.use("ask_org_change", org_id=empty, change="delete")
    texts = [r["text"] for r in await waiting(ada)]
    assert texts == [
        "Rename Acme to Big",
        "Move everything in Small (0 projects and 0 tasks) into Acme. Small is gone afterwards."
        " 1 person loses access to it.",
        "Delete Empty with everything in it: 0 projects and 0 tasks. Nothing brings it back.",
    ]
    assert asked["waits_for_approval"] == texts[1]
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


async def test_all_or_nothing(sign_in: SignIn, new_client: NewClient) -> None:
    ada = await sign_in()
    acme, small = await make(ada), await make(ada, "Small")
    async with running(app):
        claude = Claude(new_client(), await key(ada))
        await claude.use("ask_org_change", org_id=acme, change="rename", new_name="Big")
        await claude.use("ask_org_change", org_id=small, change="delete")
        await claude.use("ask_org_change", org_id=small, change="move", into_org_id=acme)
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
    acme, own = await make(ada), await make(bob, "Own")
    await join(ada, bob, acme)
    async with running(app):
        claude = Claude(new_client(), await key(bob))
        for change, more in (("rename", {"new_name": "x"}), ("delete", {})):
            await claude.refused("ask_org_change", "", org_id=acme, change=change, **more)
        await claude.refused("ask_org_change", "", org_id=own, change="move", into_org_id=acme)
        await claude.refused("ask_org_change", "another one", org_id=own, change="move", into_org_id=own)
        await claude.refused("ask_org_change", "another one", org_id=own, change="move")
        await claude.refused("ask_org_change", "name", org_id=own, change="rename", new_name=" ")
        for n in range(10):
            await claude.use("ask_org_change", org_id=own, change="rename", new_name=f"n{n}")
        await claude.refused("ask_org_change", "waiting already", org_id=own, change="delete")
    assert len(await waiting(bob)) == 10 and await waiting(ada) == []


async def test_requests_end(sign_in: SignIn, new_client: NewClient) -> None:
    """After a day, and when the person is no longer an admin."""
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme = await make(ada)
    await join(ada, bob, acme, "admin")
    async with running(app):
        claude = Claude(new_client(), await key(bob))
        await claude.use("ask_org_change", org_id=acme, change="delete")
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
        await claude.use("ask_org_change", org_id=acme, change="delete")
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
