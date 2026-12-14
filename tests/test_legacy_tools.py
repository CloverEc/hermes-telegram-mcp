from __future__ import annotations

from types import SimpleNamespace

import pytest
from conftest import FAKE_CHAT_A, FAKE_CHAT_B, FakeButton, FakeMessage

from hermes_telegram_mcp import core

RECORD_KEYS = {
    "message_id",
    "date_utc",
    "outgoing",
    "reply_to_message_id",
    "text",
    "text_truncated",
    "buttons",
}


async def test_list_chats_reports_names(bridge: core.Bridge, fake) -> None:
    payload = await bridge.list_chats()
    assert payload["status"] == "ok"
    assert [chat["chat_id"] for chat in payload["chats"]] == [FAKE_CHAT_A, FAKE_CHAT_B]
    assert payload["chats"][0]["kind"] == "bot"
    assert payload["chats"][0]["name"] == f"Hermes-{FAKE_CHAT_A}"
    assert payload["unresolved"] == []


async def test_list_chats_partial_when_one_target_unresolved(bridge: core.Bridge, fake) -> None:
    fake.unknown_ids.add(FAKE_CHAT_B)
    payload = await bridge.list_chats()
    assert payload["status"] == "partial"
    assert payload["count"] == 1
    assert payload["unresolved"][0]["chat_id"] == FAKE_CHAT_B


async def test_list_chats_requires_authorization(bridge: core.Bridge, fake) -> None:
    fake.authorized = False
    with pytest.raises(RuntimeError, match="not authorized"):
        await bridge.list_chats()


async def test_read_chat_defaults_and_record_shape(bridge: core.Bridge, fake) -> None:
    body = "x" * 2500
    fake.add(
        FAKE_CHAT_A,
        FakeMessage(1, age_minutes=60, text="hello"),
        FakeMessage(2, age_minutes=30, text=body, out=True, reply_to_msg_id=1),
        FakeMessage(
            3,
            age_minutes=5,
            text="buttons",
            buttons=[[FakeButton("Yes")]],
        ),
    )
    payload = await bridge.recent(chat_id=FAKE_CHAT_A)

    assert payload["count"] == 3
    assert [message["message_id"] for message in payload["messages"]] == [1, 2, 3]
    assert payload["oldest_message_id"] == 1 and payload["newest_message_id"] == 3
    assert set(payload["messages"][0]) == RECORD_KEYS
    assert payload["messages"][1]["text"] == "x" * 2000
    assert payload["messages"][1]["text_truncated"] is True
    assert payload["messages"][1]["outgoing"] is True
    assert payload["messages"][1]["reply_to_message_id"] == 1
    assert payload["messages"][2]["buttons"] == [["Yes"]]
    assert payload["truncated"] is False


async def test_read_all_uses_smaller_default_chars(bridge: core.Bridge, fake) -> None:
    body = "y" * 2500
    fake.add(FAKE_CHAT_A, FakeMessage(1, text=body))
    fake.add(FAKE_CHAT_B, FakeMessage(2, text=body))
    payload = await bridge.recent_all()
    for chat in payload["chats"]:
        assert len(chat["messages"][0]["text"]) == 1500
        assert chat["messages"][0]["text_truncated"] is True


async def test_read_window_hours_and_limit(bridge: core.Bridge, fake) -> None:
    fake.add(
        FAKE_CHAT_A,
        FakeMessage(1, age_minutes=600, text="old"),
        FakeMessage(2, age_minutes=60, text="one"),
        FakeMessage(3, age_minutes=10, text="two"),
    )
    payload = await bridge.recent(chat_id=FAKE_CHAT_A, hours=8, limit=1)
    assert [message["message_id"] for message in payload["messages"]] == [3]
    assert payload["truncated"] is True


async def test_read_incremental_and_before_paging(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, *[FakeMessage(i, age_minutes=i) for i in range(1, 7)])
    after = await bridge.recent(chat_id=FAKE_CHAT_A, after_message_id=4)
    assert [message["message_id"] for message in after["messages"]] == [5, 6]

    before = await bridge.recent(chat_id=FAKE_CHAT_A, before_message_id=4)
    assert [message["message_id"] for message in before["messages"]] == [1, 2, 3]


async def test_read_rejects_inverted_id_window(bridge: core.Bridge) -> None:
    with pytest.raises(ValueError, match="after_message_id"):
        await bridge.recent(chat_id=FAKE_CHAT_A, after_message_id=5, before_message_id=5)


async def test_read_clamps_limit_and_hours(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="a"))
    payload = await bridge.recent(chat_id=FAKE_CHAT_A, limit=9999, hours=9999)
    assert payload["window_hours"] == 168


async def test_send_duplicate_within_window_blocked(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(allow_send=True)
    fake.add(FAKE_CHAT_A, FakeMessage(10, age_minutes=2, out=True, text="ping"))
    result = await bridge.send("ping", chat_id=FAKE_CHAT_A)
    assert result == {"status": "duplicate_blocked", "chat_id": FAKE_CHAT_A, "message_id": 10}
    assert fake.sent == []


async def test_send_duplicate_outside_window_allowed(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    fake.add(FAKE_CHAT_A, FakeMessage(10, age_minutes=11, out=True, text="ping"))
    result = await bridge.send("ping", chat_id=FAKE_CHAT_A)
    assert result["status"] == "sent"


async def test_send_reply_must_exist_in_same_chat(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(allow_send=True)
    fake.add(FAKE_CHAT_B, FakeMessage(77, text="elsewhere"))
    with pytest.raises(ValueError, match="reply_to_message_id does not exist"):
        await bridge.send("hi", reply_to=77, chat_id=FAKE_CHAT_A)


async def test_peer_id_mismatch_is_rejected(bridge: core.Bridge, fake) -> None:
    fake.entities[FAKE_CHAT_A] = SimpleNamespace(id=FAKE_CHAT_B, bot=True, first_name="Impostor")
    with pytest.raises(RuntimeError, match="mismatch"):
        await bridge.recent(chat_id=FAKE_CHAT_A)


async def test_unknown_peer_resolved_via_dialogs(bridge: core.Bridge, fake) -> None:
    fake.unknown_ids.add(FAKE_CHAT_A)
    fake.dialog_entities[FAKE_CHAT_A] = fake.entity(FAKE_CHAT_A)
    payload = await bridge.list_chats()
    assert payload["status"] == "ok"


async def test_unknown_peer_absent_from_dialogs_fails(bridge: core.Bridge, fake) -> None:
    fake.unknown_ids.add(FAKE_CHAT_A)
    payload = await bridge.list_chats()
    assert payload["unresolved"][0]["chat_id"] == FAKE_CHAT_A
    assert "not found in this Telethon session" in payload["unresolved"][0]["error"]


async def test_preview_format() -> None:
    from hermes_telegram_mcp import config

    text = config.preview_text("hello")
    assert text.startswith("DRY RUN — not sent (5 UTF-16 units)\n\nhello")
    with pytest.raises(ValueError, match="Empty prompt"):
        config.preview_text("   ")
    with pytest.raises(ValueError, match="Message too long"):
        config.preview_text("😀" * 1800)


async def test_reading_never_sends(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="read only"))
    await bridge.recent(chat_id=FAKE_CHAT_A)
    await bridge.recent_all()
    assert fake.sent == []
