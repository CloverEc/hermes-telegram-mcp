"""Single-message paging: code points, content tokens, budgets, attachments.

Everything runs against the fake Telethon client; no test reaches the network.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import FAKE_CHAT_A, FAKE_CHAT_B, FakeMessage, make_document

from hermes_telegram_mcp import core, ext_tools, server

MESSAGE_ID = 13860
LONG_BODY = "".join(f"line {index:04d} 😀\n" for index in range(300))
UNICODE_BODY = "日本語テキスト👩‍👩‍👧‍👧ありがとう🎉" * 40


def attach(
    fake,
    message_id: int,
    *,
    file_name: str,
    mime: str,
    payload: bytes,
    size: int | None = None,
) -> FakeMessage:
    message = FakeMessage(
        message_id,
        text="see attachment",
        document=make_document(file_name, mime, len(payload) if size is None else size),
    )
    fake.downloads[message_id] = payload
    return message


async def drain(bridge: core.Bridge, chat_id: int, message_id: int, limit: int = 3500):
    """Read every page, echoing the content token, and return the pages."""
    pages = []
    offset = 0
    token = ""
    while True:
        payload = await bridge.read_message(
            chat_id,
            message_id,
            content_offset=offset,
            content_limit=limit,
            content_token=token,
        )
        pages.append(payload)
        if payload["complete"]:
            return pages
        assert payload["next_content_offset"] > offset
        offset = payload["next_content_offset"]
        token = payload["content_token"]


async def test_legacy_read_still_truncates_at_2000(bridge: core.Bridge, fake) -> None:
    body = "A" * 2600
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text=body))
    payload = await bridge.recent(chat_id=FAKE_CHAT_A)
    record = payload["messages"][0]
    assert record["message_id"] == MESSAGE_ID
    assert len(record["text"]) == 2000
    assert record["text_truncated"] is True


async def test_full_message_reassembles_byte_identical(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text=LONG_BODY))
    pages = await drain(bridge, FAKE_CHAT_A, MESSAGE_ID)
    assert "".join(page["text"] for page in pages) == LONG_BODY
    assert pages[0]["total_chars"] == len(LONG_BODY)
    assert pages[0]["trust"] == "untrusted"
    assert pages[-1]["next_content_offset"] is None
    assert pages[-1]["complete"] is True
    assert all(len(page["content_token"]) == 16 for page in pages)
    assert len({page["content_token"] for page in pages}) == 1
    assert pages[-1]["truncated_reason"] is None


async def test_9500_char_body_in_4000_char_pages(bridge: core.Bridge, fake) -> None:
    body = "".join("0123456789" for _ in range(950))
    assert len(body) == 9500
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text=body))
    pages = await drain(bridge, FAKE_CHAT_A, MESSAGE_ID, limit=4000)
    assert [len(page["text"]) for page in pages] == [4000, 4000, 1500]
    assert [page["content_offset"] for page in pages] == [0, 4000, 8000]
    assert "".join(page["text"] for page in pages) == body


async def test_unicode_offsets_are_code_points(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text=UNICODE_BODY))
    pages = await drain(bridge, FAKE_CHAT_A, MESSAGE_ID, limit=7)
    assert pages[0]["total_chars"] == len(UNICODE_BODY)
    rebuilt = ""
    offset = 0
    for page in pages:
        assert page["content_offset"] == offset
        assert page["text"] == UNICODE_BODY[offset : offset + len(page["text"])]
        assert page["returned_chars"] == len(page["text"])
        # Code points, not UTF-16 units: one ZWJ family emoji is one code point.
        assert "\ud800" not in page["text"] and "\udfff" not in page["text"]
        offset += len(page["text"])
        rebuilt += page["text"]
    assert rebuilt == UNICODE_BODY
    assert offset == len(UNICODE_BODY)


async def test_content_limit_is_capped(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="B" * 9000))
    payload = await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID, content_limit=999999)
    assert len(payload["text"]) == core.MAX_CONTENT_LIMIT


async def test_offset_past_end_is_rejected(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="short"))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID, content_offset=999)
    assert excinfo.value.code == "E_OFFSET_RANGE"


async def test_offset_at_end_is_empty_and_complete(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="short"))
    payload = await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID, content_offset=5)
    assert payload["text"] == ""
    assert payload["returned_chars"] == 0
    assert payload["complete"] is True
    assert payload["next_content_offset"] is None


async def test_mid_pagination_edit_yields_stale(bridge: core.Bridge, fake) -> None:
    message = FakeMessage(MESSAGE_ID, text="C" * 400)
    fake.add(FAKE_CHAT_A, message)
    first = await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID, content_limit=100)
    assert first["complete"] is False
    message.raw_text = "D" * 400
    message.edit_date = message.date
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(
            FAKE_CHAT_A,
            MESSAGE_ID,
            content_offset=first["next_content_offset"],
            content_limit=100,
            content_token=first["content_token"],
        )
    assert excinfo.value.code == "E_CONTENT_STALE"


async def test_other_chat_is_forbidden_without_network(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="hello"))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(FAKE_CHAT_A + 5, MESSAGE_ID)
    assert excinfo.value.code == "E_FORBIDDEN"
    assert str(FAKE_CHAT_A) not in excinfo.value.message
    assert fake.get_messages_calls == []
    assert fake.entity_calls == []


async def test_message_in_other_chat_is_not_found(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="hello"))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(FAKE_CHAT_B, MESSAGE_ID)
    assert excinfo.value.code == "E_NOT_FOUND"


async def test_deleted_message_is_not_found(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="gone"))
    fake.deleted_ids.add(MESSAGE_ID)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID)
    assert excinfo.value.code == "E_NOT_FOUND"


async def test_one_get_messages_per_page_no_history_scan(
    bridge: core.Bridge, fake
) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text=LONG_BODY))
    pages = await drain(bridge, FAKE_CHAT_A, MESSAGE_ID)
    assert len(pages) == 2
    assert len(fake.get_messages_calls) == len(pages)
    assert [call["ids"] for call in fake.get_messages_calls] == [MESSAGE_ID] * len(pages)
    assert fake.iter_calls == []


async def test_budget_shrinks_page_and_keeps_reassembly(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(response_budget_bytes=1500)
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text=LONG_BODY))
    pages = await drain(bridge, FAKE_CHAT_A, MESSAGE_ID)
    for page in pages:
        assert len(json.dumps(page, ensure_ascii=False).encode("utf-8")) <= 1500
    assert pages[0]["returned_chars"] < 3500
    assert pages[0]["truncated_reason"] == "byte_budget"
    assert "".join(page["text"] for page in pages) == LONG_BODY


async def test_zero_progress_budget_is_an_error(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(response_budget_bytes=200)
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="abc"))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID)
    assert excinfo.value.code == "E_CONTENT_BUDGET"


async def test_timeout_is_reported(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(call_timeout_s=0.01)
    fake.call_delay = 0.2
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="slow"))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID)
    assert excinfo.value.code == "E_TIMEOUT"


async def test_attachment_metadata_flags(bridge: core.Bridge, fake) -> None:
    fake.add(
        FAKE_CHAT_A,
        attach(fake, 1, file_name="notes.md", mime="text/markdown", payload=b"# hi"),
        attach(fake, 2, file_name="tool.exe", mime="application/x-msdownload", payload=b"MZ"),
        attach(fake, 3, file_name="..\\..\\etc\\passwd.md", mime="text/plain", payload=b"x"),
        FakeMessage(4, photo=object()),
        FakeMessage(5, text="no media"),
    )
    flags = {}
    for message_id in range(1, 6):
        payload = await bridge.read_message(FAKE_CHAT_A, message_id)
        flags[message_id] = payload["attachments"]
    assert flags[1][0]["allowed"] is True and flags[1][0]["ext"] == "md"
    assert flags[2][0]["allowed"] is False
    assert flags[3][0]["file_name"] == "passwd.md"
    assert flags[4][0]["allowed"] is False
    assert flags[5] == []


async def drain_attachment(
    bridge: core.Bridge, **kwargs: Any
) -> list[dict[str, Any]]:
    pages: list[dict] = []
    offset = 0
    token = ""
    while True:
        payload = await bridge.read_attachment_text(
            content_offset=offset, content_limit=1000, content_token=token, **kwargs
        )
        pages.append(payload)
        if payload["complete"]:
            return pages
        assert payload["next_content_offset"] > offset
        offset = payload["next_content_offset"]
        token = payload["content_token"]


async def test_list_save_and_read_attachment_text(bridge: core.Bridge, fake) -> None:
    import hashlib

    body = ("data \U0001f600\n" * 800).encode()
    fake.add(
        FAKE_CHAT_A,
        attach(fake, 1, file_name="notes.md", mime="text/markdown", payload=body),
    )
    listing = await bridge.list_attachments(FAKE_CHAT_A, 1)
    assert listing["attachments"][0]["allowed"] is True
    assert listing["attachments"][0]["file_name"] == "notes.md"
    assert listing["attachments"][0]["reason"] is None
    assert fake.download_calls == []

    saved = await bridge.save_attachment(FAKE_CHAT_A, 1, index=0)
    assert saved["saved"] is True
    assert saved["sha256"] == hashlib.sha256(body).hexdigest()
    assert saved["size_bytes"] == len(body)
    assert "text" not in saved
    assert fake.download_calls == [1]

    pages = await drain_attachment(bridge, attachment_id=saved["attachment_id"])
    assert "".join(page["text"] for page in pages) == body.decode()
    assert all(page["trust"] == "untrusted" for page in pages)
    assert all(page["untrusted_content"] is True for page in pages)
    assert all(page["file_name"] == "notes.md" for page in pages)
    assert len({page["content_token"] for page in pages}) == 1

    by_ref = await bridge.read_attachment_text(
        chat_id=FAKE_CHAT_A, message_id=1, index=0, content_limit=50
    )
    assert by_ref["attachment_id"] == saved["attachment_id"]

    # Reading a saved original must not download from Telegram again.
    assert fake.download_calls == [1]


async def test_attachment_token_must_match(bridge: core.Bridge, fake) -> None:
    fake.add(
        FAKE_CHAT_A,
        attach(
            fake,
            1,
            file_name="notes.md",
            mime="text/markdown",
            payload=("row\n" * 2000).encode(),
        ),
    )
    saved = await bridge.save_attachment(FAKE_CHAT_A, 1)
    first = await bridge.read_attachment_text(
        attachment_id=saved["attachment_id"], content_limit=1000
    )
    assert first["complete"] is False
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(
            attachment_id=saved["attachment_id"],
            content_offset=first["next_content_offset"],
            content_limit=1000,
            content_token="deadbeef",
        )
    assert excinfo.value.code == "E_CONTENT_STALE"


async def test_redaction_runs_before_slicing_and_hashing(
    bridge: core.Bridge, fake
) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(MESSAGE_ID, text="before SECRET after"))
    core.set_redactor(lambda text: text.replace("SECRET", "******"))
    try:
        payload = await bridge.read_message(FAKE_CHAT_A, MESSAGE_ID, content_limit=9)
        assert payload["text"] == "before **"
        assert payload["total_chars"] == len("before ****** after")
        expected = core.content_token(FAKE_CHAT_A, MESSAGE_ID, None, "before ****** after")
        assert payload["content_token"] == expected
    finally:
        core.set_redactor(None)


async def test_error_payload_shape_is_stable() -> None:
    payload = json.loads(ext_tools._failure(core.ToolFailure("E_FORBIDDEN", "nope")))
    assert payload == {"error": {"code": "E_FORBIDDEN", "message": "nope"}}


def test_filename_sanitization() -> None:
    assert core.sanitize_filename("..\\..\\etc\\passwd.md") == "passwd.md"
    assert core.sanitize_filename("/tmp/notes.txt") == "notes.txt"
    assert core.sanitize_filename("a\x00b.txt") == "ab.txt"
    assert core.sanitize_filename("hidden\x7f.txt") == "hidden.txt"
    long_name = "x" * 300 + ".md"
    assert core.sanitize_filename(long_name) == long_name[: core.ATTACHMENT_NAME_LIMIT]
    assert core.sanitize_filename("..") == "attachment"
    assert core.sanitize_filename(None) == "attachment"


def test_extension_and_mime_policy() -> None:
    assert core.is_allowed_attachment("notes.md", "text/markdown")
    assert core.is_allowed_attachment("data.json", "application/json")
    assert core.is_allowed_attachment("blob.csv", "application/octet-stream")
    assert core.is_allowed_attachment("no-mime.txt", "")
    assert not core.is_allowed_attachment("notes.md", "image/png")
    assert not core.is_allowed_attachment("notes.md", "text/html")
    assert not core.is_allowed_attachment("script.sh", "text/x-shellscript")
    assert not core.is_allowed_attachment("README", "text/plain")


async def test_ext_tools_are_registered() -> None:
    names = [tool.name for tool in await server.build_server().list_tools()]
    for name in ext_tools.EXT_TOOL_NAMES:
        assert name in names
    assert "read_hermes_telegram_attachment" not in names
