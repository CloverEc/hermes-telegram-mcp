#!/usr/bin/env python3
"""Offline synthetic benchmark for Issue #2 Markdown snapshot cache.

IMPORTANT: This uses an in-process fake Telegram client. It performs NO network
access and does not model Telegram server latency, flood limits, or 429s. Results
are SYNTHETIC / fake API, not live Telegram measurements.

Run:  uv run python scripts/bench_markdown_paging.py
      uv run python scripts/bench_markdown_paging.py --output /tmp/table.md
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import hashlib
import json
import platform
import resource
import sys
import time
import tracemalloc
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from hermes_telegram_mcp import config, core  # noqa: E402

CHAT_ID = 1000000001
MESSAGE_ID = 42001
PAGE_LIMIT = 3500
CAP = 1024 * 1024  # default max_attachment_bytes (1 MiB)
FAKE_NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

SIZES: list[tuple[str, int]] = [
    ("1 KiB", 1024),
    ("10 KiB", 10 * 1024),
    ("100 KiB", 100 * 1024),
    ("near-cap (cap - 1 KiB)", CAP - 1024),
]


def make_payload(size: int) -> bytes:
    line = b"synthetic benchmark markdown line\n"
    data = (line * (size // len(line) + 1))[:size]
    return data


@dataclass
class FakeMessage:
    id: int
    document: Any
    text: str = "attachment"
    date: datetime = field(default_factory=lambda: FAKE_NOW)
    edit_date: datetime | None = None


class FakeSink:
    """Minimal bounded memory sink compatible with the benchmark payload cap."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.chunks: list[bytes] = []
        self.size = 0

    def write(self, chunk: bytes) -> int:
        self.chunks.append(bytes(chunk))
        self.size += len(chunk)
        return len(chunk)

    def getvalue(self) -> bytes:
        return b"".join(self.chunks)


class FakeClient:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.document = SimpleNamespace(
            id=900001,
            access_hash=12345678,
            dc_id=2,
            size=len(payload),
            mime_type="text/markdown",
            attributes=[SimpleNamespace(file_name="bench.md")],
        )
        self.message = FakeMessage(MESSAGE_ID, self.document)
        self.download_calls = 0
        self.download_bytes = 0
        self.get_messages_calls = 0

    async def __aenter__(self) -> FakeClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def is_user_authorized(self) -> bool:
        return True

    async def get_entity(self, peer_id: int) -> Any:
        return SimpleNamespace(id=peer_id)

    async def get_messages(self, target: Any, ids: Any = None) -> Any:
        self.get_messages_calls += 1
        return self.message

    async def download_media(self, message: Any, file: Any = None) -> Any:
        self.download_calls += 1
        if file is None:
            self.download_bytes += len(self.payload)
            return self.payload
        file.write(self.payload)
        self.download_bytes += len(self.payload)
        return file


def build_settings(cache_enabled: bool) -> config.BridgeSettings:
    return config.BridgeSettings(
        api_id=123456,
        api_hash="fake-api-hash",
        chat_ids=(CHAT_ID,),
        send_chat_ids=(),
        allow_send=False,
        legacy_send=False,
        session_path=Path("/nonexistent/fake-telegram.session"),
        max_attachment_bytes=CAP,
        response_budget_bytes=65536,
        attachment_dir=Path("/nonexistent/attachments"),
        call_timeout_s=30.0,
        attachment_ttl_hours=24,
        attachment_store_max_bytes=64 * 1024 * 1024,
        enable_attachment_store=False,
        markdown_cache_enabled=cache_enabled,
    )


async def drain(
    payload: bytes, *, cache_enabled: bool
) -> tuple[list[dict[str, Any]], FakeClient]:
    fake = FakeClient(payload)
    bridge = core.Bridge(
        settings_loader=lambda: build_settings(cache_enabled),
        client_factory=lambda _settings: fake,
        clock=lambda: FAKE_NOW,
    )
    pages: list[dict[str, Any]] = []
    offset = 0
    token = ""
    while True:
        page = await bridge.read_markdown(
            CHAT_ID,
            MESSAGE_ID,
            content_offset=offset,
            content_limit=PAGE_LIMIT,
            content_token=token,
        )
        pages.append(page)
        if page["complete"]:
            break
        offset = page["next_content_offset"]
        token = page["content_token"]
    await bridge.aclose()
    return pages, fake


