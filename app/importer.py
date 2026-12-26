"""Copy Vikunja into the board, in two steps. Vikunja itself is only read.

    python -m app.importer fetch https://VIKUNJA data/vikunja.json
    python -m app.importer load data/vikunja.json --user admin=ada [--replace]

fetch  asks for a Vikunja API token (read rights are enough) and saves everything it can see in one
       file, mode 600.
load   writes that file into the board in one transaction, then compares the counts. If anything is
       off, nothing is saved. Task and project numbers stay the same, so "#308" stays "#308".
       --user OLD=NEW   which board user a Vikunja user becomes; needed for everyone who appears
       --replace        first deletes every org, project and task on the board. People, keys and who
                        is in which org stay.

Top-level Vikunja projects become orgs. Every admin on the board becomes an admin of each org; add
others with `python -m app.cli set-member`.

What the board has no place for (repeats, reminders, extra assignees or parents, attachments, start
and end dates) is printed, and repeats and reminders are also written into the task's description.
"""

import argparse
import asyncio
import getpass
import json
import os
import sys
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, insert, select, text

from app.config import get_settings
from app.db import engine, sessionmaker
from app.models import Comment, Label, Org, OrgMember, Project, Status, Task, User, task_labels
from app.schema import many_lines, one_line

Json = dict[str, Any]
OBJECTIVE = "objective"  # vikunja-assist marks objectives with this label
COMMENTS_EMBEDDED = 50  # Vikunja puts no more than this many comments in a task


class ImportFailed(Exception):
    """A problem to show as one plain line."""


