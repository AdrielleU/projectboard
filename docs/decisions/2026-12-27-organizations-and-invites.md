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

- The status page belongs to an organization: `/status/ADDRESS` instead of one `/status` for the whole board.
  It shows the Claude sessions of the admin who turned it on, and nothing else (0.7.0). In 0.6.0 each person ticked
  which folders and apps counted: too much to set up for one word.
- A whole organization can move into another one, for people who want everything in one place (0.7.0).
- On a phone the status page is an icon on the home screen. No widget: that takes a native app, and iOS refreshes
  widgets too seldom to show that Claude is waiting.

- Claude may ask to rename, move or delete an organization or switch its status page, and the person approves it on the board with a code from
  their authenticator app. It asks with a command and a plain address, `hooks/board.py` and `/api/approvals` (0.9.0; in
  0.8.0 an MCP tool): nothing to reconnect, and usable from any script. Typing the code in the chat with Claude was not picked: Claude could use it for
  something else, and the person would see only Claude's words for it.

Not picked: sending the invite by email from the board, and access to a single project.

## Consequences

- Two organizations may have the same name. Otherwise a refused name would show that another one exists.
- An organization always keeps at least one admin.
- Everyone invited can reach the login page, so the board has to be reachable for them. That is up to
  whoever runs it.