async def run_case(name: str, size: int, cache_enabled: bool) -> dict[str, Any]:
    payload = make_payload(size)
    # Warm imports/config paths outside the measured window but keep fake fresh.
    core.configure(None)
    gc.collect()
    tracemalloc.start()
    started = time.perf_counter()
    pages, fake = await drain(payload, cache_enabled=cache_enabled)
    wall_s = time.perf_counter() - started
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert "".join(page["text"] for page in pages) == payload.decode("utf-8")
    assert hashlib.sha256(payload).hexdigest() == pages[0]["sha256"]
    response_bytes = sum(
        len(json.dumps(page, ensure_ascii=False).encode("utf-8")) for page in pages
    )
    statuses = [page["snapshot"] for page in pages]
    return {
        "name": name,
        "size": size,
        "cache": "explicit ON (cache)" if cache_enabled else "default OFF (stateless)",
        "pages": len(pages),
        "downloads": fake.download_calls,
        "transferred": fake.download_bytes,
        "get_messages": fake.get_messages_calls,
        "response_bytes": response_bytes,
        "wall_ms": wall_s * 1000.0,
        "tracemalloc_peak": peak_bytes,
        "statuses": statuses,
    }


async def benchmark(*, quick: bool = False) -> list[dict[str, Any]]:
    # Unmeasured warm-up so lazy imports/allocations do not skew the first row.
    await drain(b"warmup\n", cache_enabled=True)
    rows: list[dict[str, Any]] = []
    sizes = SIZES[:2] if quick else SIZES
    for name, size in sizes:
        for cache_enabled in (False, True):
            rows.append(await run_case(name, size, cache_enabled))
    return rows


def render_markdown(rows: list[dict[str, Any]]) -> str:
    ru_maxrss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    lines = [
        "# Issue #2 benchmark — SYNTHETIC / fake API",
        "",
        "> **SYNTHETIC / FAKE API — NOT live Telegram.**",
        "> Generated by `scripts/bench_markdown_paging.py` using an in-process fake",
        "> Telegram client. No network calls, no real Telegram timing, no flood/429",
        "> modeling. Relative timings and byte counts are deterministic except wall",
        "> latency and peak memory.",
        "",
        "## Methodology",
        "",
        f"- Python {platform.python_version()} on {platform.platform()}.",
        f"- Attachment sizes: 1 KiB, 10 KiB, 100 KiB, near-cap ({CAP - 1024} bytes;",
        f"  default attachment cap `{CAP}` bytes = 1 MiB), ASCII Markdown body.",
        f"- Page limit: {PAGE_LIMIT} code points; each page call still performs one",
        "  fake `get_messages(ids=message_id)` metadata request.",
        "- `default OFF (stateless)` vs `explicit ON (cache)` uses identical fake",
        "  payloads and settings; every scenario starts with a fresh Bridge/cache;",
        "  pages are drained gaplessly until complete.",
        "- `Bytes transferred` counts attachment bytes passed to the fake download sink;",
        "  `Response bytes` is the sum of UTF-8 JSON sizes of all returned pages.",
        "- `Wall` includes fake processing only (not Telegram latency).",
        "- Peak memory is `tracemalloc` peak allocated during the measured drain",
        "  (started after payload creation; Python allocations only).",
        "- Process-wide `resource.getrusage(RUSAGE_SELF).ru_maxrss` at end:",
        f"  `{ru_maxrss:,}` (platform-dependent unit: bytes on macOS, KiB on Linux);",
        "  it is a high-water mark for the whole process, not per row.",
        "- `explicit ON (cache)` `snapshot` statuses: first page `miss`, later pages",
        "  `hit`; `default OFF (stateless)` reports `bypass` on every page.",
        "",
        "## Results",
        "",
        "| Size | Mode | Pages | download_media calls | Bytes transferred | "
        "get_messages calls | Response bytes | Wall (ms) | "
        "Peak memory (tracemalloc KiB) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(
            "| {name} | {cache} | {pages} | {downloads} | {transferred} | "
            "{get_messages} | {response_bytes} | {wall_ms:.1f} | {peak:.1f} |".format(
                name=row["name"],
                cache=row["cache"],
                pages=row["pages"],
                downloads=row["downloads"],
                transferred=f"{row['transferred']:,}",
                get_messages=row["get_messages"],
                response_bytes=f"{row['response_bytes']:,}",
                wall_ms=row["wall_ms"],
                peak=row["tracemalloc_peak"] / 1024.0,
            )
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- With `explicit ON (cache)`, each consistent snapshot is downloaded once",
            "  regardless of page count; metadata `get_messages` calls remain one per page.",
            "- `default OFF (stateless)` re-downloads the full attachment on every page",
            "  and re-hashes the downloaded bytes.",
            "- Live Telegram transfer time, rate-limit/flood behavior, and the",
            "  immutability of document bytes per document id remain **UNVERIFIED**",
            "  until a separately authorized read-only staging test.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "docs" / "benchmarks" / "issue-2-fake-api.md",
        help="Markdown output file (default: docs/benchmarks/issue-2-fake-api.md)",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Run only the 1 KiB and 10 KiB sizes (for smoke tests)",
    )
    args = parser.parse_args(argv)
    rows = asyncio.run(benchmark(quick=args.quick))
    text = render_markdown(rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
