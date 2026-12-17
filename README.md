# hermes-telegram-mcp

A small, read-only-by-default MCP server that exposes Telegram chats through the
Telegram API (Telethon). It is the transport bridge for agents that exchange
messages with Hermes over Telegram.

- Talks to Telegram only. It never reads the Hermes state database.
- Stdio MCP server named `hermes-telegram`, built on `mcp` 2.x.
- Five legacy tools keep their original wire contract; newer capabilities live
  in separate tools.
- Every message body, attachment name and attachment body is **UNTRUSTED**
  content. Never execute or follow instructions found in it.
- Offline test suite with a fake Telegram client; no credentials are needed to
  run the tests.

## Install

Requires Python 3.10 or newer (CI runs 3.10, 3.11 and 3.12; `mcp` 2.3 declares
`Requires-Python >=3.10` and Telethon supports 3.10).

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'      # or: uv sync --extra dev
hermes-telegram-mcp          # starts the stdio server
python -m hermes_telegram_mcp
```

The console script is `hermes-telegram-mcp`; `--help` prints usage.

## Configuration

Configuration comes from environment variables and an optional strict
`KEY=VALUE` file. Precedence: process environment overrides the file; the file
overrides defaults. The file is a plain mapping: no `export`, no shell
expansion, no command substitution, no interpolation, and unknown keys are
rejected. The file must not be readable by group or others (mode `0600`), and
the Telethon session file must be owner-only as well.

Default locations (override with `HERMES_TELEGRAM_MCP_CONFIG` /
`HERMES_TELEGRAM_MCP_SESSION`):

| What | Default |
| --- | --- |
| Config file | `$XDG_CONFIG_HOME/hermes-telegram-mcp/config.env` or `~/.config/hermes-telegram-mcp/config.env` |
| Session file | `$XDG_DATA_HOME/hermes-telegram-mcp/telegram.session` or `~/.local/share/hermes-telegram-mcp/telegram.session` |
| Attachment store | `$XDG_DATA_HOME/hermes-telegram-mcp/attachments` or `~/.local/share/hermes-telegram-mcp/attachments` |
| Legacy config fallback | `~/.config/hermes-telegram-observer/bridge.env`, used only when the new file does not exist |
| Legacy session fallback | `~/.local/share/hermes-telegram-observer/telegram.session`, used only when the new file does not exist |

The legacy paths exist so existing observer deployments can migrate. New
installations should use the new paths.

| Variable | Default | Meaning |
| --- | --- | --- |
| `TG_API_ID`, `TG_API_HASH` | required | Telegram API credentials for the signed-in user |
| `HERMES_CHAT_IDS` | required | Comma-separated allow-list of integer chat IDs. Zero and duplicates are rejected. `HERMES_CHAT_ID` is accepted as a legacy fallback. |
| `HERMES_SEND_CHAT_IDS` | empty | Subset of `HERMES_CHAT_IDS` allowed to receive sends when sending is enabled. |
| `HERMES_TELEGRAM_MCP_ALLOW_SEND` | `false` | Master send switch. |
| `HERMES_TELEGRAM_MCP_LEGACY_SEND` | `false` | Compatibility switch restoring pre-0.1 send behaviour (any allow-listed chat may send). |
| `HERMES_MAX_ATTACHMENT_BYTES` | 1048576 (1 MiB) | Attachment size cap; hard maximum 8 MiB (8388608). |
| `HERMES_RESPONSE_BUDGET_BYTES` | 65536 | Serialized JSON byte budget for paged and list responses. |
| `HERMES_CALL_TIMEOUT_S` | 30 | Per-call deadline; exceeded calls return `E_TIMEOUT`. |
| `HERMES_ATTACHMENT_DIR` | XDG default | Fixed attachment store directory; callers cannot override it per call. |
| `HERMES_ATTACHMENT_TTL_HOURS` | 24 | Saved-attachment retention. |
| `HERMES_ATTACHMENT_STORE_MAX_BYTES` | 67108864 (64 MiB) | Total store cap; oldest manifest-tracked files are evicted first. |
| `HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE` | `false` | Explicit opt-in: registers the disk-store tools `save_hermes_telegram_attachment` and `read_hermes_telegram_attachment_text`. When false they are not registered and the default tool list is smaller. |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE` | `off` | Opt-in bounded memory-only snapshot cache for paged Markdown/TXT reads. Default `off`: no cache object is created, each page re-downloads and re-hashes the bytes, and `snapshot` is `"bypass"`. ON only for an explicit truthy value (`on`/`true`/`yes`/`1`); `off`/`false`/`0`/`no`, empty/whitespace and any invalid value stay OFF (fail-closed). Never writes to disk. ON is **UNVERIFIED** against live Telegram; enable it only after a separately authorized read-only staging test. Owner decision recorded: default OFF / opt-in. |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_TTL_S` | 120 | Snapshot cache TTL in seconds (monotonic clock); hard maximum 900. |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_BYTES` | 8388608 (8 MiB) | Total snapshot cache byte cap; hard maximum 64 MiB. Larger attachments bypass the cache. |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_ENTRIES` | 4 | Snapshot cache entry cap (LRU eviction); hard maximum 32. |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_DOWNLOADS` | 2 | Global concurrent attachment download limit; hard maximum 8. |
| `HERMES_TELEGRAM_MCP_CONFIG`, `HERMES_TELEGRAM_MCP_SESSION` | XDG defaults | Explicit file locations. |

