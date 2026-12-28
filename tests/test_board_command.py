"""hooks/board.py against the real board, on a port of its own."""

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from httpx import AsyncClient

from app.main import app
from app.mcp_api import running
from tests.conftest import SignIn
from tests.test_boards import ok
from tests.test_mcp import key

SCRIPT = Path(__file__).parent.parent / "hooks" / "board.py"


@asynccontextmanager
async def served() -> AsyncIterator[str]:
    server = uvicorn.Server(uvicorn.Config(app, port=0, lifespan="off", log_level="error"))
    async with running(app):
        serving = asyncio.create_task(server.serve())
        while not server.started:  # noqa: ASYNC110  # uvicorn has no event for it
            await asyncio.sleep(0.02)
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        server.should_exit = True
        await serving


async def test_the_command(sign_in: SignIn, tmp_path: Path) -> None:
    async with served() as address:
        await everyday_use(await sign_in(), address, tmp_path)


async def everyday_use(ada: AsyncClient, address: str, tmp_path: Path) -> None:
    config = tmp_path / "hook.json"
    config.write_text(json.dumps({"url": address, "key": await key(ada)}))
    link = tmp_path / "board"  # as from ~/.local/bin
    link.symlink_to(SCRIPT)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, link, *args],
            env=os.environ | {"PROJECTBOARD_HOOK_CONFIG": str(config)},
            capture_output=True,
            text=True,
            timeout=20,
        )

    async def board(*args: str, code: int = 0) -> str:
        done = await asyncio.to_thread(run, *args)
        assert done.returncode == code, done.stdout + done.stderr
        return done.stdout + done.stderr

    assert await board("list") == "You are not in an organization yet.\n"
    for name in ("Acme", "Small"):
        assert await board("new-org", name) == f"Made the organization {name}\n"
        await board("new-project", name, "Web")
    await board("new-project", "acme", "Shop")
    assert "Which one? Acme / Web (" in await board("add", "Web", "x", code=1)
    assert "No project" in await board("add", "Nope", "x", code=1)
    first = (await board("add", "Acme / Web", "Fix the login")).split()[1]
    assert await board("add", "shop", "Sell") == "Added: #2 Sell\n"
    assert first == "#1"
    assert await board("comment", "1", "looking") == "Commented on #1\n"
    shown = json.loads(await board("show", "#1"))
    assert [c["body"] for c in shown["comments"]] == ["looking"] and shown["comments"][0]["via"] == "laptop"
    assert await board("done", "1") == "Finished: #1 Fix the login\n"
    assert await board("find", "the", "login") == "#1 [done] Fix the login  (Web)\n"
    assert await board("find", "nothing") == "Nothing found.\n"
    assert "  Web: 0 open" in await board("list") and "  Shop: 1 open" in await board("list")
    await ok(ada.patch("/api/tasks/2", json={"due_on": "2020-01-02"}))
    assert await board("due") == "#2 Sell  (Shop, due 2020-01-02 (late))\n"

    assert await board("waiting") == "Nothing waits for you.\n"
    asks = "Waits for your approval on the board: "
    assert await board("rename", "Acme", "Big") == f"{asks}Rename Acme to Big\n"
    assert (await board("move", "Small", "Acme")).startswith(f"{asks}Move everything in Small (1 project")
    assert (await board("delete", "Small")).startswith(f"{asks}Delete Small")
    assert await board("status-page", "Acme", "off") == f"{asks}Turn off the status page of Acme\n"
    assert len((await board("waiting")).splitlines()) == 4
    assert [o["name"] for o in await ok(ada.get("/api/orgs"))] == ["Acme", "Small"]

    assert "FAILED: You are in no organization" in await board("delete", "Nope", code=1)
    assert "FAILED: 'x' is not a task number" in await board("done", "x", code=1)
    assert "FAILED: No such task" in await board("show", "99", code=1)
    for wrong in ((), ("delete",), ("find",), ("rename", "Acme")):
        assert "USAGE" in await board(*wrong, code=1)
