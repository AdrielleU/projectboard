from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from app.boards import today
from app.cli import set_member
from tests.conftest import SignIn


async def org(person: str, name: str = "Acme", role: str = "admin") -> None:
    assert await set_member(name, person, role) == ""


async def ok(response: Any) -> Any:
    response = await response
    assert response.is_success, response.text
    return response.json() if response.content else None


async def project(client: AsyncClient, name: str = "Web", parent: int | None = None) -> int:
    [acme] = [o for o in await ok(client.get("/api/orgs")) if o["name"] == "Acme"]
    body = {"name": name, "parent_id": parent}
    return int((await ok(client.post(f"/api/orgs/{acme['id']}/projects", json=body)))["id"])


async def task(client: AsyncClient, project_id: int, title: str = "Task", **fields: Any) -> int:
    made = await ok(client.post(f"/api/projects/{project_id}/tasks", json={"title": title} | fields))
    return int(made["id"])


async def columns(client: AsyncClient, project_id: int) -> dict[str, int]:
    return {s["name"]: s["id"] for s in (await ok(client.get(f"/api/projects/{project_id}")))["statuses"]}


async def order(client: AsyncClient, project_id: int, column: int) -> list[str]:
    board = await ok(client.get(f"/api/projects/{project_id}"))
    return [card["title"] for card in board["cards"] if card["status_id"] == column]


async def test_moving_tasks(sign_in: SignIn) -> None:
    ada = await sign_in()
    await org("ada")
    web = await project(ada)
    col = await columns(ada, web)
    assert list(col) == ["To-Do", "Doing", "Done"]
    a, b, c = [await task(ada, web, title) for title in "abc"]
    assert await order(ada, web, col["To-Do"]) == ["a", "b", "c"]

    await ok(ada.post(f"/api/tasks/{c}/move", json={"status_id": col["To-Do"], "before_id": a}))
    assert await order(ada, web, col["To-Do"]) == ["c", "a", "b"]
    await ok(ada.post(f"/api/tasks/{a}/move", json={"status_id": col["Doing"]}))
    await ok(ada.post(f"/api/tasks/{b}/move", json={"status_id": col["Doing"], "before_id": a}))
    assert await order(ada, web, col["Doing"]) == ["b", "a"]

    await ok(ada.post(f"/api/tasks/{a}/move", json={"status_id": col["Done"]}))
    done_at = (await ok(ada.get(f"/api/tasks/{a}")))["done_at"]
    assert done_at
    await ok(ada.post(f"/api/tasks/{a}/move", json={"status_id": col["Done"]}))
    assert (await ok(ada.get(f"/api/tasks/{a}")))["done_at"] == done_at
    await ok(ada.post(f"/api/tasks/{a}/move", json={"status_id": col["To-Do"]}))
    assert (await ok(ada.get(f"/api/tasks/{a}")))["done_at"] is None

    other = await columns(ada, await project(ada, "Other"))
    wrong = await ada.post(f"/api/tasks/{a}/move", json={"status_id": other["To-Do"]})
    assert wrong.status_code == 400


