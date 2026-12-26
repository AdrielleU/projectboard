"""hooks/connect-computer.py, run as a person would, with its own home folder and a stand-in board."""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

HOOKS = Path(__file__).parent.parent / "hooks"
KEY = "pb_right-key"
SESSIONS_ONLY = "pb_sessions-only"

LAMP: dict[str, Any] = {
    "type": "command",
    "command": 'python3 "/x/lamp.py" hook working || true',
    "timeout": 3,
}
QUEUE: dict[str, Any] = {"type": "command", "command": "/x/ai-queue.py hook"}
SETTINGS: dict[str, Any] = {
    "permissions": {"defaultMode": "auto"},
    "hooks": {
        "UserPromptSubmit": [{"hooks": [LAMP]}],
        "PreToolUse": [
            {"matcher": "AskUserQuestion", "hooks": [LAMP]},
            {"matcher": "Bash", "hooks": [QUEUE, LAMP]},
        ],
    },
    "note": "é stays",
}


class Board(BaseHTTPRequestHandler):
    seen: list[dict[str, str]] = []  # noqa: RUF012  # emptied for each test
    moved_to = ""

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tasks = self.path == "/api/mcp"
        if not tasks:
            self.seen.append(body)
        if self.moved_to:
            self.send_response(302)
            self.send_header("Location", self.moved_to)
        elif self.headers["Authorization"] not in (
            f"Bearer {KEY}",
            *[f"Bearer {SESSIONS_ONLY}"] * (not tasks),
        ):
            self.send_response(401)
        elif tasks:
            assert body["method"] == "tools/list"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"jsonrpc": "2.0", "id": 1, "result": {"tools": [{}, {}]}}')
            return
        else:
            self.send_response(204)
        self.end_headers()

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def board() -> Iterator[str]:
    Board.seen, Board.moved_to = [], ""
    server = HTTPServer(("127.0.0.1", 0), Board)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


CLAUDE = """#!/bin/sh
printf '%s\\n' "$@" >>"$HOME/claude-calls"
[ "$2" = add-json ] && [ -e "$HOME/claude-refuses" ] && { echo "not today" >&2; exit 1; }
exit 0
"""


class Computer:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.settings = home / "claude" / "settings.json"
        self.saved = home / ".config" / "projectboard"
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps(SETTINGS))
        self.settings.chmod(0o640)
        self.programs = home / "bin"
        self.programs.mkdir()
        (self.programs / "claude").write_text(CLAUDE)
        (self.programs / "claude").chmod(0o755)

    def run(self, *args: str, key: str = KEY) -> subprocess.CompletedProcess[str]:
        env = os.environ | {
            "HOME": str(self.home),
            "CLAUDE_CONFIG_DIR": str(self.settings.parent),
            "PATH": f"{self.programs}:/usr/bin:/bin",  # never the real claude
        }
        result = subprocess.run(
            [sys.executable, str(HOOKS / "connect-computer.py"), *args],
            input=key + "\n",
            capture_output=True,
            text=True,
            timeout=20,
            env=env,
            start_new_session=True,  # no terminal, so the key is read from `input`
        )
        assert key not in result.stdout + result.stderr
        return result

    def now(self) -> Any:
        return json.loads(self.settings.read_text())

    def claude_calls(self) -> list[str]:
        calls = self.home / "claude-calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def commands(self) -> list[str]:
        return [h["command"] for groups in self.now()["hooks"].values() for g in groups for h in g["hooks"]]

    def copies(self) -> list[Path]:
        return sorted(self.settings.parent.glob("settings.json.before-*"))


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path)


def test_connect_and_undo(computer: Computer, board: str) -> None:
    done = computer.run(board + "/", "--replace", "lamp.py")
    assert done.returncode == 0, done.stderr
    assert "10 board hooks in, 3 other hooks out" in done.stdout
    assert [(event["state"], event["session_id"]) for event in Board.seen] == [("ended", "connection-test")]

    commands = computer.commands()
    assert not any("lamp.py" in command for command in commands)
    assert commands.count(QUEUE["command"]) == 1 and len(commands) == 11
    assert sum(f'"{HOOKS.resolve()}/board-hook.py"' in command for command in commands) == 10
    assert {k: v for k, v in computer.now().items() if k != "hooks"} == {
        k: v for k, v in SETTINGS.items() if k != "hooks"
    }
    assert computer.settings.stat().st_mode & 0o777 == 0o640
    config = computer.saved / "hook.json"
    assert json.loads(config.read_text()) == {"url": board, "key": KEY}
    assert config.stat().st_mode & 0o777 == 0o600
    [copy] = computer.copies()
    assert json.loads(copy.read_text()) == SETTINGS

    # The hook itself works with what was saved.
    subprocess.run(
        [sys.executable, str(HOOKS / "board-hook.py"), "working"],
        input=json.dumps({"session_id": "s1", "cwd": "/a/demo"}),
        text=True,
        check=True,
        timeout=5,
        env=os.environ | {"HOME": str(computer.home)},
    )
    assert Board.seen[-1]["state"] == "working"

    settings = computer.now()
    settings["added"] = "after connecting"
    computer.settings.write_text(json.dumps(settings))
    undone = computer.run("--undo")
    assert undone.returncode == 0 and "3 replaced hooks back in" in undone.stdout
    assert computer.now()["added"] == "after connecting"  # not just the old copy put back
    assert sorted(computer.commands()) == sorted([LAMP["command"]] * 3 + [QUEUE["command"]])
    assert list(computer.saved.iterdir()) == []
    assert len(computer.copies()) == 2 and json.loads(computer.copies()[0].read_text()) == SETTINGS


