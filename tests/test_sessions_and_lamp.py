import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Address
from pathlib import Path

import pytest
from sqlalchemy import text

from app.config import Settings, get_settings
from app.db import engine, sessionmaker
from app.lamp import Lamp, Light, packets
from app.main import app
from tests.conftest import UTC_ZONE, FakeLamp, NewClient, SignIn, report

YELLOW, ORANGE, CYAN, ICE = "ffc800", "ff4a00", "00e5ff", "b0f0ff"
LAMP = {"enabled": True, "connected": True, "showing": None, "state": "idle"}
HOOK = Path(__file__).parent.parent / "hooks" / "board-hook.py"


async def make_stale() -> None:
    async with engine().begin() as db:
        await db.execute(text("UPDATE claude_sessions SET last_seen_at = now() - interval '3 hours'"))


async def test_the_strip(sign_in: SignIn) -> None:
    ada = await sign_in()
    for session, state in (("a", "idle"), ("b", "working"), ("c", "attention"), ("d", "done")):
        await report(ada, state, session=session)
    strip = (await ada.get("/api/sessions")).json()
    assert [s["state"] for s in strip] == ["attention", "working", "done", "idle"]

    before = {s["session_id"]: s for s in strip}["b"]
    await report(ada, "working", session="b")
    after = {s["session_id"]: s for s in (await ada.get("/api/sessions")).json()}["b"]
    assert after["state_since"] == before["state_since"]
    assert after["last_seen_at"] > before["last_seen_at"]

    await report(ada, "ended", session="b")
    assert [s["session_id"] for s in (await ada.get("/api/sessions")).json()] == ["c", "d", "a"]
    await make_stale()
    assert (await ada.get("/api/sessions")).json() == []


async def test_bad_events_are_refused(sign_in: SignIn) -> None:
    ada = await sign_in()
    key = (await ada.post("/api/keys", json={"name": "k"})).json()["key"]
    good = {"session_id": "s", "state": "idle", "project": "a\x00b", "host": "h"}
    headers = {"Authorization": f"Bearer {key}"}
    assert (await ada.post("/api/session-events", json=good, headers=headers)).status_code == 204
    for bad in ({"state": "dancing"}, {"session_id": ""}, {"project": "x" * 201}):
        response = await ada.post("/api/session-events", json=good | bad, headers=headers)
        assert response.status_code == 422, bad


