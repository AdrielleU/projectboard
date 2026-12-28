"""How the commands in this folder talk to the board: with the address and the key that connect-computer.py
saved in ~/.config/projectboard/hook.json (PROJECTBOARD_HOOK_CONFIG names another file). The key must be one
for "Claude: sessions and tasks". Python 3.12 or newer, standard library only.
"""

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


class Problem(Exception):
    """Something to tell the person as one plain line."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any) -> None:
        return None  # following one would send the key to another address


def reason(error: urllib.error.HTTPError) -> str:
    if error.code == 401:
        return 'The board refused the key. It must be one for "Claude: sessions and tasks"'
    try:
        detail = json.loads(error.read(10_000))["detail"]
    except (OSError, ValueError, KeyError, TypeError):
        detail = None
    return detail if isinstance(detail, str) else f"The board answered with error {error.code}"


def call(path: str, method: str = "GET", body: dict[str, Any] | None = None) -> Any:
    file = Path(os.environ.get("PROJECTBOARD_HOOK_CONFIG", "~/.config/projectboard/hook.json")).expanduser()
    try:
        config = json.loads(file.read_text(encoding="utf-8"))
        url, key = config["url"].rstrip("/"), config["key"]
    except (OSError, ValueError, KeyError):
        raise Problem("This computer is not connected to the board: run connect-computer.py first") from None
    if not url.startswith(("https://", "http://")):
        raise Problem(f'"url" in {file} must start with https:// or http://')
    request = urllib.request.Request(  # noqa: S310  # http(s) only, checked above
        url + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",  # /api/mcp wants both named
        },
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as answer:
            return json.loads(answer.read(5_000_000))
    except urllib.error.HTTPError as error:
        raise Problem(reason(error)) from None
    except (OSError, ValueError) as error:
        raise Problem(f"Can't reach the board at {url}: {error}") from None
