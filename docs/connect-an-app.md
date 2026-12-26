# Connect an app to the board

For your own apps and for Alertmanager. An app tells the board that something is waiting, and
tells it again when that is over. The board shows it and lights the lamp. It never approves, answers
or changes anything in the app: its link leads to the app, and the person decides there.

## The key

On the board: **Keys**, name it after the app (`billing`), choose "Approvals and alerts from an
app". The key can only report. It stops after 90 days; a new key with the **same name** carries on with
the same notices. Keep it where the app keeps its other secrets.

## Report

```
PUT /api/notices
Authorization: Bearer pb_...
Content-Type: application/json

{
  "ref": "deploy:3.44.0-ab12cd3",
  "kind": "approval",
  "title": "Deploy 3.44.0 to production?",
  "link": "https://APP-ADDRESS/approvals/123",
  "open": true,
  "expires_at": "2027-01-05T17:05:00Z"
}
```

| Field | Meaning |
|---|---|
| `ref` | your own ID for this one thing, up to 200 characters; always the same for the same thing |
| `kind` | `approval` or `alert` |
| `title` | one line, up to 300 characters |
| `link` | optional; `https://` or `http://` |
| `open` | `true` while it waits, `false` once it is approved, refused, cancelled or solved |
| `urgent` | optional, default `true`; `false` lists it without lighting the lamp |
| `expires_at` | optional, with a timezone; for something that lapses by itself |

It answers 204. 401: the key is wrong, expired or made for something else. 422: a field is wrong; the
answer says which.

## Rules for the sender

- **No personal or customer data in `title` or `ref`.** Counts and IDs are fine: "4 drafts wait for
  approval in Acme", never a prospect's name, address or message. No secrets, and never a deploy code.
- **Repeating is safe.** The same report twice changes nothing, and does not bring back what the person
  dismissed. So send again every 10 minutes or so while something waits: it repairs a missed report.
- **One notice for a pile.** For many small things, use one `ref` with a count in the title.
- **The board may be down.** Give up after 2 seconds, and never let a failed report stop the app's own
  work.

## Alertmanager

`POST /api/alertmanager` takes Alertmanager's own webhook, one notice per alert. Alerts with
`severity: warning` are listed only; all others light the lamp. An alert that Alertmanager stops
mentioning is dropped after 36 hours, because warnings are sent without their "resolved".

```yaml
webhook_configs:
  - url: https://BOARD-ADDRESS/api/alertmanager
    send_resolved: true
    http_config:
      authorization:
        credentials_file: /etc/alertmanager/secrets/projectboard-key.secret
```
