# Threat model

Reviewed: 2026-12-25

## What we protect
- Logins and agent keys, who works on what, tasks and comments

## Entry points
- Web app and `/api` (login cookie), `/api/session-events` (sessions key),
  `/api/notices` and `/api/alertmanager` (notices key), `app/cli.py` on the server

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
| Leaked agent key | reports one kind of thing and reads nothing, expires within 90 days, can be revoked, stored as a hash |
| One person sees another's data | every query filters by the signed-in user, with tests |
| Someone acts on an org they are not in, or above their role | one access check for all requests, `test_roles` tries each one per role |
| A fake push address makes the server call something inside our network | only the known push services are accepted, HTTPS, no port; tested |
| Our mail account used to flood someone | messages come only from the person's own events; one test per 20 seconds |
| Script injection through a name, task or comment | React escapes text, Markdown drops HTML; strict Content-Security-Policy |

## Open risks
- Until a new person's first sign-in, their password alone is enough to set up the second step.
- Codes can be phished: a fake login page could pass one on at once. Passkeys would stop that.
- Someone on the LAN can lock a username out for 15 minutes with wrong passwords.
- Anyone on the LAN can control the lamp directly. That is how Govee made it.
