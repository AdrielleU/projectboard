#!/usr/bin/env python3
"""Tell the board what a Claude Code session is doing.

USAGE   board-hook.py working | done | attention | idle | ended     (hook JSON on stdin)
CONFIG  ~/.config/projectboard/hook.json, mode 600: {"url": "https://board.example", "key": "pb_..."}
        (PROJECTBOARD_HOOK_CONFIG names another file)

It sends the session ID, the state, the folder's name and this computer's name. Never the prompt,
the answers or the full path. It can't hold Claude up: it gives up after 1 second, prints nothing
on stdout and always exits 0. Python 3.12 or newer, standard library only.
"""

import contextlib
import json
import os
import signal
import socket
import sys
import urllib.request
from pathlib import Path
from typing import NoReturn

STATES = ("working", "done", "attention", "idle", "ended")
LIMIT = 1.0  # seconds


def give_up(*_: object) -> NoReturn:
    raise TimeoutError(f"gave up after {LIMIT:g} second")


def report(state: str) -> None:
    if state not in STATES:
        raise ValueError(f"the state must be one of: {', '.join(STATES)}")
    path = Path(os.environ.get("PROJECTBOARD_HOOK_CONFIG", "~/.config/projectboard/hook.json")).expanduser()
    config = json.loads(path.read_text(encoding="utf-8"))
    if not config["url"].startswith(("https://", "http://")):
        raise ValueError('"url" must start with https:// or http://')
    hook = json.load(sys.stdin)
    body = {
        "session_id": hook["session_id"],
        "state": state,
        "project": Path(hook.get("cwd") or "").name[:200] or "unknown",
        "host": socket.gethostname()[:100],
    }
    request = urllib.request.Request(  # noqa: S310  # http(s) only, checked above
        config["url"].rstrip("/") + "/api/session-events",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {config['key']}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=LIMIT):  # noqa: S310
        pass


def main() -> int:
    # Exit code 2 from a hook can block a prompt, so nothing may escape from here.
    with contextlib.suppress(BaseException):
        signal.signal(signal.SIGALRM, give_up)
        signal.setitimer(signal.ITIMER_REAL, LIMIT)
        try:
            report(sys.argv[1] if len(sys.argv) > 1 else "")
        except Exception as error:
            print(f"board-hook.py: {error}", file=sys.stderr)  # seen only with `claude --debug`
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
