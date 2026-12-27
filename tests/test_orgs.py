import asyncio
from typing import Any

import pyotp
import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.cli import set_member
from app.db import engine
from tests.conftest import PASSWORD, NewClient, SignIn
from tests.test_boards import ok, project, task


async def make(client: AsyncClient, name: str = "Acme") -> int:
    return int((await ok(client.post("/api/orgs", json={"name": name})))["id"])


async def invite(client: AsyncClient, org_id: int, role: str = "write") -> dict[str, Any]:
    made: dict[str, Any] = await ok(client.post(f"/api/orgs/{org_id}/invites", json={"role": role}))
    return made


async def join(admin: AsyncClient, person: AsyncClient, org_id: int, role: str = "write") -> None:
    token = (await invite(admin, org_id, role))["token"]
    assert await ok(person.post("/api/invites/accept", json={"token": token})) == {"id": org_id}


async def people(client: AsyncClient, org_id: int) -> dict[str, str]:
    return {m["username"]: m["role"] for m in (await ok(client.get(f"/api/orgs/{org_id}")))["members"]}


async def test_anyone_makes_an_org_and_runs_it(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    own = await make(bob, " Bob's\n")
    assert [(o["name"], o["role"]) for o in await ok(bob.get("/api/orgs"))] == [("Bob's", "admin")]
    # The server's admin has no way in, and the same name is free: it must not give the other one away.
    assert (await ada.get(f"/api/orgs/{own}")).status_code == 404
    assert await make(ada, "Bob's") != own
    assert (await ok(bob.patch(f"/api/orgs/{own}", json={"name": "Bobs"}))) is None
    assert (await ok(bob.get(f"/api/orgs/{own}")))["name"] == "Bobs"
    assert (await bob.post("/api/orgs", json={"name": " "})).status_code == 422


async def test_an_invite_works_once(sign_in: SignIn, new_client: NewClient) -> None:
    ada, bob, eve = await sign_in(), await sign_in("bob", admin=False), await sign_in("eve", admin=False)
    acme = await make(ada)
    made = await invite(ada, acme, "read")
    link = {"token": made["token"]}
    look = await ok(new_client().post("/api/invites/look", json=link))
    assert look == {"org": "Acme", "role": "read", "invited_by": "Ada"}
    shown = (await ok(ada.get(f"/api/orgs/{acme}")))["invites"]
    assert [i["id"] for i in shown] == [made["id"]] and "token" not in shown[0]

    assert (await new_client().post("/api/invites/accept", json=link)).status_code == 401
    assert (await ada.post("/api/invites/accept", json=link)).status_code == 409  # she keeps her role
    answers = await asyncio.gather(*(who.post("/api/invites/accept", json=link) for who in (bob, eve)))
    assert sorted(a.status_code for a in answers) == [200, 404]
    assert sorted((await people(ada, acme)).values()) == ["admin", "read"]
    assert (await ok(ada.get(f"/api/orgs/{acme}")))["invites"] == []


async def test_old_and_withdrawn_invites(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme, other = await make(ada), await make(bob, "Other")
    first, second = await invite(ada, acme), await invite(ada, acme)
    # An invite is taken back through its own organization only.
    assert (await bob.delete(f"/api/orgs/{other}/invites/{first['id']}")).status_code == 404
    await ok(ada.delete(f"/api/orgs/{acme}/invites/{first['id']}"))
    async with engine().begin() as db:
        await db.execute(text("UPDATE invites SET expires_at = now()"))
    for token in (first["token"], second["token"], "nonsense"):
        for path in ("look", "accept"):
            answer = await bob.post(f"/api/invites/{path}", json={"token": token})
            assert answer.status_code == 404
    assert (await ok(ada.get(f"/api/orgs/{acme}")))["invites"] == []


async def test_signing_up(sign_in: SignIn, new_client: NewClient) -> None:
    ada, cleo = await sign_in(), new_client()
    acme = await make(ada)
    token = (await invite(ada, acme))["token"]
    form = {"token": token, "username": "Cleo", "name": "Cleo", "password": PASSWORD}
    for wrong, status in (
        ({"token": "nonsense"}, 404),
        ({"username": "ada"}, 409),
        ({"username": "a b"}, 422),
        ({"password": "short"}, 422),
        ({"name": ""}, 422),
    ):
        answer = await cleo.post("/api/invites/sign-up", json=form | wrong)
        assert answer.status_code == status, wrong
    await ok(cleo.post("/api/invites/sign-up", json=form))
    assert (await new_client().post("/api/invites/sign-up", json=form)).status_code == 404  # used

    # In only after the second step, and then as an ordinary person in that one organization.
    assert (await cleo.get("/api/orgs")).status_code == 403
    key = (await ok(cleo.post("/api/mfa/setup")))["key"]
    await ok(cleo.post("/api/mfa/confirm", json={"code": pyotp.TOTP(key).now()}))
    assert (await ok(cleo.get("/api/me")))["is_admin"] is False
    assert [(o["name"], o["role"]) for o in await ok(cleo.get("/api/orgs"))] == [("Acme", "write")]


async def test_changing_roles(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme = await make(ada)
    await join(ada, bob, acme)
    for request in (
        ada.patch(f"/api/orgs/{acme}/members/ada", json={"role": "write"}),
        ada.delete(f"/api/orgs/{acme}/members/ada"),
    ):
        assert (await request).status_code == 409  # the only admin stays
    assert (await ada.patch(f"/api/orgs/{acme}/members/nobody", json={"role": "read"})).status_code == 404

    await ok(ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "admin"}))
    bobs = (await invite(bob, acme))["token"]
    # Both step down at the same moment: one of them has to stay.
    answers = await asyncio.gather(
        ada.patch(f"/api/orgs/{acme}/members/ada", json={"role": "read"}),
        bob.patch(f"/api/orgs/{acme}/members/bob", json={"role": "read"}),
    )
    assert sorted(a.status_code for a in answers) == [204, 409]
    assert sorted((await people(ada, acme)).values()) == ["admin", "read"]
    admin, other = (ada, "bob") if answers[1].status_code == 204 else (bob, "ada")
    await ok(admin.patch(f"/api/orgs/{acme}/members/{other}", json={"role": "admin"}))
    await ok(ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "write"}))
    # Whoever is no longer an admin can't let people in with an old link.
    assert (await ada.post("/api/invites/look", json={"token": bobs})).status_code == 404


