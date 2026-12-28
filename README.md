# projectboard

A self-hosted project board for a small team that works with Claude Code: tasks and deadlines, live
Claude sessions, approvals and alerts waiting for you, and one Govee lamp that shows the most urgent thing.

**Status:** early. It works and is tested, but expect changes.

**Free, without limits:** run your own copy for as many people, organizations and projects as you like (MIT
license). There is no paid version and nothing to register.

- Sign in with a password and a code from an authenticator app. Each person sees only the organizations they are in.
- Make organizations, invite people with a link, and choose what each may do: look, work on tasks, or admin.
- Projects with their own columns, tasks, subtasks, objectives, deadlines, priorities, labels and
  comments. Drag tasks between columns, or change the status on the task's page.
- Progress per project and objective: done, late, next deadline.
- Search by number or by words in the title.
- Live strip of Claude Code sessions: needs you, working, done, idle. You see only your own.
- "Waiting for you": approvals from your own apps and alerts from Alertmanager (`docs/connect-an-app.md`).
- Email and push messages, chosen per person and per kind of event.
- One on/off switch for everything the lamp shows. The page shows the same state, also without a lamp.
- Optional: a status page per organization that works without a login, for a spare screen.
- Import from Vikunja, with the same task numbers.

The lamp, email, push, the connections and the import are all optional. Not there yet:
repeating tasks.

## Install

You need podman-compose or Docker Compose, and an HTTPS proxy: logins and push work over HTTPS only.

1. Make the settings file, and fill in `POSTGRES_PASSWORD`, `SECRET_KEY`, `PUBLIC_URL` and `TIMEZONE`.

   ```sh
   cp .env.example .env && chmod 600 .env
   openssl rand -hex 32                          # a password for POSTGRES_PASSWORD
   openssl rand -base64 32 | tr '+/' '-_'        # a key for SECRET_KEY
   ```

2. Start it. The image is for ordinary PCs and servers (amd64); for others, build it yourself ("Configuration").

   ```sh
   mkdir -p data/postgres
   podman-compose --profile app up -d
   ```

3. Send your address to it, for example with Caddy:

   ```
   board.example.com {
       reverse_proxy 127.0.0.1:22210
   }
   ```

4. Make your login, then sign in right away to set up your authenticator app.

   ```sh
   podman exec -it projectboard-app python -m app.cli add-user YOUR_NAME --admin
   ```

5. On the board, open "New organization". Its page has "Invite someone": send the link, and they make their own
   account. They must be able to open your board's address.

**Update:** make a backup, get the new version, then step 2 again. The app updates its database when it starts.

**Backup:** `podman exec projectboard-db pg_dump -U projectboard -Fc projectboard > board.dump`. Keep a copy of `.env`
somewhere else: without its `SECRET_KEY`, everyone has to set up their authenticator again.

On a running board, put `podman exec projectboard-app` in front of the `python -m app.cli` commands below, in
place of `uv run`.

## Development

You need uv, Node 26, pnpm and podman-compose. Use a `.env` as above, with `COOKIE_SECURE=false` and the same
password in `DATABASE_URL`.

```sh
mkdir -p data/postgres
podman-compose up -d db
uv sync --all-groups
uv run alembic upgrade head
uv run python -m app.cli add-user YOUR_NAME --admin      # asks for a password
```

Then start both parts, each in its own terminal, and open http://127.0.0.1:22200:

```sh
uv run uvicorn app.main:app --port 22210 --reload
```

```sh
pnpm --dir web install && pnpm --dir web run dev
```

## Signing in

Everyone needs an authenticator app; the first sign-in sets it up and shows 8 recovery codes, once.
New phone: open your name at the top right. Lost phone: use a recovery code. Lost both:

```sh
uv run python -m app.cli reset-mfa NAME      # signs them out; the next sign-in sets it up again
```

Until someone has done the set-up, their password alone is enough to do it for them. So give out a new
account's password in person or through a password manager, and have them sign in right away.

`SECRET_KEY` encrypts the authenticator secrets. Keep a copy in your password manager, apart from the
database backups. If it is lost, make a new one and run `reset-mfa` for everyone.

A key for a computer or app lasts at most 90 days. The board warns you a week before one ends, on the
page and by email and push, and logs every refused key (`key_refused`).

## The lamp

Set `LAMP_IP` in `.env` to the lamp's address. Empty means no lamp, and nothing is ever sent.

| State | Colour |
|---|---|
| Alert (not a warning) | red |
| A Claude session needs you | yellow |
| Approval waiting | purple |
| Working | orange |
| Done | cyan |
| A task is due today | pink |
| Idle | ice blue |

The states are in order: the first one that is true wins. Only what belongs to admins lights the
lamp. A deadline counts on its day (tasks assigned to you or to nobody), from 08:00 on; late tasks don't,
or the lamp would never rest. A session that is silent for `SESSION_STALE_MINUTES` no longer counts. With the
switch off, nothing is sent and the lamp keeps its last colour; the board still shows the current state.

From a connected computer (below), the same switch: `hooks/lamp.py off`, `on` or `status`. It needs an admin's key
for sessions and tasks. Your own scripts can do it too: `PUT /api/lamp` with `{"enabled": false}` and the header
`Authorization: Bearer KEY`.

## Status pages

An organization can have a page, `/status/ADDRESS`, that shows what Claude is doing in big letters with its colour:
"Needs you", "Working", "Done" or "Idle". It works without a login: for a spare screen, or your phone. Everyone who can
open the board's address can see it: the organization's name and that word, never people, titles or counts.

1. Set `STATUS_PAGE=true` in `.env`. It is off by default: think twice on a board that is on the internet.
2. An admin of the organization opens "People and settings", "Status page", and turns it on. It shows their own Claude
   sessions, all of them, and goes off when they stop being an admin there.

