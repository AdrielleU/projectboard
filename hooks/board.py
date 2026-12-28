#!/usr/bin/env python3
"""Work with the board from the command line, as the person whose key this computer has.

USAGE
  board.py list                        organizations and projects, with their open tasks
  board.py find WORDS                  tasks by number or words
  board.py due                         tasks with a deadline
  board.py show NUMBER                 one task
  board.py add PROJECT TITLE           a new task
  board.py done NUMBER                 finish a task
  board.py comment NUMBER TEXT
  board.py new-org NAME
  board.py new-project ORG NAME

These only ask. Nothing happens until you approve it on the board's first page, with a code from your
authenticator app. Never type the code anywhere else.
  board.py rename ORG NEW-NAME
  board.py move ORG INTO               everything in ORG goes into the organization INTO, and ORG is gone
  board.py delete ORG                  with everything in it
  board.py status-page ORG ADDRESS     shows at /status/ADDRESS, without a login, whether your Claude works
  board.py status-page ORG off
  board.py waiting                     what waits for your approval

PROJECT is a name, a path ("Acme / Web / API") or a number from `list`. People, invites and keys are on the
board's pages only. The computer must be connected to the board (connect-computer.py). Exit code 0 or 1.
"""

import json
import sys
from typing import Any

from connection import Problem, call


def tool(name: str, **arguments: Any) -> Any:
    """The same door that Claude uses for tasks."""
    sent = {"name": name, "arguments": arguments}
    answer = call("/api/mcp", "POST", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": sent})
    if "result" not in answer:
        raise Problem(answer.get("error", {}).get("message", "The board gave a strange answer"))
    text = answer["result"]["content"][0]["text"]
    if answer["result"].get("isError"):
        raise Problem(text.removeprefix(f"Error executing tool {name}: "))
    return json.loads(text)


def number(text: str) -> int:
    if not text.removeprefix("#").isdecimal():
        raise Problem(f"{text!r} is not a task number")
    return int(text.removeprefix("#"))


def project_id(wanted: str) -> int:
    if wanted.isdecimal():
        return int(wanted)
    want = wanted.lower()
    found: dict[int, str] = {}
    for org in tool("list_projects")["orgs"]:
        for project in org["projects"]:
            path = f"{org['org']} / {project['name']}"
            if want in (path.lower(), project["name"].lower(), project["name"].rsplit(" / ", 1)[-1].lower()):
                found[project["id"]] = path
    if len(found) == 1:
        return next(iter(found))
    if not found:
        raise Problem(f"No project is called {wanted!r}. See: list")
    raise Problem(f"Which one? {', '.join(f'{path} ({id_})' for id_, path in found.items())}")


def org_id(name: str) -> int:
    found = [org["id"] for org in tool("list_projects")["orgs"] if org["org"].lower() == name.lower()]
    if len(found) != 1:
        raise Problem(f"{len(found) or 'No'} organizations are called {name!r}")
    return int(found[0])


def line(task: dict[str, Any]) -> str:
    due = f", due {task['due_on']}{' (late)' if task.get('late') else ''}" if task.get("due_on") else ""
    return f"#{task['id']} {'[done] ' if task.get('done') else ''}{task['title']}  ({task['project']}{due})"


def listing() -> str:
    lines = []
    for org in tool("list_projects")["orgs"]:
        lines.append(f"{org['org']} ({org['your_role']})")
        for project in org["projects"]:
            still = project["total"] - project.get("done", 0)
            lines.append(f"  {project['name']}: {still} open  ({project['id']})")
    return "\n".join(lines) or "You are not in an organization yet."


def finish(task: int) -> str:
    project = tool("get_project", project_id=tool("get_task", task_id=task)["project_id"])
    column = next(column["name"] for column in project["columns"] if column["finished"])
    done = tool("update_task", task_id=task, column=column)
    return f"Finished: #{task} {done['title']}"


def request(change: str, org: str, **more: str) -> str:
    asked = call("/api/approvals", "POST", {"change": change, "org": org, **more})
    return f"Waits for your approval on the board: {asked['text']}"


def run(arguments: list[str]) -> str | None:
    match arguments:
        case ["list"]:
            return listing()
        case ["find", *words] if words:
            return (
                "\n".join(map(line, tool("search_tasks", text=" ".join(words))["tasks"])) or "Nothing found."
            )
        case ["due"]:
            return "\n".join(map(line, tool("list_deadlines")["tasks"])) or "No open task has a deadline."
        case ["show", task]:
            return json.dumps(tool("get_task", task_id=number(task)), indent=2, ensure_ascii=False)
        case ["add", project, title]:
            made = tool("create_task", project_id=project_id(project), title=title)
            return f"Added: #{made['id']} {made['title']}"
        case ["done", task]:
            return finish(number(task))
        case ["comment", task, text]:
            tool("add_comment", task_id=number(task), body=text)
            return f"Commented on #{number(task)}"
        case ["new-org", name]:
            call("/api/orgs", "POST", {"name": name})
            return f"Made the organization {name}"
        case ["new-project", org, name]:
            call(f"/api/orgs/{org_id(org)}/projects", "POST", {"name": name})
            return f"Made the project {name} in {org}"
        case ["rename", org, name]:
            return request("rename", org, new_name=name)
        case ["move", org, into]:
            return request("move", org, into=into)
        case ["delete", org]:
            return request("delete", org)
        case ["status-page", org, address]:
            return request("status", org, address="" if address == "off" else address)
        case ["waiting"]:
            return "\n".join(f"- {r['text']}" for r in call("/api/approvals")) or "Nothing waits for you."
    return None


def main() -> int:
    try:
        said = run(sys.argv[1:])
    except Problem as problem:
        print(f"FAILED: {problem}", file=sys.stderr)
        return 1
    print(said or __doc__)
    return 0 if said else 1


if __name__ == "__main__":
    sys.exit(main())