async def test_an_invite_used_while_its_maker_steps_down(sign_in: SignIn) -> None:
    ada, bob, eve = await sign_in(), await sign_in("bob", admin=False), await sign_in("eve", admin=False)
    acme = await make(ada)
    await join(ada, bob, acme, "admin")
    for _ in range(10):
        token = (await invite(bob, acme))["token"]
        used, changed = await asyncio.gather(
            eve.post("/api/invites/accept", json={"token": token}),
            ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "write"}),
        )
        assert used.status_code in (200, 404) and changed.status_code == 204
        assert ("eve" in await people(ada, acme)) == (used.status_code == 200)
        if used.status_code == 200:
            await ok(ada.delete(f"/api/orgs/{acme}/members/eve"))
        await ok(ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "admin"}))


async def test_leaving(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme = await make(ada)
    await join(ada, bob, acme)
    web = await project(ada)
    open_task = await task(ada, web, "open", assignee="bob")
    done_task = await task(ada, web, "done", assignee="bob")
    done = (await ok(ada.get(f"/api/projects/{web}")))["statuses"][-1]["id"]
    await ok(ada.post(f"/api/tasks/{done_task}/move", json={"status_id": done}))

    await ok(bob.delete(f"/api/orgs/{acme}/members/bob"))  # nobody needs to be an admin to leave
    assert (await bob.get(f"/api/tasks/{open_task}")).status_code == 404
    assert await people(ada, acme) == {"ada": "admin"}
    assert (await ok(ada.get(f"/api/tasks/{open_task}")))["card"]["assignee"] is None
    assert (await ok(ada.get(f"/api/tasks/{done_task}")))["card"]["assignee"]["username"] == "bob"


async def test_deleting_an_org(sign_in: SignIn) -> None:
    ada = await sign_in()
    acme, other = await make(ada), await make(ada, "Other")
    web = await project(ada)
    gone = await task(ada, web)
    kept = await ok(ada.post(f"/api/orgs/{other}/projects", json={"name": "Kept"}))
    assert (await ada.post(f"/api/orgs/{acme}/delete", json={"name": "acme"})).status_code == 422
    await ok(ada.get(f"/api/tasks/{gone}"))
    await ok(ada.post(f"/api/orgs/{acme}/delete", json={"name": "Acme"}))
    assert (await ada.get(f"/api/tasks/{gone}")).status_code == 404
    assert [o["name"] for o in await ok(ada.get("/api/orgs"))] == ["Other"]
    await ok(ada.get(f"/api/projects/{kept['id']}"))


async def test_moving_an_org_into_another(sign_in: SignIn) -> None:
    ada, bob, eve = await sign_in(), await sign_in("bob", admin=False), await sign_in("eve", admin=False)
    acme, big = await make(ada), await make(ada, "Big")
    await join(ada, bob, acme)
    await join(ada, eve, acme)
    await join(ada, eve, big)
    web = await project(ada)
    api = await project(ada, "API", parent=web)
    other = await project(ada, "Other")
    there = (await ok(ada.post(f"/api/orgs/{big}/projects", json={"name": "There"})))["id"]
    await task(ada, there, "x", labels=["Bug"])
    goal = await task(ada, web, "goal", labels=["bug", "new"])
    await ok(ada.patch(f"/api/tasks/{goal}", json={"is_objective": True}))
    step = await task(ada, other, "step", parent_id=goal, assignee="bob")
    eves = await task(ada, api, "eve's", assignee="eve")
    await ok(ada.post(f"/api/tasks/{step}/comments", json={"body": "hello"}))
    assert (await ada.post(f"/api/orgs/{acme}/move", json={"into": acme})).status_code == 422

    await ok(ada.post(f"/api/orgs/{acme}/move", json={"into": big}))
    [org] = await ok(ada.get("/api/orgs"))
    names = {p["id"]: p["name"] for p in org["projects"]}
    above = {p["name"]: names.get(p["parent_id"]) for p in org["projects"]}
    assert above == {"There": None, "Acme": None, "Web": "Acme", "API": "Web", "Other": "Acme"}
    assert [(o["title"], o["progress"]["total"]) for o in org["objectives"]] == [("goal", 1)]
    moved = await ok(ada.get(f"/api/tasks/{step}"))
    assert (moved["org"], moved["card"]["parent"]["id"]) == ("Big", goal)
    assert [c["body"] for c in moved["comments"]] == ["hello"]
    assert moved["card"]["assignee"] is None  # bob is not in Big
    assert (await ok(ada.get(f"/api/tasks/{eves}")))["card"]["assignee"]["username"] == "eve"
    assert (await ok(ada.get(f"/api/tasks/{goal}")))["card"]["labels"] == ["Bug", "new"]
    assert (await ok(ada.get(f"/api/projects/{there}")))["labels"] == ["Bug", "new"]
    assert (await bob.get(f"/api/tasks/{step}")).status_code == 404
    assert (await ada.get(f"/api/orgs/{acme}")).status_code == 404


async def test_an_org_that_is_one_project_moves_without_a_group(sign_in: SignIn) -> None:
    ada = await sign_in()
    sales, empty, big = await make(ada, "Sales"), await make(ada, "Empty"), await make(ada, "Big")
    await ok(ada.post(f"/api/orgs/{sales}/projects", json={"name": "Sales"}))
    for id_ in (sales, empty):
        await ok(ada.post(f"/api/orgs/{id_}/move", json={"into": big}))
    [org] = await ok(ada.get("/api/orgs"))
    assert [(p["name"], p["parent_id"]) for p in org["projects"]] == [("Sales", None)]


async def test_two_moves_at_once(sign_in: SignIn) -> None:
    ada = await sign_in()
    one, two = await make(ada, "One"), await make(ada, "Two")
    answers = await asyncio.gather(
        ada.post(f"/api/orgs/{one}/move", json={"into": two}),
        ada.post(f"/api/orgs/{two}/move", json={"into": one}),
    )
    assert sorted(a.status_code for a in answers) == [204, 404]
    assert len(await ok(ada.get("/api/orgs"))) == 1


@pytest.mark.parametrize("role", ["none", "read", "write"])
async def test_org_roles(sign_in: SignIn, role: str) -> None:
    """Every request on an org, tried by someone outside it and by each lower role."""
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme = await make(ada)
    if role != "none":
        await join(ada, bob, acme, role)
    made, own = await invite(ada, acme), await make(bob, "Own")
    # Moving something of his own into it needs the admin role there too.
    into = await bob.post(f"/api/orgs/{own}/move", json={"into": acme})
    assert into.status_code == (404 if role == "none" else 403)
    base = f"/api/orgs/{acme}"
    for method, path, body in (
        ("PATCH", base, {"name": "x"}),
        ("POST", f"{base}/delete", {"name": "Acme"}),
        ("PATCH", f"{base}/members/ada", {"role": "read"}),
        ("PATCH", f"{base}/members/bob", {"role": "admin"}),
        ("DELETE", f"{base}/members/ada", None),
        ("POST", f"{base}/invites", {"role": "admin"}),
        ("DELETE", f"{base}/invites/{made['id']}", None),
        ("PUT", f"{base}/status", {"address": None}),
        ("POST", f"{base}/move", {"into": own}),
    ):
        answer = await bob.request(method, path, json=body)
        assert answer.status_code == (404 if role == "none" else 403), path
    assert (await bob.get(f"{base}/status")).status_code == (404 if role == "none" else 200)
    page = await bob.get(base)
    assert page.status_code == (404 if role == "none" else 200)
    if role != "none":
        assert page.json()["invites"] == []  # not even that there is one


async def test_set_member_with_two_orgs_of_one_name(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await make(ada)
    await make(bob)
    assert "2 orgs" in await set_member("Acme", "bob", "admin")
    assert len(await ok(bob.get("/api/orgs"))) == 1