**On an iPhone:** open the page in Safari, then Share, "Add to Home Screen". The icon opens the status full screen.
It is not a widget: Safari can't make those.

The lamp is separate: it shows sessions, approvals, alerts and deadlines of the server's admins.

## Email and push

Both are off until these are in `.env` (mode 600), and both need `PUBLIC_URL`:

- **Email:** `SMTP_USER` and `SMTP_PASSWORD`. For Gmail that is an app password. It goes over STARTTLS.
- **Push:** `VAPID_PRIVATE_KEY`, printed by `uv run python -m app.cli push-key`. Keep it: with a new key,
  every browser has to turn push on again. Push needs HTTPS; on an iPhone or iPad the board must be on
  the home screen.

Each person sets their address, turns on push and picks events under **Notifications**, and can send a
test. It stays quiet on purpose:

- Things that happen together become one message.
- A Claude session has to wait a minute for you first.
- Deadlines come at most once a day, at 08:00, on days when something is due. Late tasks alone: Mondays.
- Alerts are not emailed unless you ask for it: Alertmanager can do that itself.
- A failed message is tried again for about 5 hours, and dropped when it is a day old (sessions: 1 hour).

The lamp switch does not change email or push.

## Connect Claude Code

On the board, open **Keys** and create one key for the computer. Then, on that computer:

```sh
hooks/connect-computer.py https://BOARD-ADDRESS      # asks for the key
```

It sends a test report, keeps a copy of the Claude settings and adds the board's hooks. If the test fails,
nothing changes. `--undo` puts everything back. For a new key, run it again.

| Key | Claude |
|---|---|
| Claude: sessions and tasks | reports its sessions, and works on your tasks |
| Claude: sessions only | reports its sessions; for a computer that should not see your tasks |

**Sessions.** The hook sends the session ID, its state, the folder's name and the computer's name. Never prompts,
answers or full paths. It gives up after 1 second, so it can't hold Claude up. Do you already have hooks that drive
the lamp? Add `--replace TEXT` to take out every hook whose command contains that text, or both will fight over it.

**Tasks.** Every new Claude Code session can find, read, add, change and finish tasks and comment on them.

- Claude acts as you: it sees your orgs, with your role in each. It can't delete anything, or touch people or keys.
- It can ask to rename, move or delete an organization that you are an admin of, or to turn its status page on or off, with the command `hooks/board.py`
  (or `POST /api/approvals`). Nothing happens until you approve it on the board's first page with a code from your
  authenticator app. One code approves everything in that list. Never give Claude the code itself. A request ends
  after a day.
- Its comments show your name and the key's name. Every use of a tool is in the log (`claude_tool`).
- The key stays in `~/.config/projectboard` (mode 600), not in Claude's settings.

Another MCP client: the address is `/api/mcp` (streamable HTTP), with the header `Authorization: Bearer KEY`.

**From the command line.** On a connected computer, `hooks/board.py` lists, finds, adds, finishes and comments on
tasks, makes organizations and projects, and asks for the changes above. Without arguments it shows how. To call it
from anywhere: `ln -s "$PWD/hooks/board.py" ~/.local/bin/board`. A script can do the same with the key: `/api/mcp` for
tasks, `POST /api/orgs`, `POST /api/orgs/ID/projects` and `/api/approvals`.

## Organizations and roles

Anyone signed in can make an organization and is its first admin. "People and settings" next to its name is where
admins invite people, change roles, rename it or delete it. Anyone can leave, but one admin has to stay.

"Move everything into another organization" makes two into one: the projects end up below a project with the old name,
with the same task numbers. People do not move along.

An invite link works once, for 7 days. Whoever has the link can join, so send it to one person, privately.

| Role | May |
|---|---|
| `read` (Can look) | look |
| `write` (Can work on tasks) | also add, change, move and delete tasks, and comment |
| `admin` (Admin) | also projects, columns, people, invites, and the organization itself |

The same from the server, for example when an organization has lost its only admin:

```sh
uv run python -m app.cli set-member "Acme" NAME admin     # makes it if it does not exist; none: removes NAME
```

## Import from Vikunja

Vikunja is only read. `fetch` asks for a Vikunja API token (Settings, API Tokens; read rights are
enough). `load` saves nothing unless every count matches.

```sh
uv run python -m app.importer fetch https://VIKUNJA-ADDRESS data/vikunja.json
uv run python -m app.importer load data/vikunja.json --user admin=YOUR_NAME
```

- To import again, add `--replace`: it first deletes **every** org, project and task on the board.
- Top-level projects become orgs. Board admins get into all of them; add others with `set-member`.
- Tasks in a column are sorted by number: Vikunja's task list does not include the order inside a column.
- What the board can't store, such as repeating tasks, is printed at the end.
- The file holds all your tasks. Delete it when you are done.

## Checks

```sh
scripts/ci.sh             # everything CI runs; or: scripts/ci.sh api, scripts/ci.sh web
```

## Configuration

Every variable is in `.env.example`. A missing or bad value stops the app at startup.

People: invite links (above), or `uv run python -m app.cli add-user NAME [--admin]`. New password: `set-password NAME`. `--admin` is about the
lamp and imports; what someone may do with tasks is their role in each org.

To build the image yourself: `podman build --format docker -t ghcr.io/adrielleu/projectboard:VERSION .`, with the
version from `compose.yaml`. Without `--format docker`, podman leaves out the health check.

**Release:** put the new version in `pyproject.toml`, `uv.lock` (`uv lock`) and `compose.yaml`,
then push the tag `vX.Y.Z`. GitHub runs every check, publishes the image and makes the release.

## Security

See `SECURITY.md` and `security/`.

## License

MIT, see `LICENSE`.