def test_a_new_key_keeps_the_way_back(computer: Computer, board: str) -> None:
    computer.run(board, "--replace", "lamp.py")
    first = computer.settings.read_bytes()
    again = computer.run(board)
    assert "there already" in again.stdout
    assert computer.settings.read_bytes() == first and len(computer.copies()) == 1
    assert "3 replaced hooks back in" in computer.run("--undo").stdout
    assert computer.run("--undo").returncode == 0  # a second time does no harm
    assert len(computer.commands()) == 4


def test_other_hooks_stay_unless_named(computer: Computer, board: str) -> None:
    assert "0 other hooks out" in computer.run(board).stdout
    assert len(computer.commands()) == 14
    computer.run(board, "--replace", "lamp.py")
    computer.run(board, "--replace", "ai-queue")
    assert len(computer.commands()) == 10
    assert "4 replaced hooks back in" in computer.run("--undo").stdout


def test_nothing_changes_when_it_fails(computer: Computer, board: str) -> None:
    before = computer.settings.read_bytes()

    def fails(*args: str, says: str, key: str = KEY) -> None:
        result = computer.run(*args, key=key)
        assert result.returncode != 0 and says in result.stderr, result.stderr
        assert computer.settings.read_bytes() == before
        assert not computer.saved.exists() and not computer.copies()

    fails(board, key="pb_wrong", says="refused the key")
    fails(board, key="not-a-key", says="starts with pb_")
    fails("http://127.0.0.1:9", says="Can't reach the board")
    fails("http://board.example", says="https://")
    fails(board + "/keys", says="only the address")
    fails(says="address, or --undo")
    fails(board, "--settings", str(computer.home / "none.json"), says="No Claude settings")

    Board.seen, Board.moved_to = [], f"{board}/elsewhere"
    fails(board, says="answered 302")
    assert len(Board.seen) == 1  # the key was not sent on


@pytest.mark.parametrize("text", ["{", "[]", '{"hooks": {"Stop": [{}]}}', '{"hooks": []}'])
def test_strange_settings_are_left_alone(computer: Computer, board: str, text: str) -> None:
    computer.settings.write_text(text)
    result = computer.run(board)
    assert result.returncode == 1 and "left alone" in result.stderr
    assert computer.settings.read_text() == text and Board.seen == []


def test_a_linked_settings_file_stays_a_link(computer: Computer, board: str) -> None:
    real = computer.home / "dotfiles.json"
    computer.settings.rename(real)
    computer.settings.symlink_to(real)
    assert computer.run(board).returncode == 0
    assert computer.settings.is_symlink() and "board-hook.py" in real.read_text()


def test_tasks(computer: Computer, board: str) -> None:
    done = computer.run(board)
    assert done.returncode == 0 and "Claude can work on your tasks" in done.stdout, done.stderr
    calls = computer.claude_calls()
    assert not any(KEY in call for call in calls)  # other users of the computer can see command lines
    entry = json.loads(calls[-1])
    assert calls[-6:-1] == ["mcp", "add-json", "--scope", "user", "projectboard"]
    assert entry["url"] == f"{board}/api/mcp"
    # What Claude gets when it runs the helper.
    helper = subprocess.run(["/bin/sh", "-c", entry["headersHelper"]], capture_output=True, check=True)
    assert json.loads(helper.stdout) == {"Authorization": f"Bearer {KEY}"}
    assert {file.stat().st_mode & 0o777 for file in computer.saved.iterdir()} == {0o600}

    undone = computer.run("--undo")
    assert undone.returncode == 0 and "projectboard is out of Claude" in undone.stdout
    assert computer.claude_calls()[-5:] == ["mcp", "remove", "--scope", "user", "projectboard"]
    assert list(computer.saved.iterdir()) == []


def test_a_key_for_sessions_only(computer: Computer, board: str) -> None:
    done = computer.run(board, key=SESSIONS_ONLY)
    assert done.returncode == 0 and "can't see your tasks" in done.stdout
    assert computer.claude_calls() == []
    assert [file.name for file in computer.saved.iterdir()] == ["hook.json"]
    # From everything to sessions only: the stronger key does not stay behind.
    computer.run(board)
    assert (computer.saved / "tasks-headers.json").exists()
    assert "out of Claude" in computer.run(board, key=SESSIONS_ONLY).stdout
    assert [file.name for file in computer.saved.iterdir()] == ["hook.json"]


def test_claude_does_not_take_the_tasks(computer: Computer, board: str) -> None:
    (computer.home / "claude-refuses").touch()
    refused = computer.run(board)
    assert refused.returncode == 1 and "not today" in refused.stderr
    assert "10 board hooks in" in refused.stdout  # the sessions report all the same

    (computer.programs / "claude").unlink()
    missing = computer.run(board)
    assert missing.returncode == 1 and "Can't find the claude command" in missing.stderr