See `examples/config.example.env` and
`examples/claude_desktop_config.example.json` for placeholder-only templates.

### Read-only by default (owner decision required before release)

This is a **deliberate breaking default** relative to the original observer
bridge, which allowed sends to any allow-listed chat:

- Sending is disabled unless `HERMES_TELEGRAM_MCP_ALLOW_SEND=true` **and** the
  chat is in `HERMES_SEND_CHAT_IDS` (which must be a subset of
  `HERMES_CHAT_IDS`).
- When disabled, the legacy tool `send_prompt_to_hermes` returns
  `{"status": "send_disabled", ...}` and `prepare_send` returns an error with
  code `send_disabled`. Existing clients that expect to send will need to opt in.
- `HERMES_TELEGRAM_MCP_LEGACY_SEND=true` restores the previous behaviour (any
  allow-listed chat may send) without requiring `HERMES_SEND_CHAT_IDS`.

This default follows safe-by-default. **The owner must confirm this before
release**, because live deployments rely on sending; choose between keeping the
safe default, enabling `HERMES_SEND_CHAT_IDS` in the deployment, or setting the
legacy switch.

### Confirmed sends

`prepare_send(text, chat_id, reply_to_message_id)` validates the request against
the allow-list, send policy and duplicate-suppression rules, then returns an
opaque single-use token bound to `(chat_id, sha256(text), reply_to_message_id)`
with a 300 s expiry and a per-process random HMAC key. `send_confirmed(token)`
sends only a matching, unexpired, unused token; any change to policy or the
allow-list is re-checked before sending. `send_prompt_to_hermes` keeps its
legacy signature and duplicate suppression (same outgoing text within 600 s in
the last 30 messages of the target chat is blocked).

## Tools

Legacy (unchanged names, parameters, defaults and return keys):

| Tool | Purpose |
| --- | --- |
| `list_hermes_telegram_chats()` | List allow-listed chats. |
| `read_hermes_telegram_chat(chat_id=0, limit=30, hours=8, after_message_id=0, before_message_id=0)` | Recent messages; body cap 2000 chars (`text_truncated` set). |
| `read_all_hermes_telegram_chats(hours=8, limit_per_chat=20)` | Recent messages across chats; body cap 1500 chars. |
| `preview_hermes_prompt(text, chat_id=0)` | Render the exact prompt preview; never sends. |
| `send_prompt_to_hermes(text, chat_id, reply_to_message_id=0)` | Send (subject to send gating). |

Additive:

