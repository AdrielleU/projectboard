import pytest
from httpx import AsyncClient

from app.boards import today
from app.config import get_settings
from tests.conftest import NewClient, SignIn, report
from tests.test_boards import ok, project, task
from tests.test_orgs import join, make


@pytest.fixture
def pages_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "status_page", True)


async def count(who: AsyncClient, org_id: int, name: str, kind: str = "folder", counts: bool = True) -> None:
    body = {"kind": kind, "name": name, "counts": counts}
    await ok(who.put(f"/api/orgs/{org_id}/status/source", json=body))


async def state(who: AsyncClient, org_id: int) -> str:
    return str((await ok(who.get(f"/api/orgs/{org_id}/status")))["state"])


async def notice(owner: AsyncClient, app_name: str, **fields: object) -> None:
    key = (await ok(owner.post("/api/keys", json={"name": app_name, "purpose": "notices"})))["key"]
    body = {"ref": "1", "kind": "alert", "title": "secret title"} | fields
    await ok(owner.put("/api/notices", json=body, headers={"Authorization": f"Bearer {key}"}))


async def test_the_page_of_an_org(sign_in: SignIn, new_client: NewClient, pages_on: None) -> None:
    ada, nobody = await sign_in(), new_client()
    acme, other = await make(ada), await make(ada, "Other")
    for address in ("Acme", "a/b", "-a", "a-", "", "x" * 51):
        answer = await ada.put(f"/api/orgs/{acme}/status/page", json={"address": address})
        assert answer.status_code == 422, address
    assert (await nobody.get("/api/status/acme")).status_code == 404
    await ok(ada.put(f"/api/orgs/{acme}/status/page", json={"address": "acme"}))
    taken = await ada.put(f"/api/orgs/{other}/status/page", json={"address": "acme"})
    assert taken.status_code == 409
    await ok(ada.put(f"/api/orgs/{other}/status/page", json={"address": "other-1"}))

    await report(ada, "working", project="acme-api")
    assert await ok(nobody.get("/api/status/acme")) == {"org": "Acme", "state": "idle"}  # not chosen yet
    await count(ada, acme, "acme-api")
    # The name and the word, and nothing else; and only on its own page.
    assert await ok(nobody.get("/api/status/acme")) == {"org": "Acme", "state": "working"}
    assert await ok(nobody.get("/api/status/other-1")) == {"org": "Other", "state": "idle"}
    assert (await nobody.get(f"/api/orgs/{acme}/status")).status_code == 401

    await ok(ada.put(f"/api/orgs/{acme}/status/page", json={"address": None}))
    assert (await nobody.get("/api/status/acme")).status_code == 404
    assert (await nobody.get("/api/status")).status_code == 404  # the old one for the whole board


async def test_the_server_can_forbid_pages(
    sign_in: SignIn, new_client: NewClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada, nobody = await sign_in(), new_client()
    acme = await make(ada)
    page = {"address": "acme"}
    assert (await ada.put(f"/api/orgs/{acme}/status/page", json=page)).status_code == 409
    monkeypatch.setattr(get_settings(), "status_page", True)
    await ok(ada.put(f"/api/orgs/{acme}/status/page", json=page))
    monkeypatch.setattr(get_settings(), "status_page", False)
    assert (await nobody.get("/api/status/acme")).status_code == 404
    assert (await ok(ada.get(f"/api/orgs/{acme}/status")))["allowed"] is False
    await ok(ada.put(f"/api/orgs/{acme}/status/page", json={"address": None}))  # turning it off always works


async def test_what_counts(sign_in: SignIn) -> None:
    ada = await sign_in()
    acme, other = await make(ada), await make(ada, "Other")
    await report(ada, "working", project="api")
    await notice(ada, "monitoring")
    shown = (await ok(ada.get(f"/api/orgs/{acme}/status")))["sources"]
    assert [(s["kind"], s["name"], s["org"]) for s in shown] == [
        ("app", "monitoring", None),
        ("folder", "api", None),
    ]
    await count(ada, acme, "api")
    assert await state(ada, acme) == "working"
    await count(ada, acme, "monitoring", "app")
    assert await state(ada, acme) == "alert"  # the most urgent thing wins

    await count(ada, other, "monitoring", "app")  # one organization at a time
    assert (await state(ada, acme), await state(ada, other)) == ("working", "alert")
    await count(ada, acme, "monitoring", "app", counts=False)  # not acme's any more, so nothing changes
    assert await state(ada, other) == "alert"
    await count(ada, acme, "api", counts=False)
    assert await state(ada, acme) == "idle"

    web = await project(ada)
    due = await task(ada, web, due_on=str(today()))
    assert await state(ada, acme) == "deadline"
    assert await state(ada, other) == "alert"
    await ok(ada.delete(f"/api/tasks/{due}"))
    assert await state(ada, acme) == "idle"


async def test_only_people_who_work_there_count(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    acme = await make(ada)
    await join(ada, bob, acme)
    await report(bob, "attention", project="api")
    await count(ada, acme, "api")  # ada's folder of the same name, not bob's
    assert await state(ada, acme) == "idle"
    await count(bob, acme, "api")
    assert await state(ada, acme) == "attention"
    assert [s["org"] for s in (await ok(bob.get(f"/api/orgs/{acme}/status")))["sources"]] == ["Acme"]

    await ok(ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "read"}))
    assert await state(ada, acme) == "idle"
    await ok(ada.patch(f"/api/orgs/{acme}/members/bob", json={"role": "write"}))
    await ok(bob.delete(f"/api/orgs/{acme}/members/bob"))
    await join(ada, bob, acme)  # coming back does not bring the old choice back
    assert await state(ada, acme) == "idle"
