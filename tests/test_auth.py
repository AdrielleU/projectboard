from sqlalchemy import text

from app.cli import add_user, set_password
from app.db import engine
from tests.conftest import PASSWORD, NewClient, SignIn, report


async def test_nothing_without_signing_in(new_client: NewClient) -> None:
    client = new_client()
    for path in ("/api/me", "/api/sessions", "/api/lamp", "/api/keys"):
        assert (await client.get(path)).status_code == 401, path
    assert (await client.put("/api/lamp", json={"enabled": False})).status_code == 401
    assert (await client.get("/healthz")).status_code == 200


async def test_sign_in_and_out(sign_in: SignIn) -> None:
    ada = await sign_in()
    assert (await ada.get("/api/me")).json() == {
        "username": "ada",
        "name": "Ada",
        "is_admin": True,
        "mfa_ready": True,
    }
    cookie = ada.cookies["projectboard_login"]
    assert (await ada.post("/api/logout")).status_code == 204
    ada.cookies.set("projectboard_login", cookie)  # a copied cookie must be dead too
    assert (await ada.get("/api/me")).status_code == 401


async def test_expired_login(sign_in: SignIn) -> None:
    ada = await sign_in()
    async with engine().begin() as db:
        await db.execute(text("UPDATE logins SET expires_at = now() - interval '1 second'"))
    assert (await ada.get("/api/me")).status_code == 401


async def test_too_many_wrong_passwords(sign_in: SignIn, new_client: NewClient) -> None:
    await sign_in()
    client = new_client()
    for name in ("ada", "nobody"):
        for _ in range(5):
            wrong = await client.post("/api/login", json={"username": name, "password": "nope"})
            assert (wrong.status_code, wrong.json()["detail"]) == (401, "Wrong username or password")
    right = await client.post("/api/login", json={"username": "ADA ", "password": PASSWORD})
    assert right.status_code == 429


async def test_requests_from_another_site_are_refused(sign_in: SignIn) -> None:
    ada = await sign_in()
    evil = await ada.put("/api/lamp", json={"enabled": False}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    own = await ada.put("/api/lamp", json={"enabled": False}, headers={"Origin": "http://board"})
    assert own.status_code == 200


async def test_users_from_the_command_line(sign_in: SignIn) -> None:
    ada = await sign_in()
    assert "already exists" in await add_user("ada", "Ada", PASSWORD, admin=False)
    assert "at least 12" in await add_user("bob", "Bob", "short", admin=False)
    assert "may have" in await add_user("Bob Smith", "Bob", PASSWORD, admin=False)
    assert "No user" in await set_password("bob", PASSWORD)
    assert "at least 12" in await set_password("ada", "short")
    assert await set_password("ada", "another long password") == ""
    assert (await ada.get("/api/me")).status_code == 401


async def test_keys(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    made = (await ada.post("/api/keys", json={"name": " laptop\n"})).json()
    assert made["key"].startswith("pb_") and made["name"] == "laptop"
    listed = (await ada.get("/api/keys")).json()
    assert [key["id"] for key in listed] == [made["id"]] and "key" not in listed[0]
    assert (await bob.get("/api/keys")).json() == []
    assert (await bob.delete(f"/api/keys/{made['id']}")).status_code == 404
    assert (await ada.post("/api/keys", json={"name": "x", "days": 3650})).status_code == 422
    assert (await ada.post("/api/keys", json={"name": " "})).status_code == 422

    bearer = {"Authorization": f"Bearer {made['key']}"}
    event = {"session_id": "s", "state": "idle", "project": "p", "host": "h"}
    ada.cookies.clear()
    assert (await ada.post("/api/session-events", json=event, headers=bearer)).status_code == 204
    # A key reports sessions and nothing else.
    for path in ("/api/me", "/api/sessions", "/api/lamp", "/api/keys"):
        assert (await ada.get(path, headers=bearer)).status_code == 401, path

    async with engine().begin() as db:
        await db.execute(text("UPDATE agent_keys SET expires_at = now()"))
    assert (await ada.post("/api/session-events", json=event, headers=bearer)).status_code == 401


async def test_a_revoked_key_stops_working(sign_in: SignIn) -> None:
    ada = await sign_in()
    made = (await ada.post("/api/keys", json={"name": "laptop"})).json()
    assert (await ada.delete(f"/api/keys/{made['id']}")).status_code == 204
    event = {"session_id": "s", "state": "idle", "project": "p", "host": "h"}
    headers = {"Authorization": f"Bearer {made['key']}"}
    assert (await ada.post("/api/session-events", json=event, headers=headers)).status_code == 401


async def test_people_see_only_their_own_sessions(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await report(ada, "working", session="same-id", project="ada-app")
    await report(bob, "done", session="same-id", project="bob-app")
    assert [s["project"] for s in (await ada.get("/api/sessions")).json()] == ["ada-app"]
    assert [s["project"] for s in (await bob.get("/api/sessions")).json()] == ["bob-app"]