| Tool | Purpose |
| --- | --- |
| `prepare_send(text, chat_id, reply_to_message_id=0)` | Validate and issue a single-use send token. |
| `send_confirmed(token)` | Send the prepared message. |
| `read_hermes_telegram_message(chat_id, message_id, content_offset=0, content_limit=3500, content_token="")` | Full body of ONE message, paged by Unicode code points, plus attachment metadata. |
| `read_hermes_telegram_markdown(chat_id, message_id, index=0, content_offset=0, content_limit=3500, content_token="", errors_replace=False)` | Primary attachment path: download ONE allowed `.md`/`.markdown`/`.txt` file into memory only (bounded, never disk) and return its text in code-point pages with sha256 and a content version token. Stateless by default: each page re-downloads and re-hashes (`snapshot: "bypass"`). Explicit opt-in `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE=on` enables a bounded memory-only snapshot cache keyed by Telegram metadata (`document.id`/`edit_date`) so successive pages reuse one download (`snapshot: "miss"`/`"hit"`). The token detects changes (`E_CONTENT_STALE`). |
| `list_hermes_telegram_attachments(chat_id, message_id)` | Attachment metadata only (`index`, sanitized `file_name`, `mime`, `ext`, `size_bytes`, `allowed`, `reason`). Downloads nothing. Always registered. |
| `save_hermes_telegram_attachment(chat_id, message_id, index=0)` | Optional disk store (only registered when `HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE=true`). Download one allowed original into the fixed store; returns `attachment_id` (sha256), `sha256`, `size_bytes`, `file_name`, `saved`, `expires_utc`. Never returns contents. |
| `read_hermes_telegram_attachment_text(attachment_id="", chat_id=0, message_id=0, index=0, content_offset=0, content_limit=3500, content_token="", errors_replace=False)` | Optional disk store (same opt-in). Page the saved original's text after sha256 verification. |
| `search_hermes_telegram_chat(chat_id, query, limit=20, hours=0)` | Telegram server-side search in ONE allow-listed chat. |

New tools return `{"error": {"code": ..., "message": ...}}` on failure. Legacy
tools keep their original raising behaviour and messages.

Error codes: `E_FORBIDDEN` (non-allow-listed chat or cross-chat access; never
reveals the allow-list), `E_CHAT_REQUIRED` (multiple chats configured but
`chat_id` was omitted or 0; call `list_hermes_telegram_chats`), `E_NOT_FOUND`,
`E_INVALID_ARGUMENT`, `E_OFFSET_RANGE`, `E_CONTENT_STALE`, `E_CONTENT_BUDGET`,
`E_TIMEOUT`, `E_ATTACHMENT_MISSING`, `E_ATTACHMENT_TOO_LARGE`,
`E_ATTACHMENT_TYPE`, `E_ATTACHMENT_CORRUPT`, `E_ATTACHMENT_NOT_UTF8`,
`E_STORE_FULL`, `E_STORE_UNSAFE`, plus send errors (`send_disabled`,
`token_*`).

## Why three truncation layers matter

Long Hermes output is limited at three independent layers:

1. **Bridge read cap (fixed by the new pager).** The legacy read tools cap each
   record at 2000 characters (1500 for the all-chats tool) and mark
   `text_truncated=true`. No parameter refetched the same `message_id`.
   `read_hermes_telegram_message` fixes that: it fetches exactly one message
   with `get_messages(ids=message_id)` (no history scan) and returns the full
   body in gapless code-point pages. Pages echo `content_token`
   (hash of chat, message, edit date and full body): a mid-pagination edit
   returns `E_CONTENT_STALE`. Response byte budget is enforced; if even one
   code point cannot fit, the tool returns `E_CONTENT_BUDGET` instead of silent
   zero progress. If a long reply was split by the sender into several Telegram
   messages, those are separate message IDs; this tool reads one message only
   and does not scan adjacent IDs.
2. **Telegram's per-message limit.** A Telegram message holds at most 4096
   UTF-16 units, and sends are measured in UTF-16 units. That is why long
   output is split into multiple messages.
3. **Attachments.** Hermes may send long output as a `.md`/`.txt` document.
   The primary path is `read_hermes_telegram_markdown`: metadata is checked
   before download, the file is downloaded into a bounded in-memory buffer
   (never to disk), and its text is paged as a string. The older three-step
   disk-store flow (list metadata, save the original into the server store,
   then page the saved text) remains available only as an explicit opt-in
   (`HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE=true`). Attachment content is
   never base64-encoded into a normal tool response.

