# Changelog

All notable changes to this project are documented here. The project follows a
0.x scheme; interfaces may change between minor versions until 1.0.

## Unreleased (first public candidate)

### Added

- Open-source skeleton: `hermes-telegram-mcp` package, stdio MCP server named
  `hermes-telegram`, hatchling build, console script and `python -m` entry.
- The five original tools kept wire-compatible: `list_hermes_telegram_chats`,
  `read_hermes_telegram_chat`, `read_all_hermes_telegram_chats`,
  `preview_hermes_prompt`, `send_prompt_to_hermes`.
- `prepare_send` and `send_confirmed`: preview/send separation with an opaque,
  single-use, HMAC-protected token bound to chat, text sha256 and reply target,
  expiring after 300 s.
- `read_hermes_telegram_message`: single-message, full-body pager in Unicode
  code points with content version tokens, byte budget, attachment metadata and
  per-call deadline. Fixes the inability to read past the legacy 2000-character
  truncation for the same message ID.
- Attachment subsystem in three explicit steps:
  `list_hermes_telegram_attachments` (metadata), `save_hermes_telegram_attachment`
  (download an allowed original into a fixed private store) and
  `read_hermes_telegram_attachment_text` (sha256-verified, paginated text read).
- `search_hermes_telegram_chat`: Telegram server-side search in one allow-listed
  chat, with documented limits.
- Strict config parser, owner-only config/session checks, fail-closed chat
  selection, send allow-list and compatibility switch, response byte budget,
  per-call timeout.
- Offline test suite with a fake Telethon client, in-process MCP tool listing,
  wire-contract tests, allow-list isolation, send gating, store eviction/safety,
  paging and hygiene scans. CI workflow for Python 3.11 and 3.12.

### Changed

- **Breaking default (owner decision required before release):** sending is
  off unless `HERMES_TELEGRAM_MCP_ALLOW_SEND=true` and the chat is listed in
  `HERMES_SEND_CHAT_IDS`. Previously any allow-listed chat could receive sends.
  `HERMES_TELEGRAM_MCP_LEGACY_SEND=true` restores the old behaviour. The owner
  must confirm this before release because live deployments rely on sending.
- New tools use stable `{"error": {"code", "message"}}` objects with `E_*`
  codes; legacy tools keep their original exceptions/messages.
- Config/session paths default to XDG locations under the new application name;
  legacy observer paths remain as documented fallbacks only when present.

### Security

- Attachment store: fixed 0700 directory, content-addressed names, `O_EXCL`,
  owner-only temp files, no overwrite, symlink rejection, manifest-only
  eviction, sha256 re-verification on read.
- Untrusted content is labelled in tool output and tool descriptions.

### Notes

- No Telethon/Telegram integration tests run in CI; live API behaviour (search
  semantics, document attribute fields, flood limits) is unverified offline.
