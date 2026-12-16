"""Issue #2: Markdown/TXT snapshot cache (fake API only, no network or disk)."""

from __future__ import annotations

import asyncio
import builtins
import hashlib
import logging
import os
from datetime import timedelta

import pytest
from conftest import (
    FAKE_CHAT_A,
    FAKE_CHAT_B,
    FAKE_NOW,
    FakeMessage,
    make_document,
)

from hermes_telegram_mcp import config, core, server

MSG = 40001
MSG2 = 40002
MSG3 = 40003
MSG4 = 40004
MSG5 = 40005


def add_markdown(
    fake,
    message_id: int = MSG,
    payload: bytes = b"# Title\nbody\n",
    *,
    chat_id: int = FAKE_CHAT_A,
    file_name: str = "notes.md",
    mime: str = "text/markdown",
    declared_size: int | None | object = None,
    edit_date=None,
    document_id: object = "auto",
) -> FakeMessage:
    from conftest import _AUTO_DOCUMENT_ID

    size = len(payload) if declared_size is None else declared_size
    kwargs = {}
    if document_id != "auto":
        kwargs["document_id"] = document_id
    else:
        kwargs["document_id"] = _AUTO_DOCUMENT_ID
    message = FakeMessage(
        message_id,
        text="attachment",
        document=make_document(file_name, mime, size, **kwargs),
        edit_date=edit_date,
    )
    fake.add(chat_id, message)
    fake.downloads[message_id] = payload
    return message


async def drain_markdown(
    bridge: core.Bridge,
    message_id: int = MSG,
    *,
    chat_id: int = FAKE_CHAT_A,
    content_limit: int = 37,
    index: int = 0,
    errors_replace: bool = False,
) -> list[dict]:
    pages: list[dict] = []
    offset = 0
    token = ""
    while True:
        page = await bridge.read_markdown(
            chat_id,
            message_id,
            index=index,
            content_offset=offset,
            content_limit=content_limit,
            content_token=token,
            errors_replace=errors_replace,
        )
        pages.append(page)
        if page["complete"]:
            break
        offset = page["next_content_offset"]
        token = page["content_token"]
    return pages


async def test_stable_43_page_read_downloads_once_with_43_metadata_calls(
    bridge: core.Bridge, fake
) -> None:
    body = "".join(f"line {i:05d} markdown snapshot body\n" for i in range(4700))
    payload = body.encode("utf-8")
    # Trim/pad to the QA-reported 143,304-byte body without breaking UTF-8.
    payload = payload[:143304]
    body = payload.decode("utf-8")
    add_markdown(fake, MSG, payload, file_name="large.md")
    pages = await drain_markdown(bridge, content_limit=3400)
    assert len(pages) == 43
    assert "".join(page["text"] for page in pages) == body
    assert "".join(page["text"] for page in pages).encode("utf-8") == payload
    assert len(fake.download_calls) == 1
    assert len(fake.get_messages_calls) == 43
    assert fake.download_bytes == 143304
    assert pages[0]["snapshot"] == "miss"
    assert all(page["snapshot"] == "hit" for page in pages[1:])
    assert {page["sha256"] for page in pages} == {
        hashlib.sha256(payload).hexdigest()
    }
    assert len({page["content_token"] for page in pages}) == 1
    assert pages[-1]["complete"] is True
    assert pages[-1]["next_content_offset"] is None


async def test_same_name_same_size_replacement_is_stale_and_fresh_read_is_new(
    bridge: core.Bridge, fake
) -> None:
    payload = b"alpha version one\nsecond\n"
    add_markdown(fake, MSG, payload)
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=4)
    assert first["snapshot"] == "miss"
    replacement = b"omega version two\nsecond\n"
    assert len(replacement) == len(payload)
    fake.replace_document(FAKE_CHAT_A, MSG, replacement, file_name="notes.md")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(
            FAKE_CHAT_A,
            MSG,
            content_offset=first["next_content_offset"],
            content_limit=4,
            content_token=first["content_token"],
        )
    assert excinfo.value.code == "E_CONTENT_STALE"
    fresh = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert fresh["text"] == "omega version two\nsecond\n"
    assert fresh["sha256"] == hashlib.sha256(replacement).hexdigest()
    assert fresh["content_token"] != first["content_token"]
    assert len(fake.download_calls) == 2


