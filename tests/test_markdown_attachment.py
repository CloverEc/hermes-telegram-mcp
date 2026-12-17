"""In-memory Markdown/text attachment reader: policy, paging, safety tests."""

from __future__ import annotations

import builtins
import hashlib
import json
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

from hermes_telegram_mcp import core

MSG = 30001
JAPANESE = "日本語テキスト👩‍👩‍👧‍👧ありがとう🎉\n"
_UNSET = object()


def add_markdown(
    fake,
    message_id: int = MSG,
    payload: bytes = b"# Title\nbody\n",
    *,
    file_name: str = "notes.md",
    mime: str = "text/markdown",
    declared_size: int | None | object = _UNSET,
    edit_date=None,
) -> FakeMessage:
    size = len(payload) if declared_size is _UNSET else declared_size
    message = FakeMessage(
        message_id,
        text="attachment",
        document=make_document(file_name, mime, size),
        edit_date=edit_date,
    )
    fake.add(FAKE_CHAT_A, message)
    fake.downloads[message_id] = payload
    return message


async def drain_markdown(
    bridge: core.Bridge,
    message_id: int = MSG,
    *,
    content_limit: int = 37,
    index: int = 0,
) -> list[dict]:
    pages: list[dict] = []
    offset = 0
    token = ""
    while True:
        page = await bridge.read_markdown(
            FAKE_CHAT_A,
            message_id,
            index=index,
            content_offset=offset,
            content_limit=content_limit,
            content_token=token,
        )
        pages.append(page)
        assert page["trust"] == "untrusted"
        assert page["untrusted_content"] is True
        if page["complete"]:
            break
        offset = page["next_content_offset"]
        token = page["content_token"]
    return pages


async def test_markdown_read_is_memory_only_and_writes_no_files(
    bridge: core.Bridge, fake, settings_box, tmp_path, monkeypatch
) -> None:
    payload = b"# Memory only\nbody\n"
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
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert page["text"] == payload.decode()
    assert page["complete"] is True
    after = sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))
    assert after == before
    assert not settings_box.value.attachment_dir.exists()


async def test_japanese_emoji_zwj_gapless_reassembly(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(markdown_cache_enabled=True)
    body = JAPANESE * 20
    payload = body.encode("utf-8")
    add_markdown(fake, MSG, payload, file_name="ノート.md")
    pages = await drain_markdown(bridge, content_limit=11)
    assert len(pages) > 1
    assert "".join(page["text"] for page in pages) == body
    assert pages[0]["total_chars"] == len(body)
    assert pages[0]["sha256"] == hashlib.sha256(payload).hexdigest()
    assert pages[0]["size_bytes"] == len(payload)
    assert pages[0]["file_name"] == "ノート.md"
    assert pages[0]["mime"] == "text/markdown"
    assert len({page["content_token"] for page in pages}) == 1
    for previous, current in zip(pages, pages[1:], strict=False):
        assert current["content_offset"] == previous["next_content_offset"]
        assert previous["content_offset"] + previous["returned_chars"] == current["content_offset"]
    # Snapshot cache: the unchanged attachment is downloaded once for all pages.
    assert fake.download_calls == [MSG]


async def test_over_2000_chars_multipage_byte_identical_reassembly(
    bridge: core.Bridge, fake
) -> None:
    body = "".join(f"line {index:04d} 日本語 👩‍👩‍👧‍👧\n" for index in range(150))
    assert len(body) > 2000
    payload = body.encode("utf-8")
    add_markdown(fake, MSG, payload, file_name="long.txt", mime="text/plain")
    pages = await drain_markdown(bridge, content_limit=2000)
    assert len(pages) > 1
    reassembled = "".join(page["text"] for page in pages)
    assert reassembled == body
    assert reassembled.encode("utf-8") == payload
    for page in pages[:-1]:
        assert page["complete"] is False
        assert page["truncated_reason"] == "page_limit"
        assert page["next_content_offset"] is not None
    assert pages[-1]["complete"] is True
    assert pages[-1]["next_content_offset"] is None
    assert {page["sha256"] for page in pages} == {hashlib.sha256(payload).hexdigest()}


async def test_edit_or_content_change_mid_pagination_is_stale(
    bridge: core.Bridge, fake
) -> None:
    payload = b"first version\nsecond line\n"
    message = add_markdown(fake, MSG, payload)
    first = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=4)
    assert first["complete"] is False
    next_offset = first["next_content_offset"]
    token = first["content_token"]

    message.edit_date = FAKE_NOW + timedelta(seconds=1)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(
            FAKE_CHAT_A,
            MSG,
            content_offset=next_offset,
            content_limit=4,
            content_token=token,
        )
    assert excinfo.value.code == "E_CONTENT_STALE"

    message.edit_date = None
    tampered = payload.replace(b"first", b"f1rst")
    assert len(tampered) == len(payload)
    # Same filename and same size, but Telegram assigns a new document id.
    fake.replace_document(FAKE_CHAT_A, MSG, tampered)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(
            FAKE_CHAT_A,
            MSG,
            content_offset=next_offset,
            content_limit=4,
            content_token=token,
        )
    assert excinfo.value.code == "E_CONTENT_STALE"

    fresh = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=4)
    assert fresh["content_token"] != token
    assert fresh["sha256"] == hashlib.sha256(tampered).hexdigest()


