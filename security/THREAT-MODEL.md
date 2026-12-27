# Threat model

Reviewed: 2026-12-26

## What we protect
- Logins and agent keys, who works on what, tasks and comments

## Entry points
- `/api/status` (no login, off by default): one word, the current state
- Web app and `/api` (login cookie), `/api/session-events` (sessions or tasks key),
  `/api/notices` and `/api/alertmanager` (notices key), `/api/mcp` (tasks key), `app/cli.py` on the server

## Trust boundaries
- Browser → your HTTPS proxy → app container → Postgres (private container network)
- App → lamp over plain UDP on the LAN
- App → Gmail and the browsers' push services over the internet (outgoing only)

## Top threats and what stops them
| Threat | Mitigation |
|---|---|
| Guessed password | Argon2id, 12+ characters, 5 tries per 15 minutes per username |
| Stolen or guessed password | a code from the person's phone as well; tries at both are counted together, and a code works once |
| Copied database or backup | authenticator secrets are encrypted with a key kept outside the database |
| Stolen cookie | HttpOnly, Secure, SameSite=Strict, ends after 12 hours, dead after sign-out |
| Another website acts with your login | SameSite=Strict and an Origin check |
| Leaked sessions or notices key | reports one kind of thing and reads nothing, expires within 90 days, can be revoked, stored as a hash |
| Leaked tasks key | reports sessions, reads and changes its owner's tasks, and switches the lamp when the owner is an admin, until it is revoked or expires; can't delete, make keys or sign in; kept in a private file, not in Claude's settings or on a command line |
| Text in a task tells Claude to do something harmful | Claude is told that task text is data; no tool deletes; every use is logged with the key; comments name the key |
| One person sees another's data | every query filters by the signed-in user, with tests |
| Someone acts on an org they are not in, or above their role | one access check for all requests, `test_roles` tries each one per role |
| A fake push address makes the server call something inside our network | only the known push services are accepted, HTTPS, no port; tested |
| Our mail account used to flood someone | messages come only from the person's own events; one test per 20 seconds |
| Script injection through a name, task or comment | React escapes text, Markdown drops HTML; strict Content-Security-Policy |

## Open risks
- One tasks key per computer does two jobs. A second key would add nothing there: both would be in the same folder.
- A tasks key covers all orgs of its owner. Someone who wants less makes the key with an account that is in fewer orgs.
- Until a new person's first sign-in, their password alone is enough to set up the second step.
- Codes can be phished: a fake login page could pass one on at once. Passkeys would stop that.
- Someone on the LAN can lock a username out for 15 minutes with wrong passwords.
- With `STATUS_PAGE=true`, everyone who can reach the board sees whether someone is working or an alert is open.
- Anyone on the LAN can control the lamp directly. That is how Govee made it.