# ---- fetch ----
class Vikunja:
    def __init__(self, url: str, token: str) -> None:
        if not url.startswith(("https://", "http://")):
            raise ImportFailed("The address must start with https:// or http://")
        self._root = url.rstrip("/") + "/api/v2"
        self._token = token

    def _get(self, path: str, **query: object) -> Json:
        request = urllib.request.Request(  # noqa: S310  # http(s) only, checked above
            f"{self._root}{path}?{urllib.parse.urlencode(query, doseq=True)}",
            headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                data: Json = json.load(response)
                return data
        except OSError as error:
            raise ImportFailed(f"GET {path}: {error}") from None

    def every(self, path: str, **query: object) -> list[Json]:
        items: list[Json] = []
        page = 1
        while True:
            answer = self._get(path, page=page, per_page=50, **query)
            items += answer["items"] or []
            if page >= answer["total_pages"]:
                break
            page += 1
        if len({item["id"] for item in items}) != answer["total"]:
            raise ImportFailed(f"{path} changed while it was being read. Run fetch again.")
        return items


def board_view(project: Json) -> Json:
    views = [view for view in project["views"] if view["view_kind"] == "kanban"]
    if not views:
        raise ImportFailed(f"Project {project['title']!r} has no kanban view")
    first: Json = min(views, key=lambda view: view["position"])
    return first


def fetch(vikunja: Vikunja) -> Json:
    projects = vikunja.every("/projects", is_archived="true", format="markdown")
    if archived := [p["title"] for p in projects if p["is_archived"]]:
        raise ImportFailed(f"Vikunja leaves out tasks of archived projects. Unarchive first: {archived}")
    buckets = {
        p["id"]: vikunja.every(f"/projects/{p['id']}/views/{board_view(p)['id']}/buckets") for p in projects
    }
    tasks = vikunja.every("/tasks", format="markdown", expand=["buckets", "comments"], sort_by="id")
    for task in tasks:
        if len(task.get("comments") or []) >= COMMENTS_EMBEDDED:
            task["comments"] = vikunja.every(f"/tasks/{task['id']}/comments", format="markdown")
    return {"projects": projects, "buckets": buckets, "tasks": tasks}


# ---- load ----
def when(value: str | None) -> datetime | None:
    """Vikunja writes "never" as the year 1."""
    return None if not value or value.startswith("0001-") else datetime.fromisoformat(value)


def left_out(task: Json) -> list[str]:
    """What the board can't store, in words."""
    notes = []
    if task.get("repeat_mode") == 1:
        notes.append("repeats every month")
    elif task.get("repeat_after"):
        notes.append(f"repeats every {task['repeat_after'] / 86400:g} days")
    notes += [f"reminder at {reminder['reminder']}" for reminder in task.get("reminders") or []]
    for field in ("start_date", "end_date"):
        if value := when(task.get(field)):
            notes.append(f"{field.replace('_', ' ')} {value.date()}")
    return notes


async def load(data: Json, people: dict[str, str], *, replace: bool) -> list[str]:
    """Returns the lines to print."""
    projects: dict[int, Json] = {p["id"]: p for p in data["projects"]}
    tasks: list[Json] = data["tasks"]
    task_project = {t["id"]: t["project_id"] for t in tasks}
    lines: list[str] = []

    def root(project_id: int) -> int:
        while projects[project_id]["parent_project_id"] in projects:
            project_id = projects[project_id]["parent_project_id"]
        return project_id

    async with sessionmaker()() as db:
        users = {u.username: u.id for u in await db.scalars(select(User))}
        appear = {
            person["username"]
            for task in tasks
            for person in [
                task["created_by"],
                *(task["assignees"] or []),
                *(c["author"] for c in task.get("comments") or []),
            ]
            if person
        }
        if missing := sorted(name for name in appear if people.get(name) not in users):
            raise ImportFailed(
                f"Say which board user these become, with --user OLD=NEW: {', '.join(missing)}"
            )
        user_id = {old: users[new] for old, new in people.items() if new in users}

        if await db.scalar(select(func.count()).select_from(Org)) and not replace:
            raise ImportFailed("The board is not empty. Use --replace to delete everything on it first.")
        members = [
            (name, user, role)
            for name, user, role in await db.execute(
                select(Org.name, OrgMember.user_id, OrgMember.role).join(Org, Org.id == OrgMember.org_id)
            )
        ]
        await db.execute(delete(Task))  # tasks point at columns, which block the delete otherwise
        await db.execute(delete(Org))

        # Orgs and projects. A top-level project is the org, and only also a project if it is a board itself.
        orgs: dict[int, int] = {}
        for project in projects.values():
            if root(project["id"]) == project["id"]:
                org = Org(name=one_line(project["title"]))
                db.add(org)
                await db.flush()
                orgs[project["id"]] = org.id
        org_names = {one_line(projects[old]["title"]): new for old, new in orgs.items()}
        roles = {
            (new, u): "admin"
            for new in orgs.values()
            for u in await db.scalars(select(User.id).where(User.is_admin))
        }
        roles |= {(org_names[name], user): role for name, user, role in members if name in org_names}
        if roles:
            await db.execute(
                insert(OrgMember), [{"org_id": o, "user_id": u, "role": r} for (o, u), r in roles.items()]
            )

        has_children = {p["parent_project_id"] for p in projects.values()}
        with_tasks = set(task_project.values())
        kept = {id_ for id_ in projects if id_ not in orgs or id_ in with_tasks or id_ not in has_children}
        await db.execute(
            insert(Project),
            [
                {
                    "id": id_,
                    "org_id": orgs[root(id_)],
                    "name": one_line(projects[id_]["title"]),
                    "description": many_lines(projects[id_]["description"] or ""),
                    "archived": projects[id_]["is_archived"],
                }
                for id_ in kept
            ],
        )
        for id_ in kept:
            if (parent := projects[id_]["parent_project_id"]) in kept:
                (await db.get_one(Project, id_)).parent_id = parent

        # Columns
        done_column: dict[int, int] = {}
        known_columns: dict[int, int] = {}  # column -> project
        for id_ in kept:
            view = board_view(projects[id_])
            buckets = sorted(data["buckets"][str(id_)], key=lambda b: (b["position"], b["id"]))
            done = view["done_bucket_id"]
            if done not in {b["id"] for b in buckets}:
                raise ImportFailed(f"Project {projects[id_]['title']!r} has no done column")
            done_column[id_] = done
            for position, bucket in enumerate(buckets):
                known_columns[bucket["id"]] = id_
                db.add(
                    Status(
                        id=bucket["id"],
                        project_id=id_,
                        name=one_line(bucket["title"]),
                        position=position,
                        is_done=bucket["id"] == done,
                    )
                )
        await db.flush()

        # Tasks
        labels: dict[tuple[int, str], int] = {}
        rows: list[Json] = []
        parents: dict[int, int] = {}
        label_rows: list[Json] = []
        comment_rows: list[Json] = []
        for task in tasks:
            id_, project_id, org_id = task["id"], task["project_id"], orgs[root(task["project_id"])]
            columns = [b["id"] for b in task.get("buckets") or [] if known_columns.get(b["id"]) == project_id]
            view = board_view(projects[project_id])
            first = min(
                (b for b in data["buckets"][str(project_id)] if b["id"] != view["done_bucket_id"]),
                key=lambda b: (b["id"] != view["default_bucket_id"], b["position"]),
            )["id"]
            column = done_column[project_id] if task["done"] else next(iter(columns), first)
            if column == done_column[project_id] and not task["done"]:
                column = first
            notes = left_out(task)
            description = many_lines(task["description"] or "")
            if notes:
                description = f"{description}\n\n*From Vikunja: {'; '.join(notes)}.*".strip()

            related = task["related_tasks"] or {}
            other_parents = [p["id"] for p in related.get("parenttask") or []]
            in_org = [
                p for p in other_parents if p in task_project and root(task_project[p]) == root(project_id)
            ]
            if in_org:
                parents[id_] = in_org[0]
            notes += [f"parent #{p}" for p in other_parents if p != parents.get(id_)]
            notes += [
                f"{kind} link to #{other['id']}"
                for kind, others in related.items()
                if kind not in ("parenttask", "subtask")
                for other in others
            ]
            assignees = [user_id[a["username"]] for a in task["assignees"] or []]
            notes += [f"assignee {a['username']}" for a in (task["assignees"] or [])[1:]]
            notes += [f"{len(task['attachments'])} attachments"] if task.get("attachments") else []
            if notes:
                lines.append(f"  #{id_}: {'; '.join(notes)}")

            due = when(task["due_date"])
            updated = when(task["updated"])
            names = {
                one_line(label["title"]).lower(): one_line(label["title"]) for label in task["labels"] or []
            }
            rows.append(
                {
                    "id": id_,
                    "project_id": project_id,
                    "status_id": column,
                    "title": one_line(task["title"]),
                    "description": description,
                    "is_objective": OBJECTIVE in names,
                    "priority": min(max(task["priority"], 0), 5),
                    "due_on": due.astimezone(get_settings().timezone).date() if due else None,
                    "position": 0,
                    "assignee_id": assignees[0] if assignees else None,
                    "created_by_id": user_id[task["created_by"]["username"]] if task["created_by"] else None,
                    "created_at": when(task["created"]),
                    "updated_at": updated,
                    "done_at": (when(task["done_at"]) or updated) if task["done"] else None,
                    "sort": (task["position"], id_),
                }
            )
            for key, name in names.items():
                if key == OBJECTIVE:
                    continue
                if (org_id, key) not in labels:
                    label = Label(org_id=org_id, name=name)
                    db.add(label)
                    await db.flush()
                    labels[org_id, key] = label.id
                label_rows.append({"task_id": id_, "label_id": labels[org_id, key]})
            comment_rows += [
                {
                    "task_id": id_,
                    "author_id": user_id[c["author"]["username"]] if c["author"] else None,
                    "body": many_lines(c["comment"]),
                    "created_at": when(c["created"]),
                }
                for c in task.get("comments") or []
            ]
        rows.sort(key=lambda row: row.pop("sort"))
        for position, row in enumerate(rows):
            row["position"] = position
        for table, values in ((Task, rows), (task_labels, label_rows), (Comment, comment_rows)):
            if values:
                await db.execute(insert(table), values)
        for child, parent in parents.items():
            (await db.get_one(Task, child)).parent_id = parent
        await db.flush()
        for table_name in ("projects", "statuses", "tasks"):  # new rows continue after the old numbers
            await db.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "  # noqa: S608  # fixed names
                    f"(SELECT coalesce(max(id), 1) FROM {table_name}))"
                )
            )

        # Compare with the file before anything is saved.
        per_project = Counter(task_project.values())
        checks = {
            "tasks": (len(tasks), select(func.count()).select_from(Task)),
            "finished": (sum(t["done"] for t in tasks), select(func.count(Task.done_at))),
            "with a deadline": (
                sum(when(t["due_date"]) is not None for t in tasks),
                select(func.count(Task.due_on)),
            ),
            "subtasks": (len(parents), select(func.count(Task.parent_id))),
            "comments": (
                sum(len(t.get("comments") or []) for t in tasks),
                select(func.count()).select_from(Comment),
            ),
        }
        summary = []
        for what, (expected, query) in checks.items():
            actual = await db.scalar(query)
            if actual != expected:
                raise ImportFailed(f"{what}: {expected} in Vikunja but {actual} here. Nothing was saved.")
            summary.append(f"{expected} {what}")
        actual_per_project = {
            project: count
            for project, count in await db.execute(
                select(Task.project_id, func.count()).group_by(Task.project_id)
            )
        }
        if actual_per_project != per_project:
            raise ImportFailed("The number of tasks per project differs. Nothing was saved.")
        await db.commit()
    head = [f"Imported and compared: {len(orgs)} orgs, {len(kept)} projects, {', '.join(summary)}."]
    return head + (["Not stored as such:", *lines] if lines else [])


# ---- command line ----
def pair(value: str) -> tuple[str, str]:
    old, separator, new = value.partition("=")
    if not (old and separator and new):
        raise argparse.ArgumentTypeError("write it as OLD=NEW")
    return old, new


async def run_load(args: argparse.Namespace) -> list[str]:
    try:
        return await load(
            json.loads(args.file.read_text(encoding="utf-8")), dict(args.user), replace=args.replace
        )
    finally:
        await engine().dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.importer",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("fetch")
    get.add_argument("url")
    get.add_argument("file", type=Path)
    put = commands.add_parser("load")
    put.add_argument("file", type=Path)
    put.add_argument("--user", type=pair, action="append", default=[], metavar="OLD=NEW")
    put.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "fetch":
            data = fetch(Vikunja(args.url, getpass.getpass("Vikunja API token: ")))
            with os.fdopen(os.open(args.file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
                json.dump(data, file)
            print(f"Saved {len(data['projects'])} projects and {len(data['tasks'])} tasks to {args.file}")
        else:
            print("\n".join(asyncio.run(run_load(args))))
    except (ImportFailed, OSError) as error:
        print(f"importer: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