async def test_invalid_utf8_rejected_unless_errors_replace(
    bridge: core.Bridge, fake
) -> None:
    payload = b"ok \xff\xfe bad"
    add_markdown(fake, MSG, payload, file_name="bad.txt", mime="text/plain")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_NOT_UTF8"
    replaced = await bridge.read_markdown(FAKE_CHAT_A, MSG, errors_replace=True)
    assert replaced["errors_replaced"] is True
    assert replaced["replaced_chars"] == 2
    assert "\ufffd" in replaced["text"]
    assert replaced["sha256"] == hashlib.sha256(payload).hexdigest()


async def test_huge_declared_size_refused_before_download(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_markdown(
        fake, MSG, b"x", file_name="big.md", declared_size=2 * 1024 * 1024
    )
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    assert "2097152" in excinfo.value.message
    assert fake.download_calls == []

    settings_box.replace(max_attachment_bytes=16 * 1024 * 1024)
    add_markdown(
        fake,
        MSG + 1,
        b"x",
        file_name="huge.md",
        declared_size=9 * 1024 * 1024,
    )
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG + 1)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    assert "8388608" in excinfo.value.message
    assert fake.download_calls == []


@pytest.mark.parametrize("declared_size", [None, 5])
async def test_undeclared_or_lying_size_aborts_mid_download(
    bridge: core.Bridge,
    fake,
    settings_box,
    monkeypatch,
    declared_size: int | None,
) -> None:
    settings_box.replace(max_attachment_bytes=10)
    add_markdown(
        fake, MSG, b"x" * 100, file_name="big.txt", mime="text/plain",
        declared_size=declared_size,
    )
    fake.download_chunk_size = 4
    sinks: list[core.BoundedMemorySink] = []

    class SpySink(core.BoundedMemorySink):
        def __init__(self, limit: int) -> None:
            super().__init__(limit)
            sinks.append(self)

    monkeypatch.setattr(core, "BoundedMemorySink", SpySink)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    assert len(sinks) == 1
    sink = sinks[0]
    assert sink.overflowed is True
    assert len(sink.getvalue()) <= 10
    # Chunks of 4 bytes: 4 + 4 accepted, then the third write overflows and
    # aborts the download; the remaining chunks are never written.
    assert sink.write_calls == 3


async def test_post_download_size_mismatch_is_corrupt(
    bridge: core.Bridge, fake
) -> None:
    add_markdown(
        fake, MSG, b"hello world", file_name="notes.txt", mime="text/plain",
        declared_size=5,
    )
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_CORRUPT"
    assert "11" in excinfo.value.message and "5" in excinfo.value.message


@pytest.mark.parametrize(
    ("file_name", "mime"),
    [
        ("tool.exe", "application/octet-stream"),
        ("notes.md", "text/html"),
        ("data.json", "application/json"),
        ("notes.txt", "text/markdown"),
        ("noext", "text/plain"),
    ],
)
async def test_bad_extension_or_mime_refused_before_download(
    bridge: core.Bridge, fake, file_name: str, mime: str
) -> None:
    add_markdown(fake, MSG, b"content", file_name=file_name, mime=mime)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_TYPE"
    assert fake.download_calls == []


