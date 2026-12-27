import pytest

from app import main
from app.config import get_settings
from tests.conftest import NewClient, SignIn, report
from tests.test_boards import ok
from tests.test_orgs import join, make


@pytest.fixture
def pages_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "status_page", True)


async def test_the_page_of_an_org(sign_in: SignIn, new_client: NewClient, pages_on: None) -> None:
    ada, bob, nobody = await sign_in(), await sign_in("bob", admin=False), new_client()
    acme, other = await make(ada), await make(bob, "Other")
    await join(ada, bob, acme)
    for address in ("Acme", "a/b", "-a", "a-", "", "x" * 51):
        answer = await ada.put(f"/api/orgs/{acme}/status", json={"address": address})
        assert answer.status_code == 422, address
    assert (await nobody.get("/api/status/acme")).status_code == 404
    await ok(ada.put(f"/api/orgs/{acme}/status", json={"address": "acme"}))
    assert (await bob.put(f"/api/orgs/{other}/status", json={"address": "acme"})).status_code == 409

    await report(bob, "attention")  # only the sessions of who turned it on
    assert await ok(nobody.get("/api/status/acme")) == {"org": "Acme", "state": "idle"}
    await report(ada, "working", project="secret-name")
    assert await ok(nobody.get("/api/status/acme")) == {"org": "Acme", "state": "working"}  # nothing else
    shown = {"address": "acme", "shows": "Ada", "state": "working"}
    assert await ok(bob.get(f"/api/orgs/{acme}/status")) == {"allowed": True, "page": shown}
    assert (await nobody.get(f"/api/orgs/{acme}/status")).status_code == 401

    await ok(ada.put(f"/api/orgs/{acme}/status", json={"address": None}))
    assert (await nobody.get("/api/status/acme")).status_code == 404
    assert (await nobody.get("/api/status")).status_code == 404  # the old one for the whole board


async def test_the_server_can_forbid_pages(
    sign_in: SignIn, new_client: NewClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada, nobody = await sign_in(), new_client()
    acme = await make(ada)
    page = {"address": "acme"}
    assert (await ada.put(f"/api/orgs/{acme}/status", json=page)).status_code == 409
    monkeypatch.setattr(get_settings(), "status_page", True)
    await ok(ada.put(f"/api/orgs/{acme}/status", json=page))
    monkeypatch.setattr(get_settings(), "status_page", False)
    assert (await nobody.get("/api/status/acme")).status_code == 404
    await ok(ada.put(f"/api/orgs/{acme}/status", json={"address": None}))  # turning it off always works


@pytest.mark.parametrize("leaves", [True, False])
async def test_it_goes_off_with_its_admin(
    sign_in: SignIn, new_client: NewClient, pages_on: None, leaves: bool
) -> None:
    ada, bob, nobody = await sign_in(), await sign_in("bob", admin=False), new_client()
    acme = await make(ada)
    await join(ada, bob, acme, "admin")
    await ok(bob.put(f"/api/orgs/{acme}/status", json={"address": "acme"}))
    await ok(nobody.get("/api/status/acme"))
    member = f"/api/orgs/{acme}/members/bob"
    await ok(bob.delete(member) if leaves else ada.patch(member, json={"role": "write"}))
    assert (await nobody.get("/api/status/acme")).status_code == 404


async def test_on_a_home_screen(sign_in: SignIn, new_client: NewClient, pages_on: None) -> None:
    ada, nobody = await sign_in(), new_client()
    acme = await make(ada)
    await ok(ada.put(f"/api/orgs/{acme}/status", json={"address": "acme"}))
    manifest = await ok(nobody.get("/api/status/acme/manifest"))
    assert (manifest["start_url"], manifest["short_name"]) == ("/status/acme", "Acme")
    assert (await nobody.get("/api/status/nope/manifest")).status_code == 404


@pytest.mark.skipif(not main.WEB.is_dir(), reason="needs the built web half")
async def test_its_page_starts_there_too(new_client: NewClient) -> None:
    nobody = new_client()
    assert "/api/status/acme/manifest" in (await nobody.get("/status/acme")).text
    for path in ("/", "/status", "/status/<b>", "/status/acme/x"):
        assert "/api/status/" not in (await nobody.get(path)).text, path
