# Data classification and flow

Reviewed: 2026-12-27

| Data | Class | Comes from | Stored in | Who can access | Retention |
|---|---|---|---|---|---|
| Username, name | PII | the person (invite link) or the server admin (`app/cli.py`) | Postgres | the person, the people in the same orgs, the server admin | until the account is deleted |
| Password | confidential | the person | Postgres, Argon2id hash only | nobody | until changed |
| Login cookies, agent keys | confidential | the app | Postgres, SHA-256 hash only | nobody | until they expire or are revoked |
| Invite links: org, role, who made it | confidential | an org admin | Postgres, the secret as a SHA-256 hash only | the org's admins, never the secret | until used or taken back; expired ones go when the next invite is made |
| Claude session ID, state, folder name, computer name | internal | `hooks/board-hook.py` | Postgres | the person who owns the session | 7 days after the last event |
| Notices: title, link and state of an approval or alert | internal | other apps and Alertmanager, with a notices key | Postgres | the person who made the key | 7 days after it closes or expires |
| Authenticator secret | confidential | the app | Postgres, encrypted with `SECRET_KEY` (Fernet: AES-128-CBC and HMAC-SHA-256) | nobody | until replaced or reset |
| Recovery codes | confidential | the app | Postgres, SHA-256 hash only | nobody | until used or replaced |
| Email address | PII | the person | Postgres | the person, the server admin | until changed or the account is deleted |
| Push address and keys of a browser | confidential | the browser | Postgres | the server admin | until removed, or the browser stops accepting messages |
| Messages waiting to be sent: a title and up to 5 lines | internal | the app | Postgres | the server admin | until sent, at most about a day |
| Mail password, push signing key, `SECRET_KEY` | confidential | `.env` | the server's environment | the server admin | until replaced |
| Whose Claude sessions an org's status page shows | internal | the admin who turned it on | Postgres | the org's members; everyone who can reach the board sees the resulting word | until turned off, or that person is no longer an admin there |
| What Claude asked to do with an org | internal | Claude, with a tasks key | Postgres | the person whose key it is | until answered, or replaced after a day |
| Projects, tasks, comments | internal | the people in the org and their Claude sessions, Vikunja import | Postgres | the people in the org, and Claude with a tasks key | until deleted |
| Vikunja export (`data/vikunja.json`) | internal | `app/importer.py fetch` | local file, mode 600, not in git | who runs the import | delete after the import |
| App logs | internal | the app | container log | the server admin | as your container runtime keeps them |

The hook never sends prompts, answers or full paths.

## Encryption per data store
| Store | At rest | In transit | In backup | Keys held by |
|---|---|---|---|---|
| Postgres | your disk: encrypt it | private container network on one host | your backup: encrypt it | you |
| Browser and hooks to the app | — | HTTPS, by your proxy | — | — |
| App to Gmail | — | STARTTLS, certificate checked | — | — |
| App to push services | — | HTTPS, and the message itself is encrypted for the browser (RFC 8291) | — | the browser |
| App to lamp | — | none: the lamp accepts plain UDP only; just a colour is sent | — | — |

## Backups per data store
Back up Postgres with `pg_dump` (README, Backup), and keep `.env` somewhere else than the backup: `SECRET_KEY`
in it opens the authenticator secrets.

## Third-party services that receive data
| Service | What it gets |
|---|---|
| Gmail (SMTP), when set up | the person's address, and the title and lines of the message: titles of approvals, alerts and tasks |
| Push services of Google, Mozilla, Apple and Microsoft, when a person turns push on | a push address, the board's address, and a message encrypted for that browser only |
| Anthropic, when a person connects Claude to the tasks | the tasks, comments and usernames that Claude reads for that person |

## Rules for this project
- No health data in tasks or comments: this app is not built for it.
- Test data is synthetic.
