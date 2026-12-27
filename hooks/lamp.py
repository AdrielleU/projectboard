#!/usr/bin/env python3
"""Turn the lamp notifications on or off for everything: sessions, approvals, alerts and deadlines.

USAGE
  lamp.py off         nothing is sent to the lamp any more; it keeps its last colour
  lamp.py on          the lamp shows the current state at once
  lamp.py status      changes nothing

It is the same switch as on the board's first page. It uses the address and the key that connect-computer.py
saved in ~/.config/projectboard/hook.json (PROJECTBOARD_HOOK_CONFIG names another file). The key must be one
for "Claude: sessions and tasks", made by an admin. Python 3.12 or newer, standard library only. Exit code
0 or 1.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


class Problem(Exception):
    """Something to tell the person as one plain line."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any) -> None:
        return None  # following one would send the key to another address


def ask(enabled: bool | None) -> dict[str, Any]:
    """Read the switch, or set it when `enabled` is given."""
    path = Path(os.environ.get("PROJECTBOARD_HOOK_CONFIG", "~/.config/projectboard/hook.json")).expanduser()
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        url, key = config["url"].rstrip("/"), config["key"]
    except (OSError, ValueError, KeyError):
        raise Problem("This computer is not connected to the board: run connect-computer.py first") from None
    if not url.startswith(("https://", "http://")):
        raise Problem(f'"url" in {path} must start with https:// or http://')
    request = urllib.request.Request(  # noqa: S310  # http(s) only, checked above
        url + "/api/lamp",
        method="GET" if enabled is None else "PUT",
        data=None if enabled is None else json.dumps({"enabled": enabled}).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as answer:
            lamp: dict[str, Any] = json.loads(answer.read(100_000))
            return lamp
    except urllib.error.HTTPError as error:
        reason = {
            401: 'The board refused the key. It must be one for "Claude: sessions and tasks", '
            "and the board must be 0.5.0 or newer",
            403: "Only an admin of the board can do this",
        }.get(error.code, f"The board answered with error {error.code}")
        raise Problem(reason) from None
    except (OSError, ValueError) as error:
        raise Problem(f"Can't reach the board at {url}: {error}") from None


def main() -> int:
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command not in ("on", "off", "status"):
        print(__doc__)
        return 1
    try:
        lamp = ask(None if command == "status" else command == "on")
    except Problem as problem:
        print(f"FAILED: {problem}", file=sys.stderr)
        return 1
    print(f"Lamp notifications: {'on' if lamp['enabled'] else 'off'}. Now: {lamp['state']}.")
    if not lamp["connected"]:
        print("The board has no lamp address (LAMP_IP), so nothing is sent either way.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
