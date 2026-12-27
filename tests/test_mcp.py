"""Claude's way to the tasks, spoken to as Claude does: JSON-RPC over HTTP with a key."""

import json
from typing import Any

import pytest
from httpx import AsyncClient, Response

from app.main import app
from app.mcp_api import running
from tests.conftest import NewClient, SignIn
from tests.test_boards import columns, ok, org, project, task


class Claude:
    def __init__(self, client: AsyncClient, key: str) -> None:
        self.client = client
        self.headers = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}

    async def send(self, method: str, **params: Any) -> Response:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return await self.client.post("/api/mcp", json=body, headers=self.headers)

    async def call(self, tool: str, **arguments: Any) -> tuple[bool, str]:
        result = (await ok(self.send("tools/call", name=tool, arguments=arguments)))["result"]
        return result.get("isError", False), result["content"][0]["text"]

    async def use(self, tool: str, **arguments: Any) -> Any:
        failed, text = await self.call(tool, **arguments)
        assert not failed, text
        return json.loads(text)

    async def refused(self, tool: str, says: str, **arguments: Any) -> None:
        failed, text = await self.call(tool, **arguments)
        assert failed and says in text, text


async def key(owner: AsyncClient, purpose: str = "tasks") -> str:
    made = await ok(owner.post("/api/keys", json={"name": "laptop", "purpose": purpose}))
    return str(made["key"])


async def test_connecting(sign_in: SignIn, new_client: NewClient) -> None:
    ada = await sign_in()
    right = await key(ada)
    async with running(app):
        hello = await ok(
            Claude(new_client(), right).send(
                "initialize",
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo={"name": "test", "version": "1"},
            )
        )
        assert hello["result"]["serverInfo"]["name"] == "projectboard"
        tools = (await ok(Claude(new_client(), right).send("tools/list")))["result"]["tools"]
        assert {t["name"] for t in tools if not t["annotations"]["readOnlyHint"]} == {
            "create_task",
            "update_task",
            "add_comment",
            "ask_org_change",
        }
        assert len(tools) == 9 and not any("ctx" in t["inputSchema"]["properties"] for t in tools)

        for wrong in ("", "pb_wrong", await key(ada, "sessions"), await key(ada, "notices")):
            assert (await Claude(new_client(), wrong).send("tools/list")).status_code == 401
        # A login cookie is not a key, and a tasks key opens nothing else.
        assert (await Claude(ada, "").send("tools/list")).status_code == 401
        bearer = {"Authorization": f"Bearer {right}"}
        assert (await new_client().get("/api/orgs", headers=bearer)).status_code == 401
        assert (await new_client().post("/api/keys", json={"name": "x"}, headers=bearer)).status_code == 401
        notice = {"ref": "r", "kind": "alert", "title": "t"}
        assert (await new_client().put("/api/notices", json=notice, headers=bearer)).status_code == 401
        # Except for the sessions, so that a computer needs one key.
        event = {"session_id": "s1", "state": "working", "project": "demo", "host": "pc"}
        assert (await new_client().post("/api/session-events", json=event, headers=bearer)).status_code == 204
        assert [s["session_id"] for s in await ok(ada.get("/api/sessions"))] == ["s1"]
        assert (await new_client().get("/api/mcp", headers=bearer)).status_code == 405
        from_elsewhere = bearer | {"Origin": "https://evil.example"}
        assert (await new_client().post("/api/mcp", json={}, headers=from_elsewhere)).status_code == 403

        [mine] = [k for k in await ok(ada.get("/api/keys")) if k["purpose"] == "tasks"]
        assert mine["last_used_at"]
        await ok(ada.delete(f"/api/keys/{mine['id']}"))
        assert (await Claude(new_client(), right).send("tools/list")).status_code == 401


