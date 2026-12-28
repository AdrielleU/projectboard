# projectboard

A self-hosted project board for a small team that works with Claude Code. Details: README.md.

## Commands
- Setup: README "Development"
- Full local check (same as CI): `scripts/ci.sh` (`api` or `web` for one half)
- Backend tests only: `scripts/test-api.sh -q [-k NAME]` (throwaway Postgres in podman)
- Run locally: `uv run uvicorn app.main:app --port 22210 --reload` + `pnpm --dir web run dev` (port 22200)
- New migration: `uv run alembic revision --autogenerate --rev-id 000N -m "..."`, then read it
- Build: `podman build --format docker -t localhost/projectboard:VERSION .` (version: `pyproject.toml`)
- Release: README "Configuration"; a `vX.Y.Z` tag publishes `ghcr.io/adrielleu/projectboard:X.Y.Z`

## Constraints
- Data class: internal + PII (security/DATA.md)
- Scope is decided in `docs/decisions/`. Don't add what was not picked.
- Only `app/lamp.py` talks to the lamp, so the one switch covers every trigger. New triggers join its priority list.
- Leave `LAMP_IP` empty on dev copies: the lamp is a real one that someone is looking at.
- One process only: the lamp and the login limit keep state in memory.
- Every query on personal data filters by the signed-in user; `tests/test_auth.py` checks it. A key opens only what takes `TaskKey` or `PageOrKey`; people, invites, keys and approving stay `CurrentUser`.
- Requests on projects and tasks go through `project_for` / `task_for` in `app/boards.py`; add every new one to `test_roles`.
- Requests on organizations go through `org_for` in `app/orgs.py`; add every new one to `test_org_roles`.
- `app/mcp_api.py` calls the same functions as the web pages, so roles hold there too. No tool deletes or changes an organization: it can only ask, and a person's code approves it (`app/approvals.py`). Keep it so.
- Done means "in the done column": `done_at` and the column always change together (`move_task`).
- Task numbers survive the Vikunja import, and people use them in notes and commits: never renumber.
- `hooks/board-hook.py` runs inside Claude Code: standard library, Python 3.12, always exit 0, no prompts or paths sent.
- The repo is meant to be public: no names, addresses or private paths of an installation. Settings go in `.env`, private notes in `CLAUDE.local.md`; git ignores both.
