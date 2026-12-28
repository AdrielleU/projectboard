#!/usr/bin/env python3
"""Turn the lamp notifications on or off for everything: sessions, approvals, alerts and deadlines.

USAGE
  lamp.py off         nothing is sent to the lamp any more; it keeps its last colour
  lamp.py on          the lamp shows the current state at once
  lamp.py status      changes nothing

It is the same switch as on the board's first page. The computer must be connected to the board
(connect-computer.py) with an admin's key. Exit code 0 or 1.
"""

import sys

from connection import Problem, call


def main() -> int:
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command not in ("on", "off", "status"):
        print(__doc__)
        return 1
    try:
        lamp = (
            call("/api/lamp")
            if command == "status"
            else call("/api/lamp", "PUT", {"enabled": command == "on"})
        )
    except Problem as problem:
        print(f"FAILED: {problem}", file=sys.stderr)
        return 1
    print(f"Lamp notifications: {'on' if lamp['enabled'] else 'off'}. Now: {lamp['state']}.")
    if not lamp["connected"]:
        print("The board has no lamp address (LAMP_IP), so nothing is sent either way.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