async def test_edit_date_change_only_is_stale(bridge: core.Bridge, fake) -> None:
    payload = b"stable bytes\nline two\n"
    message = add_markdown(fake, MSG, payload)
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=4)
    message.edit_date = FAKE_NOW + timedelta(seconds=1)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(
            FAKE_CHAT_A,
            MSG,
            content_offset=first["next_content_offset"],
            content_limit=4,
            content_token=first["content_token"],
        )
    assert excinfo.value.code == "E_CONTENT_STALE"
    assert len(fake.download_calls) == 2


async def test_deleted_message_mid_read_drops_cache_entry(
    bridge: core.Bridge, fake
) -> None:
    add_markdown(fake, MSG, b"some text for paging\n")
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=4)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 1
    fake.delete_message(FAKE_CHAT_A, MSG)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(
            FAKE_CHAT_A,
            MSG,
            content_offset=first["next_content_offset"],
            content_limit=4,
            content_token=first["content_token"],
        )
    assert excinfo.value.code == "E_NOT_FOUND"
    assert len(cache) == 0
    assert cache.total_bytes == 0


async def test_attachment_removed_mid_read_drops_cache_entry(
    bridge: core.Bridge, fake
) -> None:
    add_markdown(fake, MSG, b"some text for paging\n")
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=4)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 1
    fake.remove_attachment(FAKE_CHAT_A, MSG)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(
            FAKE_CHAT_A,
            MSG,
            content_offset=first["next_content_offset"],
            content_limit=4,
            content_token=first["content_token"],
        )
    assert excinfo.value.code == "E_ATTACHMENT_MISSING"
    assert len(cache) == 0


async def test_allowlist_change_invalidates_removed_peer(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_markdown(fake, MSG, b"cached text\n")
    await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=4)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 1
    settings_box.replace(chat_ids=(FAKE_CHAT_B,))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(
            FAKE_CHAT_A, MSG, content_limit=4, content_offset=0, content_token=""
        )
    assert excinfo.value.code == "E_FORBIDDEN"
    assert len(cache) == 0
    assert fake.download_calls == [MSG]
    assert len(fake.get_messages_calls) == 1


async def test_non_allowlisted_chat_never_touches_cache_or_client(
    bridge: core.Bridge, fake
) -> None:
    class SpyCache:
        def __getattr__(self, name):
            raise AssertionError(f"cache touched: {name}")

    bridge._markdown_snapshots = SpyCache()  # type: ignore[assignment]
    add_markdown(fake, MSG, b"secret chat text\n", chat_id=FAKE_CHAT_B)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(1000000003, MSG)
    assert excinfo.value.code == "E_FORBIDDEN"
    assert fake.download_calls == []
    assert fake.get_messages_calls == []
    assert fake.entity_calls == []


async def test_cross_chat_isolation_with_identical_metadata(
    bridge: core.Bridge, fake
) -> None:
    payload_a = b"chat A text\n"
    payload_b = b"chat B text\n"
    for chat, payload in ((FAKE_CHAT_A, payload_a), (FAKE_CHAT_B, payload_b)):
        message = FakeMessage(
            MSG,
            text="attachment",
            document=make_document("same.md", "text/markdown", len(payload), document_id=777777),
        )
        fake.add(chat, message)
        fake.downloads[MSG] = payload
        # downloads are keyed by message id in the fake; use per-chat override below.
        message._payload = payload  # type: ignore[attr-defined]

    def override(message, payload):
        return getattr(message, "_payload", payload)

    fake.download_override = override
    page_a = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    page_b = await bridge.read_markdown(FAKE_CHAT_B, MSG)
    assert page_a["text"] == payload_a.decode()
    assert page_b["text"] == payload_b.decode()
    assert page_a["chat_id"] == FAKE_CHAT_A
    assert page_b["chat_id"] == FAKE_CHAT_B
    assert len(fake.download_calls) == 2
    assert page_a["snapshot"] == "miss"
    assert page_b["snapshot"] == "miss"
    # Each chat gets its own hit.
    again_a = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    again_b = await bridge.read_markdown(FAKE_CHAT_B, MSG)
    assert again_a["snapshot"] == "hit"
    assert again_b["snapshot"] == "hit"
    assert len(fake.download_calls) == 2


async def test_ttl_expiry_uses_monotonic_clock(bridge: core.Bridge, fake) -> None:
    add_markdown(fake, MSG, b"ttl payload\n")
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert first["snapshot"] == "miss"
    fake.monotonic += 121.0
    second = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert second["snapshot"] == "miss"
    assert len(fake.download_calls) == 2
    fake.monotonic += 10.0
    third = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert third["snapshot"] == "hit"
    assert len(fake.download_calls) == 2


