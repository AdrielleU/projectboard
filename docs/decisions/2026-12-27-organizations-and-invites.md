# Organizations on the web page, and invite links

2026-12-27

## Context

Organizations and roles existed, but only the server's command line could make them or add people. Nobody
else could run one, and every new person cost the server admin a command and a password to hand over.

## Decision

- Anyone signed in may make an organization, and becomes its admin. No limit on organizations, people or
  projects, here or in a copy that someone runs themselves (MIT license).
- Its admins rename and delete it, change roles, remove people and invite others, as admins too.
- An invite is a link: one person, one use, 7 days, can be taken back. The admin sends it however they like.
  With it, someone new makes their own account.
- There is no open sign-up: without an invite, only the server admin makes accounts.
- The server admin (`--admin`) is something else: the lamp and imports. It opens no organization.

- The status page belongs to an organization: `/status/ADDRESS` instead of one `/status` for the whole board. Its
  admin turns it on and picks the address. Each person says which of their folders and apps count for it.

Not picked: sending the invite by email from the board, and access to a single project.

## Consequences

- Two organizations may have the same name. Otherwise a refused name would show that another one exists.
- An organization always keeps at least one admin.
- Everyone invited can reach the login page, so the board has to be reachable for them. That is up to
  whoever runs it.
