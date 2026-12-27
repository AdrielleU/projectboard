"""hooks/lamp.py against a stand-in board, and the real board's answer to its key."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from tests.conftest import FakeLamp, SignIn, report

SCRIPT = Path(__file__).parent.parent / "hooks" / "lamp.py"


async def test_a_computers_key_works_the_switch(sign_in: SignIn, fake_lamp: FakeLamp) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)

    async def bearer(purpose: str, *, admin: bool = True) -> dict[str, str]:
        made = await (ada if admin else bob).post("/api/keys", json={"name": "pc", "purpose": purpose})
        return {"Authorization": f"Bearer {made.json()['key']}"}

    right = await bearer("tasks")
    off = await ada.put("/api/lamp", json={"enabled": False}, headers=right)
    assert off.json()["enabled"] is False
    await report(ada, "attention")
    assert fake_lamp.colors() == []
    assert (await ada.get("/api/lamp", headers=right)).json()["state"] == "attention"

    for headers, expected in (
        (await bearer("sessions"), 401),
        (await bearer("notices"), 401),
        (await bearer("tasks", admin=False), 403),
        ({"Authorization": "Bearer pb_wrong"}, 401),  # a wrong key is not saved by a good login
    ):
        answer = await ada.put("/api/lamp", json={"enabled": True}, headers=headers)
        assert answer.status_code == expected
    assert (await ada.get("/api/lamp")).json()["enabled"] is False


class Board(BaseHTTPRequestHandler):
    enabled = True

    def do_GET(self) -> None:
        if self.headers["Authorization"] != "Bearer pb_right" or self.path != "/api/lamp":
            self.send_response(401)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(
            json.dumps(
                {"enabled": Board.enabled, "connected": True, "showing": None, "state": "done"}
            ).encode()
        )

    def do_PUT(self) -> None:
        Board.enabled = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["enabled"]
        self.do_GET()

    def log_message(self, *_: object) -> None:
        pass


def lamp(config: Path, *args: str) -> tuple[int, str]:
    done = subprocess.run(
        [sys.executable, SCRIPT, *args],
        env=os.environ | {"PROJECTBOARD_HOOK_CONFIG": str(config)},
        capture_output=True,
        text=True,
        timeout=20,
    )
    return done.returncode, done.stdout + done.stderr


def test_the_command(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    server = HTTPServer(("127.0.0.1", 0), Board)
    request.addfinalizer(server.server_close)
    request.addfinalizer(server.shutdown)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = tmp_path / "hook.json"
    assert "not connected" in lamp(config, "off")[1]

    config.write_text(json.dumps({"url": f"http://127.0.0.1:{server.server_port}", "key": "pb_right"}))
    assert lamp(config, "status") == (0, "Lamp notifications: on. Now: done.\n")
    assert lamp(config, "off") == (0, "Lamp notifications: off. Now: done.\n")
    assert lamp(config, "status") == (0, "Lamp notifications: off. Now: done.\n")
    assert lamp(config, "on") == (0, "Lamp notifications: on. Now: done.\n")
    for wrong in ((), ("maybe",), ("off", "now")):
        code, said = lamp(config, *wrong)
        assert code == 1 and "USAGE" in said

    config.write_text(json.dumps({"url": f"http://127.0.0.1:{server.server_port}", "key": "pb_wrong"}))
    code, said = lamp(config, "off")
    assert code == 1 and "refused the key" in said and "pb_wrong" not in said