async def test_progress_deadlines_and_objectives(sign_in: SignIn) -> None:
    ada = await sign_in()
    await org("ada")
    top = await project(ada, "Top")
    below = await project(ada, "Below", parent=top)
    done = (await columns(ada, below))["Done"]
    goal = await task(ada, top, "Grow")
    await ok(ada.patch(f"/api/tasks/{goal}", json={"is_objective": True}))
    late = await task(ada, top, "Late", parent_id=goal)
    now_ = await task(ada, below, "Due today", parent_id=goal)
    finished = await task(ada, below, "Finished", parent_id=goal, status_id=done)
    yesterday, tomorrow = today() - timedelta(days=1), today() + timedelta(days=1)
    await ok(ada.patch(f"/api/tasks/{late}", json={"due_on": str(yesterday)}))
    await ok(ada.patch(f"/api/tasks/{now_}", json={"due_on": str(today())}))
    await ok(ada.patch(f"/api/tasks/{finished}", json={"due_on": str(yesterday)}))  # done, so not late

    [acme] = await ok(ada.get("/api/orgs"))
    progress = {p["name"]: p["progress"] for p in acme["projects"]}
    assert progress["Below"] == {"total": 2, "done": 1, "late": 0, "next_due": str(today())}
    assert progress["Top"] == {"total": 3, "done": 1, "late": 1, "next_due": str(today())}
    [objective] = acme["objectives"]
    assert (objective["title"], objective["progress"]) == ("Grow", progress["Top"])

    assert [(t["title"], t["late"]) for t in await ok(ada.get("/api/deadlines"))] == [
        ("Late", True),
        ("Due today", False),
    ]
    await ok(ada.patch(f"/api/tasks/{late}", json={"due_on": str(tomorrow)}))
    await ok(ada.patch(f"/api/tasks/{now_}", json={"due_on": None}))
    assert [t["title"] for t in await ok(ada.get("/api/deadlines"))] == ["Late"]

    await ok(ada.patch(f"/api/projects/{top}", json={"archived": True}))
    [acme] = await ok(ada.get("/api/orgs"))
    assert [p["name"] for p in acme["projects"]] == ["Below"] and acme["objectives"] == []


async def test_changing_a_task(sign_in: SignIn) -> None:
    ada = await sign_in()
    await sign_in("bob", admin=False)
    await sign_in("eve", admin=False)
    await org("ada")
    await org("bob", role="write")
    web = await project(ada)
    parent = await task(ada, web, "Parent")
    child = await task(ada, web, "Child", parent_id=parent, description="one\r\ntwo\x00")
    changes = {"title": " New\nname ", "priority": 4, "assignee": "bob", "labels": ["Bug", "bug", "ui"]}
    await ok(ada.patch(f"/api/tasks/{child}", json=changes))
    await ok(ada.patch(f"/api/tasks/{parent}", json={"labels": ["BUG"]}))  # the same label
    await ok(ada.post(f"/api/tasks/{child}/comments", json={"body": "Looks **good**"}))

    seen = await ok(ada.get(f"/api/tasks/{child}"))
    card = seen["card"]
    assert (card["title"], seen["description"], card["priority"]) == ("New name", "one\ntwo", 4)
    assert card["assignee"] == {"username": "bob", "name": "Bob"}
    assert [name.lower() for name in seen["labels"]] == ["bug", "ui"] and len(card["labels"]) == 2
    assert card["parent"] == {"id": parent, "title": "Parent", "done": False}
    assert [(c["author"], c["body"]) for c in seen["comments"]] == [("Ada", "Looks **good**")]
    above = await ok(ada.get(f"/api/tasks/{parent}"))
    assert [t["id"] for t in above["subtasks"]] == [child] and above["card"]["subtasks"] == 1

    await ok(ada.patch(f"/api/tasks/{child}", json={"assignee": None, "labels": []}))
    card = (await ok(ada.get(f"/api/tasks/{child}")))["card"]
    assert (card["assignee"], card["labels"], card["title"], card["priority"]) == (None, [], "New name", 4)

    bad: dict[str, Any]
    for bad in ({"assignee": "eve"}, {"assignee": "nobody"}):
        assert (await ada.patch(f"/api/tasks/{child}", json=bad)).status_code == 400, bad
    for bad in ({"title": " "}, {"title": None}, {"priority": 6}, {"due_on": "soon"}, {"labels": [""]}):
        assert (await ada.patch(f"/api/tasks/{child}", json=bad)).status_code == 422, bad

    await ok(ada.delete(f"/api/tasks/{parent}"))
    assert (await ok(ada.get(f"/api/tasks/{child}")))["card"]["parent"] is None


