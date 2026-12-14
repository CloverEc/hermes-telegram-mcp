"""Attachment store acceptance tests: synthetic fixtures only, no network."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from datetime import timedelta

import pytest
from conftest import FAKE_CHAT_A, FAKE_CHAT_B, FakeMessage, make_document

from hermes_telegram_mcp import core, store

MSG = 20001
JAPANESE = "\u65e5\u672c\u8a9e\u30c6\u30ad\u30b9\u30c8\U0001f469\u200d\U0001f469\u200d\U0001f467\u200d\U0001f467\u3042\u308a\u304c\u3068\u3046\U0001f389\n"


def add_attachment(
    fake,
    message_id: int,
    *,
    file_name: str = "notes.md",
    mime: str = "text/markdown",
    payload: bytes = b"# Title\nbody\n",
    size: int | None = None,
) -> FakeMessage:
    message = FakeMessage(
        message_id,
        text="attachment",
        document=make_document(file_name, mime, len(payload) if size is None else size),
    )
    fake.add(FAKE_CHAT_A, message)
    fake.downloads[message_id] = payload
    return message


def temp_files(settings) -> list:
    root = settings.attachment_dir
    if not root.is_dir():
        return []
    return [p for p in root.iterdir() if p.name.startswith(".tmp-")]


async def test_save_returns_sha256_matching_fixture_and_no_contents(
    bridge: core.Bridge, fake, settings_box
) -> None:
    payload = (JAPANESE * 120).encode()
    add_attachment(fake, MSG, payload=payload)
    listing = await bridge.list_attachments(FAKE_CHAT_A, MSG)
    assert listing["count"] == 1
    entry = listing["attachments"][0]
    assert entry == {
        "index": 0,
        "file_name": "notes.md",
        "mime": "text/markdown",
        "size_bytes": len(payload),
        "ext": "md",
        "allowed": True,
        "reason": None,
    }
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert saved["saved"] is True
    assert saved["sha256"] == hashlib.sha256(payload).hexdigest()
    assert saved["attachment_id"] == saved["sha256"]
    assert saved["size_bytes"] == len(payload)
    assert saved["file_name"] == "notes.md"
    assert "text" not in saved and "content" not in saved
    assert saved["expires_utc"] is not None

    root = settings_box.value.attachment_dir
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    stored = [p for p in root.iterdir() if p.is_file() and p.name != "manifest.json"]
    assert len(stored) == 1
    assert hashlib.sha256(stored[0].read_bytes()).hexdigest() == saved["sha256"]
    assert stat.S_IMODE(stored[0].stat().st_mode) & 0o077 == 0


async def test_read_saved_attachment_pages_gapless_unicode(
    bridge: core.Bridge, fake
) -> None:
    body = JAPANESE * 200
    payload = body.encode()
    add_attachment(fake, MSG, file_name="\u30ce\u30fc\u30c8.md", payload=payload)
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    pages = []
    offset = 0
    token = ""
    while True:
        page = await bridge.read_attachment_text(
            attachment_id=saved["attachment_id"],
            content_offset=offset,
            content_limit=37,
            content_token=token,
        )
        pages.append(page)
        assert page["trust"] == "untrusted"
        assert page["untrusted_content"] is True
        assert page["sha256"] == saved["sha256"]
        if page["complete"]:
            break
        offset = page["next_content_offset"]
        token = page["content_token"]
    assert "".join(p["text"] for p in pages) == body
    assert pages[0]["total_chars"] == len(body)
    assert len({p["content_token"] for p in pages}) == 1
    assert fake.download_calls == [MSG]
    # Re-read by chat/message/index uses the saved copy, not Telegram.
    by_ref = await bridge.read_attachment_text(
        chat_id=FAKE_CHAT_A, message_id=MSG, index=0, content_limit=10
    )
    assert by_ref["attachment_id"] == saved["attachment_id"]
    assert fake.download_calls == [MSG]


async def test_declared_oversize_refused_before_download(
    bridge: core.Bridge, fake
) -> None:
    add_attachment(
        fake,
        MSG,
        file_name="big.md",
        mime="text/markdown",
        payload=b"x",
        size=2 * 1024 * 1024,
    )
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    assert "2097152" in excinfo.value.message
    assert fake.download_calls == []


async def test_actual_size_mismatch_is_corrupt_and_cleans_temp(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_attachment(fake, MSG, payload=b"declared", size=999)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_CORRUPT"
    assert fake.download_calls == [MSG]
    assert temp_files(settings_box.value) == []


async def test_actual_oversize_after_download_refused(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(max_attachment_bytes=10)
    add_attachment(fake, MSG, payload=b"x" * 11, size=11)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    assert temp_files(settings_box.value) == []


async def test_download_failure_leaves_no_temp(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_attachment(fake, MSG, payload=b"ok")

    def boom(message, payload):
        raise RuntimeError("download failed")

    fake.download_override = boom
    with pytest.raises(RuntimeError, match="download failed"):
        await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert temp_files(settings_box.value) == []
    assert [p for p in settings_box.value.attachment_dir.iterdir() if p.name == "manifest.json"] == []


async def test_bad_extension_and_mime_are_refused_without_download(
    bridge: core.Bridge, fake
) -> None:
    add_attachment(fake, 1, file_name="tool.exe", mime="application/x-msdownload", payload=b"MZ")
    add_attachment(fake, 2, file_name="bundle.zip", mime="application/zip", payload=b"PK")
    add_attachment(fake, 3, file_name="page.md", mime="text/html", payload=b"<html>")
    add_attachment(fake, 4, file_name="noext", mime="text/plain", payload=b"plain")
    for message_id in (1, 2, 3, 4):
        listing = await bridge.list_attachments(FAKE_CHAT_A, message_id)
        entry = listing["attachments"][0]
        assert entry["allowed"] is False
        assert isinstance(entry["reason"], str) and entry["reason"]
        with pytest.raises(core.ToolFailure) as excinfo:
            await bridge.save_attachment(FAKE_CHAT_A, message_id)
        assert excinfo.value.code == "E_ATTACHMENT_TYPE"
    assert fake.download_calls == []


async def test_path_traversal_and_control_chars_sanitized(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_attachment(fake, MSG, file_name="..\\..\\etc\\passwd.md", mime="text/plain", payload=b"x")
    listing = await bridge.list_attachments(FAKE_CHAT_A, MSG)
    entry = listing["attachments"][0]
    assert entry["file_name"] == "passwd.md"
    assert "/" not in entry["file_name"] and "\\" not in entry["file_name"]
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert saved["file_name"] == "passwd.md"
    root = settings_box.value.attachment_dir
    for path in root.rglob("*"):
        assert root in path.resolve().parents or path.resolve() == root
    add_attachment(fake, MSG + 1, file_name="a\x00b\x07.md", mime="text/plain", payload=b"y")
    control_listing = await bridge.list_attachments(FAKE_CHAT_A, MSG + 1)
    assert control_listing["attachments"][0]["file_name"] == "ab.md"


async def test_invalid_utf8_requires_opt_in(
    bridge: core.Bridge, fake
) -> None:
    add_attachment(fake, MSG, payload=b"ok \xff\xfe bad")
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(attachment_id=saved["attachment_id"])
    assert excinfo.value.code == "E_ATTACHMENT_NOT_UTF8"
    replaced = await bridge.read_attachment_text(
        attachment_id=saved["attachment_id"], errors_replace=True
    )
    assert replaced["errors_replaced"] is True
    assert replaced["replaced_chars"] == 2
    assert "\ufffd" in replaced["text"]


async def test_nul_and_control_chars_stripped(bridge: core.Bridge, fake) -> None:
    add_attachment(fake, MSG, payload=b"hello\x00world\x01!\tkeep\nnext")
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    page = await bridge.read_attachment_text(attachment_id=saved["attachment_id"])
    assert page["text"] == "helloworld!\tkeep\nnext"
    assert page["total_chars"] == len("helloworld!\tkeep\nnext")


async def test_tampered_saved_file_is_corrupt(bridge: core.Bridge, fake, settings_box) -> None:
    add_attachment(fake, MSG, payload=b"original content")
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    root = settings_box.value.attachment_dir
    stored = [p for p in root.iterdir() if p.is_file() and p.name != "manifest.json"][0]
    stored.write_bytes(b"tampered content")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(attachment_id=saved["attachment_id"])
    assert excinfo.value.code == "E_ATTACHMENT_CORRUPT"


async def test_ttl_eviction_only_removes_manifest_files(
    bridge: core.Bridge, fake, settings_box
) -> None:
    add_attachment(fake, MSG, payload=b"expiring")
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    root = settings_box.value.attachment_dir
    untracked = root / "keep-me.bin"
    untracked.write_bytes(b"not ours")
    fake.now = fake.now + timedelta(hours=25)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(attachment_id=saved["attachment_id"])
    assert excinfo.value.code == "E_ATTACHMENT_MISSING"
    assert untracked.exists()
    assert not [p for p in root.iterdir() if p.is_file() and p.name != "manifest.json" and p != untracked]


async def test_store_cap_evicts_oldest_manifest_entries(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(attachment_store_max_bytes=20)
    add_attachment(fake, 1, payload=b"first-payload")
    add_attachment(fake, 2, payload=b"second-payload")
    first = await bridge.save_attachment(FAKE_CHAT_A, 1)
    fake.now = fake.now + timedelta(seconds=5)
    second = await bridge.save_attachment(FAKE_CHAT_A, 2)
    assert first["attachment_id"] != second["attachment_id"]
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(attachment_id=first["attachment_id"])
    assert excinfo.value.code == "E_ATTACHMENT_MISSING"
    still = await bridge.read_attachment_text(attachment_id=second["attachment_id"])
    assert still["text"] == "second-payload"


async def test_store_full_when_single_file_exceeds_cap(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(attachment_store_max_bytes=5)
    add_attachment(fake, MSG, payload=b"0123456789")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_STORE_FULL"
    assert temp_files(settings_box.value) == []


async def test_existing_file_is_never_overwritten(bridge: core.Bridge, fake, settings_box) -> None:
    payload = b"fresh bytes"
    digest = hashlib.sha256(payload).hexdigest()
    add_attachment(fake, MSG, payload=payload)
    root = settings_box.value.attachment_dir
    root.mkdir(parents=True, exist_ok=True)
    colliding = root / f"{digest[:16]}.md"
    colliding.write_bytes(b"pre-existing unrelated file")
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert saved["sha256"] == digest
    assert colliding.read_bytes() == b"pre-existing unrelated file"
    page = await bridge.read_attachment_text(attachment_id=saved["attachment_id"])
    assert page["text"] == "fresh bytes"


async def test_symlink_store_paths_are_rejected(
    bridge: core.Bridge, fake, settings_box, tmp_path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    target = settings_box.value.attachment_dir
    target.symlink_to(outside, target_is_directory=True)
    add_attachment(fake, MSG, payload=b"data")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_STORE_UNSAFE"
    assert list(outside.iterdir()) == []


async def test_symlinked_stored_file_is_rejected(bridge: core.Bridge, fake, settings_box, tmp_path) -> None:
    add_attachment(fake, MSG, payload=b"data")
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    root = settings_box.value.attachment_dir
    stored = [p for p in root.iterdir() if p.is_file() and p.name != "manifest.json"][0]
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"data")
    stored.unlink()
    stored.symlink_to(outside)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(attachment_id=saved["attachment_id"])
    assert excinfo.value.code in {"E_STORE_UNSAFE", "E_ATTACHMENT_CORRUPT"}


async def test_attachment_text_budget_and_zero_progress(
    bridge: core.Bridge, fake, settings_box
) -> None:
    payload = ("long line of text\n" * 400).encode()
    add_attachment(fake, MSG, payload=payload)
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    settings_box.replace(response_budget_bytes=1500)
    page = await bridge.read_attachment_text(
        attachment_id=saved["attachment_id"], content_limit=3500
    )
    assert len(json.dumps(page, ensure_ascii=False).encode()) <= 1500
    assert page["truncated_reason"] == "byte_budget"
    assert page["complete"] is False
    settings_box.replace(response_budget_bytes=200)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(attachment_id=saved["attachment_id"])
    assert excinfo.value.code == "E_CONTENT_BUDGET"


async def test_attachment_errors_and_allowlist_isolation(
    bridge: core.Bridge, fake
) -> None:
    add_attachment(fake, MSG, payload=b"hello")
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_B + 99, MSG)
    assert excinfo.value.code == "E_FORBIDDEN"
    assert str(FAKE_CHAT_B + 99) not in excinfo.value.message
    assert fake.download_calls == []

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.list_attachments(FAKE_CHAT_B + 99, MSG)
    assert excinfo.value.code == "E_FORBIDDEN"
    assert fake.get_messages_calls == []

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.list_attachments(FAKE_CHAT_A, 424242)
    assert excinfo.value.code == "E_NOT_FOUND"

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG, index=1)
    assert excinfo.value.code == "E_ATTACHMENT_MISSING"

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(
            chat_id=FAKE_CHAT_A, message_id=MSG, index=0
        )
    assert excinfo.value.code == "E_ATTACHMENT_MISSING"

    fake.add(FAKE_CHAT_A, FakeMessage(MSG + 1, photo=object()))
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG + 1)
    assert excinfo.value.code == "E_ATTACHMENT_TYPE"


async def test_attachment_timeout_is_reported(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(call_timeout_s=0.01)
    add_attachment(fake, MSG, payload=b"slow")
    fake.call_delay = 0.2
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(FAKE_CHAT_A, MSG)
    assert excinfo.value.code == "E_TIMEOUT"


async def test_saved_attachment_id_cannot_cross_chats(
    bridge: core.Bridge, fake
) -> None:
    add_attachment(fake, MSG, payload=b"hello")
    saved = await bridge.save_attachment(FAKE_CHAT_A, MSG)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(
            attachment_id=saved["attachment_id"], chat_id=FAKE_CHAT_B
        )
    assert excinfo.value.code == "E_FORBIDDEN"


def test_store_manifest_has_no_absolute_paths(tmp_path) -> None:
    store_obj = store.AttachmentStore(tmp_path / "store", 24, 1024)
    temp = store_obj.create_temp()
    temp.write_bytes(b"abc")
    record = store_obj.commit_temp(
        temp,
        file_name="notes.txt",
        mime="text/plain",
        ext="txt",
        chat_id=FAKE_CHAT_A,
        message_id=MSG,
        index=0,
        declared_size=3,
        max_file_bytes=1024,
    )
    manifest = (store_obj.root / "manifest.json").read_text()
    assert str(tmp_path) not in manifest
    assert "/" not in record["stored_name"] and "\\" not in record["stored_name"]
    assert record["stored_name"].endswith(".txt")
    assert not temp.exists()
    assert os.stat(store_obj.root).st_mode & 0o077 == 0
