#!/usr/bin/env python3
"""Connect the Claude Code sessions on this computer to the project board.

USAGE
  connect-computer.py https://BOARD-ADDRESS             report the sessions, or give this computer a new key
  connect-computer.py https://BOARD-ADDRESS --tasks     let Claude read and change your tasks, or a new key
  connect-computer.py --undo                            put everything back
  --replace TEXT      also take out every other hook whose command contains TEXT, for example the hooks of
                      a lamp script that would fight the board over the lamp
  --settings FILE     another Claude settings file (default: settings.json in CLAUDE_CONFIG_DIR, or ~/.claude)

REPORT THE SESSIONS
  First make a key on the board: Keys, "Claude sessions on a computer". This asks for it and does not show it.
  1. sends one test report. If the board does not accept it, nothing is changed
  2. saves the address and the key in ~/.config/projectboard/hook.json (mode 600)
  3. keeps a copy of the Claude settings next to them, then adds the board's hooks. Every other hook
     and setting stays, except what --replace names.

TASKS
  First make a key on the board: Keys, "Claude reads and changes your tasks". This asks for it and
  does not show it.
  1. asks the board for its tools. If the board does not accept the key, nothing is changed
  2. saves the key in ~/.config/projectboard/tasks-headers.json (mode 600); Claude reads it there
  3. adds the board to Claude for all your projects, with "claude mcp add-json". The key is not in there

UNDO
  Takes out the board's hooks, puts the replaced ones back, takes the board out of Claude and deletes the
  saved keys. Revoke the keys on the board too.

It never talks to the lamp. Python 3.12 or newer, standard library only. Exit code 0 or 1.
"""

import argparse
import getpass
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
CONFIG = Path("~/.config/projectboard/hook.json").expanduser()  # board-hook.py reads it
REPLACED = CONFIG.with_name("replaced-hooks.json")  # what --undo puts back
TASKS = CONFIG.with_name("tasks-headers.json")  # Claude reads it, see connect_tasks
SERVER = "projectboard"  # the board's name in Claude's list of MCP servers

Hooks = dict[str, list[dict[str, Any]]]


class Problem(Exception):
    """Something to tell the person as one plain line."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any) -> None:
        return None  # following one would send the key to another address


# ---- the board ----
def board_address(text: str) -> str:
    parts = urlsplit(text)
    local = parts.hostname in ("127.0.0.1", "localhost")
    if not parts.hostname or not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise Problem("The address must start with https://")
    if parts.path.strip("/") or parts.query or parts.username:
        raise Problem("Give only the address, like https://board.example.com")
    return f"{parts.scheme}://{parts.netloc}"


def test_report(url: str, key: str) -> None:
    """As a session that has ended: it is not shown on the board and does not change the lamp."""
    body = {
        "session_id": "connection-test",
        "state": "ended",
        "project": "test",
        "host": socket.gethostname(),
    }
    post(url, "/api/session-events", key, body, 204, "Claude sessions on a computer")


def post(url: str, path: str, key: str, body: dict[str, Any], expected: int, purpose: str) -> bytes:
    request = urllib.request.Request(  # noqa: S310  # checked in board_address
        url + path,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
    )
    text = b""
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as answer:
            status, text = answer.status, answer.read(1_000_000)
    except urllib.error.HTTPError as error:
        status = error.code
    except (OSError, ValueError) as error:
        raise Problem(f"Can't reach the board at {url}: {error}") from None
    if status == 401:
        raise Problem(f'The board refused the key. Make one for "{purpose}".')
    if status != expected:
        raise Problem(
            f"{url} answered {status}, unlike the board. Is the address right and the board up to date?"
        )
    return text


def ask_key() -> str:
    key = getpass.getpass("Key from the board (not shown): ").strip()
    if not key.startswith("pb_") or not key.isascii() or not key.isprintable() or " " in key:
        raise Problem("A key starts with pb_ and has no spaces")
    return key


# ---- the settings ----
def is_board(command: str) -> bool:
    return "board-hook.py" in command


def take_out(hooks: Hooks, unwanted: Callable[[str], bool]) -> Hooks:
    """Remove matching commands from `hooks`, and return them in the same shape."""
    taken: Hooks = {}
    for event in list(hooks):
        kept = []
        for group in hooks[event]:
            out = [hook for hook in group["hooks"] if unwanted(hook.get("command", ""))]
            if out:
                taken.setdefault(event, []).append(group | {"hooks": out})
            if stay := [hook for hook in group["hooks"] if hook not in out]:
                kept.append(group | {"hooks": stay})
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    return taken


def put_in(hooks: Hooks, more: Hooks) -> None:
    for event, groups in more.items():
        hooks.setdefault(event, []).extend(groups)


def count(hooks: Hooks) -> int:
    return sum(len(group["hooks"]) for groups in hooks.values() for group in groups)


def replaced() -> Hooks:
    hooks: Hooks = json.loads(REPLACED.read_text(encoding="utf-8")) if REPLACED.exists() else {}
    return hooks


def board_hooks() -> Hooks:
    text = (HERE / "claude-hooks.example.json").read_text(encoding="utf-8")
    hooks: Hooks = json.loads(text.replace("/path/to/projectboard/hooks", str(HERE)))["hooks"]
    return hooks


def read_settings(path: Path) -> dict[str, Any]:
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
        for groups in settings.setdefault("hooks", {}).values():
            for group in groups:
                _ = [hook.get("command") for hook in group["hooks"]]
    except FileNotFoundError:
        raise Problem(f"No Claude settings at {path}. Name them with --settings") from None
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Problem(f"Can't make sense of {path}, so it is left alone: {error!r}") from None
    assert isinstance(settings, dict)  # noqa: S101  # .setdefault worked
    return settings


def write_private(path: Path, value: object, mode: int = 0o600) -> None:
    """All or nothing: Claude must never read half a file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    new = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        with os.fdopen(
            os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
        ) as file:
            file.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
        new.chmod(mode)
        new.replace(path)
    finally:
        new.unlink(missing_ok=True)


