import copy
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from app.cli import set_member
from app.importer import ImportFailed, Vikunja, fetch, load
from tests.conftest import SignIn

NEVER = "0001-01-01T00:00:00Z"
AT = "2026-11-30T09:00:00-07:00"
ADMIN = {"username": "admin"}


def vikunja_project(id_: int, title: str, parent: int = 0) -> dict[str, Any]:
    view = {"id": id_ * 10, "view_kind": "kanban", "position": 400, "default_bucket_id": id_ * 100 + 1}
    return {
        "id": id_,
        "title": title,
        "description": "",
        "parent_project_id": parent,
        "is_archived": False,
        "views": [{"view_kind": "list", "id": 1, "position": 1}, view | {"done_bucket_id": id_ * 100 + 3}],
    }


def vikunja_buckets(id_: int) -> list[dict[str, Any]]:
    names = ("To-Do", "Doing", "Done")
    return [{"id": id_ * 100 + n, "title": name, "position": n} for n, name in enumerate(names, 1)]


def vikunja_task(id_: int, project: int, column: int = 1, **fields: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "project_id": project,
        "title": f"Task {id_}",
        "description": "",
        "done": column == 3,
        "done_at": AT if column == 3 else NEVER,
        "due_date": NEVER,
        "start_date": NEVER,
        "end_date": NEVER,
        "created": AT,
        "updated": AT,
        "created_by": ADMIN,
        "assignees": None,
        "labels": None,
        "attachments": None,
        "reminders": None,
        "repeat_after": 0,
        "repeat_mode": 0,
        "priority": 0,
        "position": 0,
        "related_tasks": {},
        "buckets": [{"id": project * 100 + column}],
    } | fields


def export() -> dict[str, Any]:
    comment = {"id": 1, "author": ADMIN, "comment": "Hi", "created": AT}
    return {
        "projects": [
            vikunja_project(1, "Acme"),
            vikunja_project(2, "App", parent=1),
            vikunja_project(3, "Api", parent=2),
            vikunja_project(4, "Sales"),
        ],
        "buckets": {str(n): vikunja_buckets(n) for n in (1, 2, 3, 4)},
        "tasks": [
            vikunja_task(
                50,
                2,
                labels=[{"title": "objective"}, {"title": "Bug"}],
                related_tasks={"subtask": [{"id": 308}]},
            ),
            vikunja_task(
                308,
                3,
                column=2,
                priority=4,
                assignees=[ADMIN],
                comments=[comment],
                due_date="2027-01-05T06:59:59Z",  # still 4 January in Phoenix
                related_tasks={"parenttask": [{"id": 50}], "blocked": [{"id": 60}]},
            ),
            vikunja_task(309, 3, column=3),
            vikunja_task(60, 4, repeat_after=86400 * 7, reminders=[{"reminder": AT}], description="Call"),
        ],
    }


async def test_load(sign_in: SignIn) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    lines = await load(export(), {"admin": "ada"}, replace=False)
    assert "2 orgs, 3 projects, 4 tasks, 1 finished, 1 with a deadline, 1 subtasks, 1 comments" in lines[0]
    assert lines[2:] == [
        "  #308: blocked link to #60",
        f"  #60: repeats every 7 days; reminder at {AT}",
    ]

    acme, sales = (await ada.get("/api/orgs")).json()
    assert [(p["id"], p["parent_id"], p["name"]) for p in acme["projects"]] == [
        (3, 2, "Api"),
        (2, None, "App"),
    ]
    assert [(o["id"], o["progress"]["total"]) for o in acme["objectives"]] == [(50, 1)]
    assert [p["name"] for p in sales["projects"]] == ["Sales"]  # it has tasks of its own

    seen = (await ada.get("/api/tasks/308")).json()
    card = seen["card"]
    assert (card["due_on"], card["priority"], card["status_id"]) == ("2027-01-04", 4, 302)
    assert (card["parent"]["id"], card["assignee"]["username"]) == (50, "ada")
    assert [c["body"] for c in seen["comments"]] == ["Hi"]
    assert (await ada.get("/api/tasks/50")).json()["card"]["labels"] == ["Bug"]
    assert (await ada.get("/api/tasks/309")).json()["done_at"]
    assert "repeats every 7 days" in (await ada.get("/api/tasks/60")).json()["description"]

    made = await ada.post("/api/projects/3/tasks", json={"title": "new"})
    assert made.json()["id"] == 310  # continues after Vikunja's numbers

    # A second import replaces everything but keeps who is in which org.
    assert await set_member("Sales", "bob", "write") == ""
    with pytest.raises(ImportFailed, match="not empty"):
        await load(export(), {"admin": "ada"}, replace=False)
    await load(export(), {"admin": "ada"}, replace=True)
    assert (await ada.get("/api/tasks/310")).status_code == 404
    assert [(o["name"], o["role"]) for o in (await bob.get("/api/orgs")).json()] == [("Sales", "write")]


async def test_a_failed_load_changes_nothing(sign_in: SignIn) -> None:
    ada = await sign_in()
    await load(export(), {"admin": "ada"}, replace=False)
    with pytest.raises(ImportFailed, match="admin"):
        await load(export(), {}, replace=True)
    broken = copy.deepcopy(export())
    broken["tasks"].append(broken["tasks"][0])  # the same task twice
    with pytest.raises(Exception, match="duplicate key"):
        await load(broken, {"admin": "ada"}, replace=True)
    assert len((await ada.get("/api/orgs")).json()) == 2


@pytest.fixture
def server() -> Iterator[tuple[str, dict[str, Any]]]:
    """A fake Vikunja with pages of 50, like the real one."""
    data = export()
    data["tasks"] += [vikunja_task(1000 + n, 3) for n in range(60)]
    data["tasks"][1]["comments"] *= 50

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlsplit(self.path)
            page = int(parse_qs(url.query)["page"][0])
            parts = url.path.removeprefix("/api/v2/").split("/")
            if self.headers["Authorization"] != "Bearer good":
                self.send_error(401)
                return
            rows: list[Any]
            if parts[-1] == "buckets":
                rows = vikunja_buckets(int(parts[1]))
            elif parts[-1] == "comments":
                rows = [{"id": n, "author": ADMIN, "comment": "Hi", "created": AT} for n in range(70)]
            else:
                rows = data[parts[0]]
            total = data.get("total", len(rows))
            answer = {"items": rows[(page - 1) * 50 : page * 50] or None, "total": total}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(answer | {"total_pages": -(-len(rows) // 50)}).encode())

        def log_message(self, *_: object) -> None:
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}", data
    http.shutdown()
    http.server_close()


async def test_fetch_then_load(sign_in: SignIn, server: tuple[str, dict[str, Any]]) -> None:
    await sign_in()
    url, _ = server
    fetched = json.loads(json.dumps(fetch(Vikunja(url, "good"))))  # as it goes through the file
    lines = await load(fetched, {"admin": "ada"}, replace=False)
    assert "64 tasks" in lines[0] and "70 comments" in lines[0]


def test_fetch_problems(server: tuple[str, dict[str, Any]]) -> None:
    url, data = server
    with pytest.raises(ImportFailed, match="401"):
        fetch(Vikunja(url, "bad"))
    with pytest.raises(ImportFailed, match="https"):
        Vikunja("file:///etc/passwd", "good")
    data["projects"][3]["is_archived"] = True
    with pytest.raises(ImportFailed, match="Sales"):
        fetch(Vikunja(url, "good"))
    data["total"] = 999
    with pytest.raises(ImportFailed, match="changed while"):
        fetch(Vikunja(url, "good"))