async def test_search(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await org("ada")
    web = await project(ada)
    one = await task(ada, web, "Fix the 100% login bug")
    await task(ada, web, "Write docs")
    for query, expected in (
        ("login fix", 1),
        (f"#{one}", 1),
        (str(one), 1),
        ("100%", 1),
        ("%", 1),
        ("zzz", 0),
    ):
        found = await ok(ada.get("/api/search", params={"q": query}))
        assert len(found) == expected, query
    assert (await ada.get("/api/search", params={"q": " "})).status_code == 422
    assert await ok(ada.get("/api/search", params={"q": "9" * 30})) == []
    assert await ok(bob.get("/api/search", params={"q": "login"})) == []


async def test_columns(sign_in: SignIn) -> None:
    ada = await sign_in()
    await org("ada")
    web = await project(ada)
    review = (await ok(ada.post(f"/api/projects/{web}/statuses", json={"name": "Review"})))["id"]
    await ok(ada.patch(f"/api/statuses/{review}", json={"name": "In review"}))
    col = await columns(ada, web)
    assert list(col) == ["To-Do", "Doing", "In review", "Done"]
    kept = await task(ada, web, status_id=review)
    assert (await ada.delete(f"/api/statuses/{review}")).status_code == 409
    await ok(ada.delete(f"/api/tasks/{kept}"))
    await ok(ada.delete(f"/api/statuses/{review}"))
    await ok(ada.delete(f"/api/statuses/{col['Doing']}"))
    for needed in ("To-Do", "Done"):
        assert (await ada.delete(f"/api/statuses/{col[needed]}")).status_code == 409, needed
    assert (await ada.delete("/api/statuses/999999")).status_code == 404


@pytest.mark.parametrize("role", ["none", "read", "write"])
async def test_roles(sign_in: SignIn, role: str) -> None:
    """Every request, tried by someone outside the org and by each lower role."""
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await org("ada")
    if role != "none":
        await org("bob", role=role)
    web = await project(ada)
    col = await columns(ada, web)
    a, b = await task(ada, web, "a"), await task(ada, web, "b")
    [acme] = await ok(ada.get("/api/orgs"))
    requests = [
        ("read", "GET", f"/projects/{web}", None),
        ("read", "GET", f"/tasks/{a}", None),
        ("write", "POST", f"/projects/{web}/tasks", {"title": "x"}),
        ("write", "PATCH", f"/tasks/{a}", {"title": "x"}),
        ("write", "POST", f"/tasks/{a}/move", {"status_id": col["Doing"]}),
        ("write", "POST", f"/tasks/{a}/comments", {"body": "x"}),
        ("write", "DELETE", f"/tasks/{b}", None),
        ("admin", "POST", f"/orgs/{acme['id']}/projects", {"name": "x"}),
        ("admin", "PATCH", f"/projects/{web}", {"name": "x"}),
        ("admin", "POST", f"/projects/{web}/statuses", {"name": "x"}),
        ("admin", "PATCH", f"/statuses/{col['Doing']}", {"name": "x"}),
        ("admin", "DELETE", f"/statuses/{col['Done']}", None),
    ]
    rank = {"read": 0, "write": 1, "admin": 2}
    for need, method, path, body in requests:
        status = (await bob.request(method, f"/api{path}", json=body)).status_code
        if role == "none":
            assert status == 404, path
        elif rank[role] < rank[need]:
            assert status == 403, path
        else:
            assert status < 300, path
    assert len(await ok(bob.get("/api/orgs"))) == (role != "none")


async def test_nothing_crosses_orgs(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await org("ada")
    await org("bob", name="Other")
    web = await project(ada)
    secret = await task(ada, web, "secret")
    [other] = await ok(bob.get("/api/orgs"))
    own = (await ok(bob.post(f"/api/orgs/{other['id']}/projects", json={"name": "Own"})))["id"]
    linked = await bob.post(f"/api/projects/{own}/tasks", json={"title": "x", "parent_id": secret})
    assert linked.status_code == 404
    nested = await bob.post(f"/api/orgs/{other['id']}/projects", json={"name": "x", "parent_id": web})
    assert nested.status_code == 400
    assert await ok(bob.get("/api/deadlines")) == []


async def test_set_member(sign_in: SignIn) -> None:
    ada = await sign_in()
    assert "No user" in await set_member("Acme", "nobody", "read")
    assert "No org" in await set_member("Acme", "ada", "none")
    await org("ada", role="read")
    await org("ada", role="write")
    assert [o["role"] for o in await ok(ada.get("/api/orgs"))] == ["write"]
    await org("ada", role="none")
    assert await ok(ada.get("/api/orgs")) == []