def save_settings(path: Path, settings: dict[str, Any], before: bytes) -> None:
    if path.read_bytes() != before:
        raise Problem(f"{path} was changed by something else just now. Nothing was written: run this again")
    copy = path.with_name(f"{path.name}.before-projectboard-{datetime.now():%Y%m%d-%H%M%S-%f}")
    shutil.copy2(path, copy)
    write_private(path, settings, path.stat().st_mode & 0o777)
    print(f"Changed {path}\n  the old one is {copy.name}")


# ---- the commands ----
def connect(url: str, path: Path, replace: str) -> None:
    url = board_address(url)
    before = path.read_bytes() if path.exists() else b""
    settings = read_settings(path)
    key = ask_key()
    test_report(url, key)
    print("The board accepted a test report.")

    hooks: Hooks = settings["hooks"]
    take_out(hooks, is_board)
    old = take_out(hooks, lambda command: bool(replace) and replace in command)
    new = board_hooks()
    put_in(hooks, new)
    write_private(CONFIG, {"url": url, "key": key})
    if old:
        earlier = replaced()
        put_in(earlier, old)
        write_private(REPLACED, earlier)
    if settings == json.loads(before):
        print("The hooks were there already. The key is saved.")
        return
    save_settings(path, settings, before)
    print(f"  {count(new)} board hooks in, {count(old)} other hooks out")


def claude(*args: str) -> subprocess.CompletedProcess[str]:
    program = shutil.which("claude")
    if not program:
        raise Problem("Can't find the claude command, so Claude was not changed")
    return subprocess.run([program, "mcp", *args], capture_output=True, text=True, timeout=60)  # noqa: S603


def connect_tasks(url: str) -> None:
    url = board_address(url)
    key = ask_key()
    question = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    text = post(url, "/api/mcp", key, question, 200, "Claude reads and changes your tasks")
    try:
        tools = json.loads(text)["result"]["tools"]
    except (ValueError, KeyError, TypeError):
        raise Problem(f"{url} did not answer like the board does. Is the address right?") from None
    print(f"The board accepted the key and offers {len(tools)} tools.")

    # The key stays in this file: Claude runs the helper each time it connects.
    write_private(TASKS, {"Authorization": f"Bearer {key}"})
    entry = {"type": "http", "url": url + "/api/mcp", "headersHelper": f"cat {shlex.quote(str(TASKS))}"}
    claude("remove", "--scope", "user", SERVER)  # from an earlier time; fails if there is none
    added = claude("add-json", "--scope", "user", SERVER, json.dumps(entry))
    if added.returncode:
        raise Problem(f"The key is saved, but Claude did not take the board: {added.stderr.strip()}")
    print(f"Claude knows the board as {SERVER}. Sessions that are open now see it after a restart.")


def undo(path: Path) -> None:
    before = path.read_bytes() if path.exists() else b""
    settings = read_settings(path)
    hooks: Hooks = settings["hooks"]
    board = take_out(hooks, is_board)
    old = replaced()
    if board:
        put_in(hooks, old)
        save_settings(path, settings, before)
        print(f"  {count(board)} board hooks out, {count(old)} replaced hooks back in")
    else:
        print("There are no board hooks in the Claude settings.")
    if TASKS.exists():
        TASKS.unlink()  # first: without the key Claude can't get in, whatever happens next
        gone = claude("remove", "--scope", "user", SERVER)
        print(f"{SERVER} is out of Claude." if not gone.returncode else gone.stderr.strip())
    CONFIG.unlink(missing_ok=True)
    REPLACED.unlink(missing_ok=True)
    print("No key is left on this computer. Revoke them on the board too, under Keys.")
    if old:
        print("If those hooks drive the lamp, clear LAMP_IP on the board, or both will fight over it.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("url", nargs="?")
    parser.add_argument("--undo", action="store_true")
    parser.add_argument("--tasks", action="store_true")
    parser.add_argument("--replace", metavar="TEXT", default="")
    folder = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()
    parser.add_argument("--settings", type=Path, default=folder / "settings.json")
    args = parser.parse_args()
    if bool(args.url) == args.undo:
        parser.error("give the board's address, or --undo")
    if args.tasks and (args.undo or args.replace):
        parser.error("--tasks goes with the board's address only")
    try:
        path = args.settings.resolve()  # a link stays a link
        if args.undo:
            undo(path)
        elif args.tasks:
            connect_tasks(args.url)
        else:
            connect(args.url, path, args.replace)
    except (Problem, OSError) as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