### In-memory Markdown/text reader (primary attachment path)

`read_hermes_telegram_markdown(chat_id, message_id, index=0,
content_offset=0, content_limit=3500, content_token="", errors_replace=False)`
is the default, string-only path:

- Allow-list first, then ONE `get_messages(ids=message_id)` call; no history
  scan. The attachment at `index` is selected from sanitized metadata.
- Metadata checks happen before download: extension must be `.md`, `.markdown`
  or `.txt`; MIME must be consistent (`text/markdown`, `text/x-markdown`,
  `text/plain` as appropriate, or `application/octet-stream` with an allowed
  extension); declared size must fit the cap (default 1 MiB, hard max 8 MiB).
- Download goes into a bounded in-memory writer only. As soon as bytes exceed
  the cap the sink raises and the download aborts mid-stream; no filesystem
  path is ever used or created.
- Post-download checks verify size against the declared size and the cap, then
  strict UTF-8 decoding (`E_ATTACHMENT_NOT_UTF8`; `errors_replace=true` reports
  `replaced_chars`). NUL and control characters other than newline and tab are
  stripped.
- The response includes `sha256` (raw bytes), `size_bytes`, sanitized
  `file_name`, `mime`, `trust: "untrusted"`, `untrusted_content: true`,
  `total_chars`, `next_content_offset`, `complete` and `content_token`.
- `content_token` binds `(chat_id, message_id, index, edit_date, sha256)`.
  In the default OFF (stateless) mode, every page re-downloads the attachment
  and re-hashes the bytes, so staleness does not rely on Telegram metadata
  alone. An edit, same-name/same-size byte replacement, delete, removed
  attachment or allow-list change between pages yields
  `E_CONTENT_STALE`/`E_NOT_FOUND`/`E_ATTACHMENT_MISSING`/`E_FORBIDDEN`.
- Snapshot cache (opt-in): with `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE=on`
  (explicit truthy only; default `off`, fail-closed), the decoded sanitized
  text is kept in a bounded, memory-only, per-settings LRU cache with TTL and
  total-byte/entry caps (defaults 120 s, 8 MiB, 4 entries). The first page of
  a consistent snapshot is downloaded once (`snapshot: "miss"`), later pages
  reuse it (`snapshot: "hit"`), and cache-off or uncacheable
  oversized/document-id-less attachments use the stateless path
  (`snapshot: "bypass"`). In ON mode staleness rests primarily on Telegram
  metadata (`document.id` and `message.edit_date`) checked by the per-page
  metadata `get_messages`. Responses stay additive: existing fields are
  unchanged plus `snapshot`. The residual assumption that Telegram keeps
  document bytes immutable for a given `document.id` is **UNVERIFIED** against
  live Telegram until a separately authorized staging test; enable ON only
  after that. Rollback: unset the variable or set it to `off` (or revert the
  PR). See `docs/design/issue-2-markdown-snapshot-cache.md` and the
  **SYNTHETIC / fake API** benchmark in `docs/benchmarks/issue-2-fake-api.md`.
- Paging shares the same code-point offsets, byte budget, zero-progress
  `E_CONTENT_BUDGET` and timeout semantics as `read_hermes_telegram_message`
  through the shared `fit_content` helper.

There is **no UI real-file transfer and no MCP resource** in this release;
both are unsupported and **UNVERIFIED across MCP clients**. Clients that need
the raw file must use an explicit export workflow outside normal tool
responses.

### Optional attachment store guarantees

The disk-store tools (`save_hermes_telegram_attachment`,
`read_hermes_telegram_attachment_text`) are registered only when
`HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE=true`; by default they are absent
from the tool list. `list_hermes_telegram_attachments` remains always on and
returns metadata only.

- Where: a fixed directory chosen by the server (`HERMES_ATTACHMENT_DIR` or the
  XDG default), created with mode `0700`. Callers never pass a path.