async def test_entry_cap_evicts_least_recently_used(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(markdown_cache_max_entries=2)
    for message_id in (MSG, MSG2, MSG3):
        add_markdown(fake, message_id, f"payload {message_id}\n".encode())
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG))["snapshot"] == "miss"
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG2))["snapshot"] == "miss"
    # Touch MSG so MSG2 becomes least recently used.
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG))["snapshot"] == "hit"
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG3))["snapshot"] == "miss"
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 2
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG))["snapshot"] == "hit"
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG2))["snapshot"] == "miss"
    assert fake.download_calls == [MSG, MSG2, MSG3, MSG2]


async def test_total_bytes_cap_evicts_oldest(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(markdown_cache_max_bytes=15, markdown_cache_max_entries=4)
    add_markdown(fake, MSG, b"0123456789ab")  # 12 bytes
    add_markdown(fake, MSG2, b"abcdefghijkl")  # 12 bytes
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG))["snapshot"] == "miss"
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG2))["snapshot"] == "miss"
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 1 and cache.total_bytes == 12
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG))["snapshot"] == "miss"
    assert fake.download_calls == [MSG, MSG2, MSG]


async def test_oversize_for_cache_bypasses_but_still_serves(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(markdown_cache_max_bytes=5)
    payload = b"0123456789"
    add_markdown(fake, MSG, payload)
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert first["text"] == payload.decode()
    assert first["snapshot"] == "bypass"
    second = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert second["text"] == payload.decode()
    assert second["snapshot"] == "bypass"
    assert fake.download_calls == [MSG, MSG]
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 0


async def test_errors_replace_mode_is_part_of_cache_key(
    bridge: core.Bridge, fake
) -> None:
    payload = b"ok \xff\xfe bad"
    add_markdown(fake, MSG, payload, file_name="bad.txt", mime="text/plain")
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG, errors_replace=True)
    assert page["snapshot"] == "miss"
    assert page["errors_replaced"] is True
    assert page["text"] == "ok \ufffd\ufffd bad"
    hit = await bridge.read_markdown(FAKE_CHAT_A, MSG, errors_replace=True)
    assert hit["snapshot"] == "hit"
    assert len(fake.download_calls) == 1
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG, errors_replace=False)
    assert excinfo.value.code == "E_ATTACHMENT_NOT_UTF8"
    assert len(fake.download_calls) == 2
    assert len(bridge._markdown_snapshots or []) == 1


async def test_parallel_same_key_requests_share_one_download(
    bridge: core.Bridge, fake
) -> None:
    payload = b"parallel text\n" * 20
    add_markdown(fake, MSG, payload)
    fake.download_delay = 0.05
    pages = await asyncio.gather(
        *[
            bridge.read_markdown(FAKE_CHAT_A, MSG, content_offset=offset, content_limit=17)
            for offset in range(0, 85, 17)
        ]
    )
    assert len(fake.download_calls) == 1
    assert fake.download_bytes == len(payload)
    assert len(fake.get_messages_calls) == 5
    assert all(page["text"] == payload.decode()[page["content_offset"] :][:17] for page in pages)


async def test_leader_cancel_does_not_cancel_shared_download_for_waiters(
    bridge: core.Bridge, fake
) -> None:
    payload = b"leader cancel payload\n"
    add_markdown(fake, MSG, payload)
    fake.download_delay = 0.15
    leader = asyncio.create_task(bridge.read_markdown(FAKE_CHAT_A, MSG))
    waiters = [
        asyncio.create_task(bridge.read_markdown(FAKE_CHAT_A, MSG)) for _ in range(3)
    ]
    for _ in range(200):
        if fake.active_downloads:
            break
        await asyncio.sleep(0.001)
    assert fake.active_downloads == 1
    await asyncio.sleep(0.01)
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    results = await asyncio.gather(*waiters)
    assert all(page["text"] == payload.decode() for page in results)
    assert len(fake.download_calls) == 1