async def test_working_on_tasks(sign_in: SignIn, new_client: NewClient) -> None:
    ada = await sign_in()
    await org("ada")
    top = await project(ada, "Top")
    web = await project(ada, "Web", parent=top)
    old = await task(ada, web, "Old one")
    async with running(app):
        claude = Claude(new_client(), await key(ada))
        [acme] = (await claude.use("list_projects"))["orgs"]
        assert acme["org"] == "Acme" and acme["your_role"] == "admin"
        assert acme["projects"] == [
            {"id": top, "name": "Top", "total": 1},
            {"id": web, "name": "Top / Web", "total": 1},
        ]

        made = await claude.use(
            "create_task",
            project_id=web,
            title="Fix the login",
            description="It **fails**",
            column="doing",
            parent_id=old,
            priority=3,
            due_on="2020-01-02",
            assignee="ada",
            labels=["Bug", "web"],
        )
        number = made["id"]
        assert made["column"] == "Doing" and made["parent"] == f"#{old} Old one" and made["late"]
        assert (made["priority"], made["due_on"], made["assignee"]) == (3, "2020-01-02", "ada")
        assert sorted(made["labels"]) == ["Bug", "web"] and made["created_by"] == "Ada"

        board = await claude.use("get_project", project_id=web)
        assert board["name"] == "Top / Web" and board["people"] == ["ada"]
        assert [(c["name"], c["finished"], len(c["tasks"])) for c in board["columns"]] == [
            ("To-Do", False, 1),
            ("Doing", False, 1),
            ("Done", True, 0),
        ]
        assert board["columns"][0]["tasks"] == [{"id": old, "title": "Old one", "subtasks": "0 of 1 done"}]
        assert [t["id"] for t in (await claude.use("search_tasks", text="login fix"))["tasks"]] == [number]
        assert [t["id"] for t in (await claude.use("search_tasks", text=f"#{old}"))["tasks"]] == [old]
        assert [t["id"] for t in (await claude.use("list_deadlines"))["tasks"]] == [number]

        # Only what is given changes.
        await claude.use("add_comment", task_id=number, body="Found it")
        done = await claude.use("update_task", task_id=number, column="Done", labels=[], clear=["due_on"])
        assert done["column"] == "Done" and done["done_at"]
        assert "labels" not in done and "due_on" not in done
        assert done["description"] == "It **fails**" and done["priority"] == 3 and done["assignee"] == "ada"
        [comment] = done["comments"]
        assert (comment["author"], comment["via"], comment["body"]) == ("Ada", "laptop", "Found it")

    seen = await ok(ada.get(f"/api/tasks/{number}"))
    assert seen["done_at"] and seen["comments"][0]["via"] == "laptop"
    await ok(ada.post(f"/api/tasks/{number}/comments", json={"body": "mine"}))
    assert (await ok(ada.get(f"/api/tasks/{number}")))["comments"][1]["via"] is None


async def test_mistakes_change_nothing(sign_in: SignIn, new_client: NewClient) -> None:
    ada = await sign_in()
    await org("ada")
    web = await project(ada)
    a, b = await task(ada, web, "a"), await task(ada, web, "b")
    async with running(app):
        claude = Claude(new_client(), await key(ada))
        before = await ok(ada.get(f"/api/tasks/{a}"))
        await claude.refused(
            "update_task", "It has: To-Do, Doing, Done", task_id=a, title="x", column="Later"
        )
        await claude.refused("update_task", "in this org", task_id=a, title="x", assignee="nobody")
        await claude.refused("update_task", "priority", task_id=a, title="x", priority=9)
        await claude.refused("update_task", "due_on", task_id=a, title="x", due_on="tomorrow")
        await claude.refused("update_task", "not both", task_id=a, due_on="2020-01-02", clear=["due_on"])
        await claude.refused("update_task", "title", task_id=a, title=" ")
        await claude.refused("create_task", "in this org", project_id=web, title="c", assignee="nobody")
        await claude.refused("get_task", "No such task", task_id=999)
        await claude.refused("get_task", "less than", task_id=2**40)
        await claude.refused("delete_task", "nknown tool", task_id=a)
        assert await ok(ada.get(f"/api/tasks/{a}")) == before

        # "Moving" it to where it is does not reorder the column.
        await claude.use("update_task", task_id=a, column="To-Do")
    board = await ok(ada.get(f"/api/projects/{web}"))
    assert [card["id"] for card in board["cards"]] == [a, b]


@pytest.mark.parametrize("role", ["none", "read", "write"])
async def test_claude_may_do_what_its_person_may(sign_in: SignIn, new_client: NewClient, role: str) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await org("ada")
    await org("bob", role=role)
    web = await project(ada)
    secret = await task(ada, web, "secret")
    assert await columns(ada, web)
    async with running(app):
        claude = Claude(new_client(), await key(bob))
        reads: list[tuple[str, dict[str, Any]]] = [
            ("get_project", {"project_id": web}),
            ("get_task", {"task_id": secret}),
        ]
        writes: list[tuple[str, dict[str, Any]]] = [
            ("create_task", {"project_id": web, "title": "x"}),
            ("update_task", {"task_id": secret, "title": "x"}),
            ("add_comment", {"task_id": secret, "body": "x"}),
        ]
        for tool, arguments in reads + writes:
            if role == "none":
                await claude.refused(tool, "No such", **arguments)
            elif role == "read" and (tool, arguments) in writes:
                await claude.refused(tool, "needs the write role", **arguments)
            else:
                await claude.use(tool, **arguments)
        if role == "none":
            assert await claude.use("list_projects") == {"orgs": []}
            assert await claude.use("search_tasks", text="secret") == {"tasks": []}