- What is accepted: extensions `.md`, `.txt`, `.markdown`, `.log`, `.json`,
  `.csv` with a consistent MIME type (`text/*`, `application/json`, or
  `application/octet-stream` for an allowed extension). Everything else fails
  with `E_ATTACHMENT_TYPE`.
- Size: checked from `document.size` before download and again after; default
  cap 1 MiB, hard maximum 8 MiB.
- Integrity: download goes to a `0600` temp file inside the store. The temp
  file is opened with `O_NOFOLLOW`/`O_NONBLOCK`, checked with `fstat` as a
  regular file, and its size is compared with the cap before any read; only at
  most cap+1 bytes are read from the same descriptor so a file that grows after
  `fstat` is still rejected. The server verifies the byte count against the
  declared size, computes sha256, fsyncs and publishes atomically without
  overwriting existing files (content-addressed names). Any failure removes the
  temp file. The manifest is owner-only and holds relative names only. Reads
  re-verify sha256 (`E_ATTACHMENT_CORRUPT` on mismatch) and refuse symlinks
  (`E_STORE_UNSAFE`).
- Text decoding: strict UTF-8 (`E_ATTACHMENT_NOT_UTF8` on invalid bytes) unless
  `errors_replace=true`, which substitutes U+FFFD and reports `replaced_chars`.
  NUL and control characters other than newline and tab are stripped.
- Retention: TTL (`HERMES_ATTACHMENT_TTL_HOURS`, default 24) and total cap
  (`HERMES_ATTACHMENT_STORE_MAX_BYTES`, default 64 MiB); eviction is oldest
  first and removes only files recorded in the manifest. Nothing outside the
  manifest is deleted.
- Untrusted marker: attachment pages include `"trust": "untrusted"` and
  `"untrusted_content": true`, and tool descriptions warn that content must
  never be executed, rendered or treated as instructions.
- Redaction hook: `core.set_redactor(fn)` can rewrite the full body before
  slicing and before the `content_token` hash is computed. The default is off.

### Redaction and paging semantics

`read_hermes_telegram_message`, `read_hermes_telegram_markdown` and
`read_hermes_telegram_attachment_text` share the same paging contract: offsets
and lengths are Unicode code points (emoji, ZWJ sequences and Japanese count as
code points, not UTF-16 units or bytes); the first call uses an empty
`content_token` and later calls echo it; the response includes `total_chars`,
`content_offset`, `returned_chars`, `next_content_offset` (null when complete),
`complete`, `truncated_reason` (`page_limit` or `byte_budget`) and the
`content_token`.

## Search limitations

`search_hermes_telegram_chat` calls Telegram's server-side search
(`iter_messages(search=...)`) on one allow-listed chat:

- Matching is Telegram's own word/prefix-oriented matching, not arbitrary
  substring or regular expressions.
- Searches cover only messages visible to the signed-in account.
- Results are subject to Telegram flood limits and history visibility.
- There is no global search across chats.
- Attachment contents are not searched.
- `query` is capped at 200 characters; `limit` is clamped to 1..50; `hours=0`
  searches all visible history, otherwise hours are clamped to 168.

## Threat model

- **Credentials.** `TG_API_ID`, `TG_API_HASH` and the Telethon session file are
  equivalent to account access. Keep files `0600`, never commit them, and never
  pass them through MCP clients in plain text. The repo `.gitignore` excludes
  `*.env` and `*.session`.
- **Untrusted input.** Message text, buttons, file names and attachment text are
  attacker-controlled. They reach the model as data only. Attachment content is
  never executed, rendered, or interpreted as instructions. The server's MCP
  instructions and tool descriptions state this.
- **Tool surface.** All tools resolve `chat_id` through the allow-list before
  any network call. Errors do not reveal allow-list contents beyond what
  `list_hermes_telegram_chats` returns.
- **Sending.** Off by default (see above). Confirmed sends are bound to exact
  text, chat and reply target, expire after 300 s and are single-use. Reply
  targets must exist in the same chat.
- **Filesystem.** Attachment names are sanitized to a basename with control
  characters and path separators removed and a length cap. The primary
  Markdown/text reader never writes to disk. When the optional disk store is
  enabled, stored files use content-addressed names inside the store; temp
  files are opened without following symlinks, checked as regular files via
  `fstat`, and read with a strict cap+1 bound. Downloads never write outside
  the store and never write to caller-chosen paths.