async def test_last_waiter_cancel_aborts_download_and_next_call_redownloads(
    bridge: core.Bridge, fake
) -> None:
    payload = b"cancel only waiter\n"
    add_markdown(fake, MSG, payload)
    fake.download_delay = 0.2
    task = asyncio.create_task(bridge.read_markdown(FAKE_CHAT_A, MSG))
    for _ in range(200):
        if fake.active_downloads:
            break
        await asyncio.sleep(0.001)
    assert fake.active_downloads == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 0
    fake.download_delay = 0.0
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert page["text"] == payload.decode()
    assert page["snapshot"] == "miss"
    assert len(fake.download_calls) == 2


async def test_download_failure_leaves_no_entry_and_next_call_redownloads(
    bridge: core.Bridge, fake
) -> None:
    payload = b"failure payload\n"
    add_markdown(fake, MSG, payload)

    def boom(message, original):
        raise RuntimeError("fake download failed")

    fake.download_override = boom
    with pytest.raises(RuntimeError):
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 0
    fake.download_override = None
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert page["text"] == payload.decode()
    assert page["snapshot"] == "miss"
    assert len(fake.download_calls) == 2


async def test_size_cap_abort_leaves_no_entry_and_next_call_redownloads(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(max_attachment_bytes=100)
    payload = b"x" * 150
    add_markdown(fake, MSG, payload, declared_size=90)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 0
    # Fix declared size to a legal value but keep cap; still too large and rejected.
    with pytest.raises(core.ToolFailure):
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert len(fake.download_calls) == 2


async def test_timeout_leaves_no_entry_and_next_call_redownloads(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(call_timeout_s=0.05)
    payload = b"timeout payload\n"
    add_markdown(fake, MSG, payload)
    fake.download_delay = 0.2
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_TIMEOUT"
    await asyncio.sleep(0)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 0
    fake.download_delay = 0.0
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert page["text"] == payload.decode()
    assert len(fake.download_calls) == 2


async def test_global_download_semaphore_bounds_concurrency(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(markdown_cache_max_downloads=1)
    for message_id in (MSG, MSG2, MSG3):
        add_markdown(fake, message_id, f"sem {message_id}\n".encode())
    fake.download_delay = 0.03
    await asyncio.gather(
        *(bridge.read_markdown(FAKE_CHAT_A, message_id) for message_id in (MSG, MSG2, MSG3))
    )
    assert fake.max_active_downloads == 1
    assert len(fake.download_calls) == 3

    settings_box.replace(markdown_cache_max_downloads=2)
    for message_id in (MSG4, MSG5):
        add_markdown(fake, message_id, f"sem {message_id}\n".encode())
    fake.max_active_downloads = 0
    fake.download_delay = 0.05
    await asyncio.gather(
        *(bridge.read_markdown(FAKE_CHAT_A, message_id) for message_id in (MSG4, MSG5))
    )
    assert fake.max_active_downloads <= 2


async def test_shutdown_lifespan_clears_cache_and_cancels_inflight(
    bridge: core.Bridge, fake
) -> None:
    add_markdown(fake, MSG, b"cached\n")
    await bridge.read_markdown(FAKE_CHAT_A, MSG)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 1
    add_markdown(fake, MSG2, b"slow in flight\n")
    fake.download_delay = 0.5
    inflight = asyncio.create_task(bridge.read_markdown(FAKE_CHAT_A, MSG2))
    for _ in range(200):
        if fake.active_downloads:
            break
        await asyncio.sleep(0.001)
    assert fake.active_downloads == 1
    async with server.lifespan(None):  # type: ignore[arg-type]
        pass
    result = (await asyncio.gather(inflight, return_exceptions=True))[0]
    assert isinstance(result, asyncio.CancelledError)
    assert len(cache) == 0
    assert cache.total_bytes == 0
    assert fake.active_downloads == 0


async def test_cache_off_flag_redownloads_each_page(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(markdown_cache_enabled=False)
    payload = b"cache off text body\n" * 3
    add_markdown(fake, MSG, payload)
    pages = await drain_markdown(bridge, content_limit=7)
    assert len(pages) > 1
    assert fake.download_calls == [MSG] * len(pages)
    assert all(page["snapshot"] == "bypass" for page in pages)
    assert "".join(page["text"] for page in pages) == payload.decode()
    assert bridge._markdown_snapshots is None


async def test_turning_cache_off_after_hit_drops_entries_and_bypasses(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_markdown(fake, MSG, b"toggle payload\n")
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG))["snapshot"] == "miss"
    assert (await bridge.read_markdown(FAKE_CHAT_A, MSG))["snapshot"] == "hit"
    settings_box.replace(markdown_cache_enabled=False)
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert page["snapshot"] == "bypass"
    assert len(fake.download_calls) == 2


async def test_document_without_id_bypasses_cache(
    bridge: core.Bridge, fake
) -> None:
    payload = b"no document id payload\n" * 2
    add_markdown(fake, MSG, payload, document_id=None)
    pages = await drain_markdown(bridge, content_limit=8)
    assert len(pages) > 1
    assert all(page["snapshot"] == "bypass" for page in pages)
    assert fake.download_calls == [MSG] * len(pages)
    cache = bridge._markdown_snapshots
    assert cache is not None and len(cache) == 0


async def test_cache_path_never_writes_to_disk_or_logs_marker(
    bridge: core.Bridge, fake, tmp_path, monkeypatch, caplog
) -> None:
    marker = "ISSUE2_SECRET_MARKER_TEXT_9f8e7d"
    payload = (marker + "\nline two\nline three\n").encode()
    add_markdown(fake, MSG, payload)
    before = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    monkeypatch.setattr(
        builtins,
        "open",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("disk open")),
    )
    monkeypatch.setattr(
        os,
        "open",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("os.open")),
    )
    caplog.set_level(logging.DEBUG)
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=6)
    second = await bridge.read_markdown(
        FAKE_CHAT_A,
        MSG,
        content_offset=first["next_content_offset"],
        content_limit=6,
        content_token=first["content_token"],
    )
    third = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert first["snapshot"] == "miss" and second["snapshot"] == "hit"
    assert third["snapshot"] == "hit"
    assert marker not in caplog.text
    assert first["content_token"] not in caplog.text
    after = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    assert after == before