async def test_the_most_urgent_session_wins(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada = await sign_in()
    await report(ada, "working", session="a")
    assert fake_lamp.colors() == [ORANGE]
    await report(ada, "attention", session="b")
    await report(ada, "working", session="a")  # must not hide "b needs you"
    await report(ada, "done", session="a")
    assert fake_lamp.colors() == [YELLOW]
    await report(ada, "ended", session="b")
    assert fake_lamp.colors() == [CYAN]
    await report(ada, "ended", session="a")
    assert fake_lamp.colors() == [ICE]


async def test_the_switch(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada = await sign_in()
    assert (await ada.get("/api/lamp")).json() == LAMP
    off = await ada.put("/api/lamp", json={"enabled": False})
    assert off.json()["enabled"] is False
    await report(ada, "attention")
    await app.state.lamp.refresh(event=False)
    assert fake_lamp.colors() == []
    # The page still knows what is going on.
    assert (await ada.get("/api/lamp")).json() == LAMP | {"enabled": False, "state": "attention"}
    on = await ada.put("/api/lamp", json={"enabled": True})  # catches up at once
    assert on.json() == LAMP | {"showing": "attention", "state": "attention"}
    assert fake_lamp.colors() == [YELLOW]


async def test_the_status_page(
    sign_in: SignIn, new_client: NewClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada, bob, nobody = await sign_in(), await sign_in("bob", admin=False), new_client()
    assert (await nobody.get("/api/status")).status_code == 404  # off unless someone asks for it

    monkeypatch.setattr(get_settings(), "status_page", True)
    await report(bob, "attention")
    assert (await nobody.get("/api/status")).json() == {"state": "idle"}  # only admins count
    await ada.put("/api/lamp", json={"enabled": False})
    await report(ada, "working", project="secret-name")
    assert (await nobody.get("/api/status")).json() == {"state": "working"}  # and nothing else
    for path in ("/api/lamp", "/api/sessions", "/api/notices"):
        assert (await nobody.get(path)).status_code == 401, path


async def test_only_admins_reach_the_lamp(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    bob = await sign_in("bob", admin=False)
    assert (await bob.get("/api/lamp")).status_code == 403
    assert (await bob.put("/api/lamp", json={"enabled": False})).status_code == 403
    await report(bob, "attention")
    await app.state.lamp.refresh(event=False)
    assert fake_lamp.colors() == []


async def test_a_stale_session_never_lights_the_lamp(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada = await sign_in()
    await report(ada, "working")
    assert fake_lamp.colors() == [ORANGE]
    await make_stale()
    await app.state.lamp.refresh(event=False)  # nobody did anything: leave the lamp alone
    assert fake_lamp.colors() == []


async def test_no_lamp_and_a_lamp_that_fails(sign_in: SignIn, monkeypatch: pytest.MonkeyPatch) -> None:
    ada = await sign_in()
    app.state.lamp = Lamp(None, sessionmaker(), 120, UTC_ZONE)
    await report(ada, "working")
    assert (await ada.get("/api/lamp")).json() == LAMP | {"connected": False, "state": "working"}

    app.state.lamp = lamp = Lamp(IPv4Address("127.0.0.1"), sessionmaker(), 120, UTC_ZONE)

    async def unreachable(_: Light) -> None:
        raise OSError("Network is unreachable")

    monkeypatch.setattr(lamp, "_send", unreachable)
    await report(ada, "attention")  # the report itself must still succeed
    assert lamp.shown is None  # so the next check tries again


def test_packets_match_govee_py() -> None:
    """These exact bytes are known to work on a Govee H6076."""
    assert packets(Light.WORKING) == [
        b'{"msg":{"cmd":"turn","data":{"value":1}}}',
        b'{"msg":{"cmd":"colorwc","data":{"color":{"r":255,"g":74,"b":0},"colorTemInKelvin":0}}}',
    ]


def test_bad_settings_stop_the_app() -> None:
    with pytest.raises(ValueError, match="lamp_ip"):
        Settings(database_url="x", lamp_ip="lamp.local")  # type: ignore[arg-type,call-arg]


# ---- the Claude Code hook ----
def run_hook(
    state: str, config: Path, stdin: str = '{"session_id": "s1", "cwd": "/home/ada/secret-client/demo"}'
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK), state],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=5,
        env=os.environ | {"PROJECTBOARD_HOOK_CONFIG": str(config)},
    )


def test_hook_sends_only_what_it_promises(tmp_path: Path) -> None:
    seen: list[tuple[str, str | None, dict[str, str]]] = []

    class Board(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers["Authorization"], body))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Board)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = tmp_path / "hook.json"
    config.write_text(json.dumps({"url": f"http://127.0.0.1:{server.server_port}/", "key": "pb_x"}))
    done = run_hook("working", config)
    server.shutdown()
    server.server_close()

    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    [(path, authorization, body)] = seen
    assert (path, authorization) == ("/api/session-events", "Bearer pb_x")
    assert set(body) == {"session_id", "state", "project", "host"}
    assert (body["session_id"], body["state"], body["project"]) == ("s1", "working", "demo")


def test_hook_never_disturbs_claude(tmp_path: Path) -> None:
    dead = tmp_path / "dead.json"
    dead.write_text(json.dumps({"url": "http://127.0.0.1:9", "key": "pb_x"}))
    for result in (
        run_hook("working", tmp_path / "missing.json"),
        run_hook("working", dead),
        run_hook("working", dead, stdin="not json"),
        run_hook("dancing", dead),
    ):
        assert (result.returncode, result.stdout) == (0, "")
        assert result.stderr.startswith("board-hook.py: ")
