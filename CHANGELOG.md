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
- `read_hermes_telegram_markdown`: primary string-only attachment path. Checks
  allow-list and metadata before download, streams `.md`/`.markdown`/`.txt`
  into a bounded in-memory sink (never disk, aborts mid-download past the cap),
  verifies size and UTF-8, strips control characters, and pages text with the
  shared `fit_content` rules plus a sha256/edit-date content version token.
  Each page call previously re-downloaded into memory; the token detects
  mid-pagination changes (`E_CONTENT_STALE`). Issue #2 adds an opt-in bounded,
  memory-only, per-settings snapshot cache, **default OFF (owner decision)**:
  unset behaves as before (per-page re-download plus byte re-hash, additive
  `snapshot: "bypass"`), and only explicit `on`/`true`/`yes`/`1` enables it
  (invalid values fail closed to OFF). When enabled every page still does one
  metadata `get_messages`, and unchanged snapshots keyed by document
  id/edit_date/size are downloaded once; responses add
  `snapshot: "hit"|"miss"|"bypass"`. In ON mode staleness rests on Telegram
  metadata (document bytes immutable per document id is UNVERIFIED live). ON
  should be enabled only after a separately authorized staging test; rollback
  by unsetting or setting `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE=off`, or reverting
  the PR.
- Optional disk attachment store: `save_hermes_telegram_attachment` and
  `read_hermes_telegram_attachment_text` are registered only when
  `HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE=true` (default false, so the
  default tool list is smaller). `list_hermes_telegram_attachments` stays
  always on and returns metadata only.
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
  wire-contract tests (default and store-enabled modes), allow-list isolation,
  send gating, store eviction/safety, paging and hygiene scans. CI workflow for
  Python 3.10, 3.11 and 3.12 with ruff, mypy and pytest, plus a real stdio
  subprocess handshake test that needs no credentials and never contacts
  Telegram.
- README migration guide from `hermes-telegram-observer` v3.2 and a
  `THIRD_PARTY_NOTICES.md` with licenses verified against upstream license files.

### Changed

- **Breaking default (owner decision required before release):** sending is
  off unless `HERMES_TELEGRAM_MCP_ALLOW_SEND=true` and the chat is listed in
  `HERMES_SEND_CHAT_IDS`. Previously any allow-listed chat could receive sends.
  `HERMES_TELEGRAM_MCP_LEGACY_SEND=true` restores the old behaviour. The owner
  must confirm this before release because live deployments rely on sending.
- Multiple configured chats with `chat_id=0`/omitted now returns the distinct
  `E_CHAT_REQUIRED` error in all new tools (instead of the misleading
  `E_FORBIDDEN` allow-list message); legacy tools keep raising `ValueError`
  with clear text. No allow-list IDs are leaked.
- New tools use stable `{"error": {"code", "message"}}` objects with `E_*`
  codes; legacy tools keep their original exceptions/messages.
- Config/session paths default to XDG locations under the new application name;
  legacy observer paths remain as documented fallbacks only when present.
- Docs state explicitly that there is no UI real-file transfer and no MCP
  resource in this release (unsupported, UNVERIFIED across clients).

### Security

- Attachment store: fixed 0700 directory, content-addressed names, `O_EXCL`,
  owner-only temp files, no overwrite, symlink rejection, manifest-only
  eviction, sha256 re-verification on read.
- `commit_temp` now opens the temp file with `O_NOFOLLOW`/`O_NONBLOCK`, rejects
  non-regular files via `fstat`, checks size against declared/cap before any
  read, and reads at most cap+1 bytes from the same descriptor (race-safe
  against a growing file).
- `parse_bool` uses an explicit `value is not None` guard (mypy-clean).
- In-memory Markdown attachment reader enforces extension/MIME/size metadata
  before download, aborts downloads mid-stream at the cap, never writes to
  disk, verifies post-size, decodes strict UTF-8 optionally with reported
  replacements, and labels all content untrusted.
- Untrusted content is labelled in tool output and tool descriptions.

### Notes

- No Telethon/Telegram integration tests run in CI; live API behaviour
  (`download_media` into an in-memory sink, `iter_download`, document attribute
  fields, search semantics, flood limits) is unverified offline.
- No UI real-file transfer and no MCP resource support in this release.