async def test_cached_token_matches_old_formula_from_fresh_download(
    bridge: core.Bridge, fake
) -> None:
    payload = b"token compatibility payload\n" * 2
    message = add_markdown(fake, MSG, payload, edit_date=FAKE_NOW + timedelta(minutes=1))
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=10)
    second = await bridge.read_markdown(
        FAKE_CHAT_A,
        MSG,
        content_offset=first["next_content_offset"],
        content_limit=10,
        content_token=first["content_token"],
    )
    expected = core.markdown_content_token(
        FAKE_CHAT_A,
        message.id,
        0,
        message.edit_date,
        hashlib.sha256(payload).hexdigest(),
    )
    assert first["content_token"] == expected
    assert second["content_token"] == expected
    assert first["sha256"] == hashlib.sha256(payload).hexdigest()


async def test_config_defaults_flags_and_hard_maxima() -> None:
    assert config.parse_markdown_cache_enabled({}) is True
    assert config.parse_markdown_cache_enabled({config.MARKDOWN_CACHE_ENV: "on"}) is True
    assert config.parse_markdown_cache_enabled({config.MARKDOWN_CACHE_ENV: "off"}) is False
    assert config.parse_markdown_cache_enabled({config.MARKDOWN_CACHE_ENV: "false"}) is False
    assert config.parse_markdown_cache_ttl_s({}) == 120
    assert config.parse_markdown_cache_ttl_s({config.MARKDOWN_CACHE_TTL_ENV: "99999"}) == 900
    assert config.parse_markdown_cache_ttl_s({config.MARKDOWN_CACHE_TTL_ENV: "0"}) == 1
    assert config.parse_markdown_cache_max_bytes({}) == 8 * 1024 * 1024
    assert (
        config.parse_markdown_cache_max_bytes(
            {config.MARKDOWN_CACHE_MAX_BYTES_ENV: str(10**12)}
        )
        == 64 * 1024 * 1024
    )
    assert config.parse_markdown_cache_max_bytes(
        {config.MARKDOWN_CACHE_MAX_BYTES_ENV: "0"}
    ) == 0
    assert config.parse_markdown_cache_max_entries({}) == 4
    assert (
        config.parse_markdown_cache_max_entries(
            {config.MARKDOWN_CACHE_MAX_ENTRIES_ENV: "1000"}
        )
        == 32
    )
    assert config.parse_markdown_cache_max_downloads({}) == 2
    assert (
        config.parse_markdown_cache_max_downloads(
            {config.MARKDOWN_CACHE_MAX_DOWNLOADS_ENV: "100"}
        )
        == 8
    )
    assert config.parse_markdown_cache_max_downloads(
        {config.MARKDOWN_CACHE_MAX_DOWNLOADS_ENV: "0"}
    ) == 1
