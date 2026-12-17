# Issue #2 design note: Markdown/TXT snapshot cache

Status: implemented as **default OFF / opt-in** behind
`HERMES_TELEGRAM_MCP_MARKDOWN_CACHE` (owner decision recorded; ON only for an
explicit truthy `on`/`true`/`yes`/`1`, any other value including invalid ones
fails closed to OFF), memory-only and bounded. With the variable unset the tool
behaves as before: stateless per-page re-download and byte re-hash. This note
records the design decision and the **UNVERIFIED** assumptions that require a
separately authorized read-only staging test against live Telegram.

## Problem

`read_hermes_telegram_markdown` pages a `.md`/`.markdown`/`.txt` attachment by
Unicode code points. Previously every page call re-downloaded the entire
attachment into memory, so a 43-page read transferred the body 43 times. Every
page call already performs exactly one cheap metadata
`get_messages(ids=message_id)` request (no download).

## Design decision

Keep the existing per-page metadata request as the version check and avoid
re-downloading when the attachment snapshot is unchanged:

- Snapshot key includes:
  `(peer_id, message_id, index, document.id, document.access_hash,
  document.size, document.dc_id, message.edit_date, sanitized file_name, mime,
  errors_replace)`.
- The cached object is the immutable decoded, sanitized text plus its
  `sha256`, byte size, replacement count and `errors_replace` mode. Raw bytes are
  dropped once the sha256 is computed; only one decoded representation is
  retained. No attachment text, bytes, tokens or filenames are logged, and no
  cache path writes to disk.
- `content_token` keeps the previous formula
  `(chat_id, message_id, index, edit_date, sha256 of raw bytes)`, so tokens are
  wire-compatible with the previous release. A cached snapshot supplies the
  sha256. A caller token from an older snapshot, an `edit_date` change, or a
  replacement document (including same filename and same size, which receives a
  new `document.id`) misses the cache and produces `E_CONTENT_STALE` as before.
- Documents without a usable `id` (for example `None`) are not cacheable and
  take the existing stateless re-download path.
- Allow-list resolution (`_resolve`) happens strictly before any cache lookup
  or network call. Keys include `peer_id`, so chats never share entries. Cache
  entries for a peer are dropped when its allow-list membership changes. Deleted
  messages and removed attachments drop that chat/message's entries and return
  the existing `E_NOT_FOUND` / `E_ATTACHMENT_MISSING` errors.
- One cache instance belongs to each server settings/bridge instance (no module
  global shared across tenants or tests). A snapshot larger than the total
  cache byte cap is never stored and is served via the stateless path
  (`snapshot: "bypass"`).

### Staleness semantics (important)

Staleness detection now rests on Telegram metadata (`document.id` and
`message.edit_date`) rather than re-hashing downloaded bytes on every page. The
residual assumption is that **Telegram document bytes are immutable for a given
`document.id`** (and that an in-place content replacement changes the document
id or `edit_date`). That assumption is **UNVERIFIED against live Telegram** until
a separately authorized read-only staging test. If the assumption were violated
(same document id and same edit_date but different bytes), a cached page could
serve the earlier snapshot for the cache TTL or until eviction; setting
`HERMES_TELEGRAM_MCP_MARKDOWN_CACHE=off` restores per-page re-download and
re-hash behaviour.

Response notes no longer claim every call re-downloads. Tool schemas, the 11/13
tool surface, legacy five tools, store/send defaults, size caps, strict UTF-8 +
`errors_replace`, code-point offsets, response budget, timeout and zero-progress
semantics are unchanged. Responses are additive-only: existing keys remain and
a new `snapshot` field reports `"hit"`, `"miss"` or `"bypass"`.

## Limits and eviction

Configuration (`off|on`, default `off`; ON only for explicit `on`/`true`/`yes`/`1`, invalid => OFF):

| Knob | Default | Hard maximum / range |
| --- | --- | --- |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE` | `off` | `on` / `off` (fail-closed) |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_TTL_S` | 120 s | 900 s (minimum 1) |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_BYTES` | 8 MiB | 64 MiB (0 disables caching) |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_ENTRIES` | 4 | 32 (0 disables caching) |
| `HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_DOWNLOADS` | 2 | 8 (minimum 1) |

Eviction enforces TTL using a monotonic clock, LRU by access, total cached
bytes and entry count. In-flight downloads use single-flight per snapshot key:
concurrent requests for the same key share one download via a shielded task;
cancellation of one waiter does not cancel the shared download while other
waiters remain, and cancellation of the last waiter aborts it. Failures,
cancellations, timeouts and size-cap aborts leave no partial cache entries.
A global semaphore bounds concurrent attachment downloads. Server shutdown via
the MCP lifespan hook clears the cache and cancels in-flight downloads.

## Owner decision: default OFF / opt-in

The owner decision is recorded: the cache ships **default OFF** so that
unsetting the flag changes nothing relative to the previous release (per-page
re-download plus byte re-hash, additive `snapshot: "bypass"`). The snapshot
cache remains fully implemented and is enabled only by an explicit truthy
`HERMES_TELEGRAM_MCP_MARKDOWN_CACHE` (`on`/`true`/`yes`/`1`); unset, empty,
whitespace, false-like and invalid values leave it OFF (fail-closed). ON is
**UNVERIFIED** against live Telegram and should be enabled only after a
separately authorized read-only staging test. Rollback: unset the variable or
set it to `off`, or revert the PR.

## Benchmarks

`scripts/bench_markdown_paging.py` produces a synthetic offline fake-API
comparison (`default OFF (stateless)` vs `explicit ON (cache)`) for 1 KiB,
10 KiB, 100 KiB and near-cap bodies at
a 3500 code-point page limit: download calls, transferred bytes, `get_messages`
calls, response bytes, wall latency, and peak memory (`tracemalloc` peak plus a
process-wide `resource.getrusage` `ru_maxrss` note). Output:
`docs/benchmarks/issue-2-fake-api.md`, labelled **SYNTHETIC / fake API — NOT
live Telegram**. Synthetic timings must not be represented as a production
benchmark.

## UNVERIFIED (live Telegram)

- Document bytes are immutable per `document.id`; same-name/same-size
  replacement changes `document.id` and/or `edit_date`.
- Real `download_media` timing and transferred bytes with fewer calls.
- Rate-limit / 429 / flood behaviour under real usage (the fake API does not
  model these).
- Any real Telegram behavior until a separately authorized read-only staging
  test is run; no live Telegram was contacted for this issue.
