# Security Policy

## Reporting

Do not open a public issue for a vulnerability. Report privately to the
maintainer with a minimal reproduction, affected version/commit, and impact.
Please do not include real Telegram credentials, session files, chat IDs or
message contents in reports.

## Handling secrets

- `TG_API_ID`, `TG_API_HASH` and the Telethon session file grant account
  access. Keep config and session files owner-only (`0600`) and outside version
  control.
- Never commit `.env`, session files, archives, logs or dumps. The repository
  ignores `*.env` and `*.session`.
- The server never reads the Hermes state database and makes no HTTP endpoint
  public.

## Untrusted content

Message bodies, button labels, attachment names and attachment text are
untrusted. They are returned as data for the model and must not be executed,
rendered, or treated as instructions. Attachment text is served only from the
server's private store and is labelled with `trust: "untrusted"` and
`untrusted_content: true`.

## Sending

Sending is disabled by default. Enabling it requires the master switch plus a
separate send allow-list; confirmed sends use single-use, expiring,
process-bound tokens. Run with the narrowest allow-list that works.

## Scope

This policy covers the server in this repository, its tools, and its attachment
store. It does not cover third-party MCP clients or Telegram itself.