@pytest.mark.parametrize(
    ("file_name", "mime"),
    [
        ("notes.md", "text/markdown"),
        ("notes.md", "text/x-markdown"),
        ("notes.md", "text/plain"),
        ("notes.md", "application/octet-stream"),
        ("notes.markdown", "text/markdown"),
        ("notes.txt", "text/plain"),
        ("notes.txt", "application/octet-stream"),
    ],
)
async def test_allowed_extension_mime_combinations(
    bridge: core.Bridge, fake, file_name: str, mime: str
) -> None:
    add_markdown(fake, MSG, b"readable", file_name=file_name, mime=mime)
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert page["text"] == "readable"
    assert page["file_name"] == file_name
    assert page["mime"] == mime


async def test_traversal_and_control_chars_in_file_names_sanitized(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_markdown(fake, 1, b"secret", file_name="..\\..\\etc\\passwd.md")
    add_markdown(fake, 2, b"note", file_name="../notes/../evil.txt", mime="text/plain")
    add_markdown(fake, 3, b"clean", file_name="a\x00b\x07.md")
    assert (await bridge.read_markdown(FAKE_CHAT_A, 1))["file_name"] == "passwd.md"
    assert (await bridge.read_markdown(FAKE_CHAT_A, 2))["file_name"] == "evil.txt"
    assert (await bridge.read_markdown(FAKE_CHAT_A, 3))["file_name"] == "ab.md"
    assert not settings_box.value.attachment_dir.exists()


async def test_non_allowlisted_chat_never_downloads(
    bridge: core.Bridge, fake
) -> None:
    add_markdown(fake, MSG, b"data")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_B + 99, MSG)
    assert excinfo.value.code == "E_FORBIDDEN"
    assert str(FAKE_CHAT_A) not in excinfo.value.message
    assert str(FAKE_CHAT_B) not in excinfo.value.message
    assert fake.entity_calls == []
    assert fake.get_messages_calls == []
    assert fake.download_calls == []


async def test_missing_message_and_missing_attachment(
    bridge: core.Bridge, fake
) -> None:
    add_markdown(fake, MSG, b"data")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, 424242)
    assert excinfo.value.code == "E_NOT_FOUND"
    assert fake.download_calls == []

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG, index=1)
    assert excinfo.value.code == "E_ATTACHMENT_MISSING"
    assert fake.download_calls == []

    fake.add(FAKE_CHAT_A, FakeMessage(MSG + 1, text="no attachment"))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG + 1)
    assert excinfo.value.code == "E_ATTACHMENT_MISSING"
    assert fake.download_calls == []


async def test_budget_shrink_and_zero_progress(
    bridge: core.Bridge, fake, settings_box
) -> None:
    payload = ("long markdown line\n" * 400).encode()
    add_markdown(fake, MSG, payload)
    settings_box.replace(response_budget_bytes=1500)
    page = await bridge.read_markdown(FAKE_CHAT_A, MSG, content_limit=3500)
    assert len(json.dumps(page, ensure_ascii=False).encode()) <= 1500
    assert page["truncated_reason"] == "byte_budget"
    assert page["complete"] is False
    settings_box.replace(response_budget_bytes=200)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_CONTENT_BUDGET"


async def test_markdown_timeout_is_reported(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(call_timeout_s=0.01)
    add_markdown(fake, MSG, b"slow")
    fake.call_delay = 0.2
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_markdown(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_TIMEOUT"


async def test_string_path_and_store_path_agree_on_sha256_and_pages(
    bridge: core.Bridge, fake
) -> None:
    body = JAPANESE * 20
    payload = body.encode("utf-8")
    add_markdown(fake, MSG, payload, file_name="notes.md", mime="text/markdown")

    string_pages = await drain_markdown(bridge, content_limit=37)
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert saved["sha256"] == hashlib.sha256(payload).hexdigest()

    store_pages: list[dict] = []
    offset = 0
    token = ""
    while True:
        page = await bridge.read_attachment_text(
            attachment_id=saved["attachment_id"],
            content_offset=offset,
            content_limit=37,
            content_token=token,
        )
        store_pages.append(page)
        if page["complete"]:
            break
        offset = page["next_content_offset"]
        token = page["content_token"]

    assert [page["text"] for page in string_pages] == [
        page["text"] for page in store_pages
    ]
    assert "".join(page["text"] for page in string_pages) == body
    assert {page["sha256"] for page in string_pages} == {saved["sha256"]}
    assert {page["sha256"] for page in store_pages} == {saved["sha256"]}
    assert string_pages[0]["total_chars"] == store_pages[0]["total_chars"]
    assert [page["complete"] for page in string_pages] == [
        page["complete"] for page in store_pages
    ]