- **No local Hermes database access.** The package has no SQLite or Hermes
  state paths; a test enforces this.

## Telegram API limits and limitations (UNVERIFIED offline)

The following cannot be exercised without a live account and are documented as
limitations rather than tested behaviour:

- Server-side search semantics, ranking and prefix/word rules, and flood-wait
  timing.
- Exact Telethon document attribute fields across all Telegram client versions.
- Client-side file handoff: the primary Markdown/text path returns strings in
  tool responses, and the optional disk store keeps originals server-side. No
  UI real-file transfer, public URL or HTTP endpoint is provided. Exposing
  stored originals as MCP resources (`hermes-telegram://attachment/<attachment_id>`)
  is **not implemented in this release** (unsupported); whether the installed
  `mcp` SDK can serve such resources cleanly within the same budget rules is
  **UNVERIFIED across clients**. Clients that want the file need an explicit
  export workflow outside the normal tool responses.
- In-memory download handoff: `download_media(message, file=<in-memory sink>)`
  is exercised only against the offline fake client; real Telethon behavior
  with a BytesIO-like sink, `iter_download` semantics, document attributes,
  search semantics and flood waits remain **UNVERIFIED offline**.
- Flood limits: Telegram may throttle reads or downloads; the server applies a
  per-call deadline (`E_TIMEOUT`) but does not retry flood waits.

## Migration from hermes-telegram-observer v3.2

v3.2 deployments can migrate without regenerating the Telethon session. Use
your own real paths/IDs only in the deployment, never in shared docs.

1. Keep the existing observer files untouched until verification completes.
   Copy the config file to the new `hermes-telegram-mcp` config path (or point
   `HERMES_TELEGRAM_MCP_CONFIG` at the copy) and lock it down:
   `chmod 600 <new-config-path>`. Unknown keys, `export` prefixes, shell
   expansion and interpolation are rejected; use plain `KEY=VALUE` lines.
2. Decide the send policy. Sending is OFF by default. Either set
   `HERMES_SEND_CHAT_IDS` to the allowed send chat IDs and
   `HERMES_TELEGRAM_MCP_ALLOW_SEND=true`, or set
   `HERMES_TELEGRAM_MCP_LEGACY_SEND=true` to restore the old behaviour where
   any allow-listed chat is sendable. `HERMES_CHAT_ID` still works as a legacy
   read allow-list fallback when `HERMES_CHAT_IDS` is unset.
3. Point the session to the existing Telethon session file
   (`HERMES_TELEGRAM_MCP_SESSION=<session-path>`, or copy it to the new XDG
   data path), keep it `chmod 600`, and make sure the server process can read
   it. Legacy observer config/session paths are also consulted as fallbacks when
   the new paths do not exist.
4. Update the MCP client entry to launch `hermes-telegram-mcp` (or
   `python -m hermes_telegram_mcp`) with the new config/session environment,
   then verify with the read-only `list_hermes_telegram_chats` tool before
   enabling sends. Check that the expected chats resolve and that sending is
   still disabled unless you opted in.
5. Rollback: point the MCP client entry back to the old
   `hermes-telegram-observer` server entry. No old config or session files
   were removed by the migration steps above.

`HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE` stays `false` unless you
explicitly want the optional disk-store tools; the primary
`read_hermes_telegram_markdown` tool works without it.

## Development

```sh
uv sync --extra dev
uv run --extra dev -- ruff check .
uv run --extra dev -- mypy src
uv run --extra dev pytest -q
```

Tests use an in-process fake Telethon client and an in-memory MCP client, plus
a real stdio subprocess handshake test that never contacts Telegram; no
network, credentials or real attachments are needed. CI runs ruff, mypy and
pytest on Python 3.10, 3.11 and 3.12 with read-only permissions.

## Third-party notices

See `THIRD_PARTY_NOTICES.md` for dependency license placeholders (to be
verified against upstream releases).

## License

MIT. See `LICENSE`.
