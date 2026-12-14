from __future__ import annotations

import pytest
from conftest import FAKE_CHAT_A, FAKE_CHAT_B, FakeMessage

from hermes_telegram_mcp import config, core


def test_single_configured_chat_is_default() -> None:
    assert config.select_chat(None, (FAKE_CHAT_A,)) == FAKE_CHAT_A
    assert config.select_chat(0, (FAKE_CHAT_A,)) == FAKE_CHAT_A


def test_multiple_chats_require_explicit_id() -> None:
    with pytest.raises(ValueError, match="Multiple chats configured"):
        config.select_chat(None, (FAKE_CHAT_A, FAKE_CHAT_B))
    with pytest.raises(ValueError, match="Multiple chats configured"):
        config.select_chat(0, (FAKE_CHAT_A, FAKE_CHAT_B))


def test_unknown_chat_rejected_without_leaking_allowlist() -> None:
    with pytest.raises(ValueError) as excinfo:
        config.select_chat(999999, (FAKE_CHAT_A, FAKE_CHAT_B))
    message = str(excinfo.value)
    assert "allowlist" in message
    assert str(FAKE_CHAT_A) not in message
    assert str(FAKE_CHAT_B) not in message


async def test_non_allowlisted_chat_never_reaches_the_client(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_message(999999, 1)
    assert excinfo.value.code == "E_FORBIDDEN"
    assert fake.entity_calls == []
    assert fake.iter_calls == []
    assert fake.sent == []

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.list_attachments(999999, 1)
    assert excinfo.value.code == "E_FORBIDDEN"
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.save_attachment(999999, 1)
    assert excinfo.value.code == "E_FORBIDDEN"
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.read_attachment_text(chat_id=999999, message_id=1)
    assert excinfo.value.code == "E_FORBIDDEN"
    with pytest.raises(core.ToolFailure):
        await bridge.search(999999, "hello")
    with pytest.raises(core.ToolFailure):
        await bridge.prepare_send("hi", 999999)
    assert fake.entity_calls == []


async def test_read_requires_chat_id_when_multiple_configured(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(chat_ids=(FAKE_CHAT_A,))
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="a"))
    payload = await bridge.recent(chat_id=0)
    assert payload["chat_id"] == FAKE_CHAT_A

    settings_box.replace(chat_ids=(FAKE_CHAT_A, FAKE_CHAT_B))
    fake.add(FAKE_CHAT_B, FakeMessage(2, text="b"))
    with pytest.raises(ValueError, match="Multiple chats"):
        await bridge.recent(chat_id=0)


async def test_read_all_targets_every_allowlisted_chat_only(
    bridge: core.Bridge, fake
) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="a"))
    fake.add(FAKE_CHAT_B, FakeMessage(2, text="b"))
    fake.add(999999, FakeMessage(3, text="not allowlisted"))
    payload = await bridge.recent_all()
    assert [chat["chat_id"] for chat in payload["chats"]] == [FAKE_CHAT_A, FAKE_CHAT_B]
    assert all(call["chat_id"] != 999999 for call in fake.iter_calls)


async def test_list_tool_only_shows_allowlisted_chats(bridge: core.Bridge, fake) -> None:
    payload = await bridge.list_chats()
    assert {chat["chat_id"] for chat in payload["chats"]} == {FAKE_CHAT_A, FAKE_CHAT_B}
    assert payload["configured_count"] == 2


def test_env_allowlist_is_read_from_environment(tmp_path, monkeypatch) -> None:
    config_file = tmp_path / "config.env"
    config_file.write_text(
        "TG_API_ID=123456\nTG_API_HASH=h\nHERMES_CHAT_IDS=1000000001\n", encoding="utf-8"
    )
    config_file.chmod(0o600)
    parsed = config.parse_chat_ids(
        config.settings(config_path=config_file, environ={"HERMES_CHAT_IDS": str(FAKE_CHAT_B)})
    )
    assert parsed == (FAKE_CHAT_B,)


async def _expect_chat_required(awaitable, code_message: str) -> None:
    with pytest.raises(core.ToolFailure) as excinfo:
        await awaitable
    assert excinfo.value.code == "E_CHAT_REQUIRED"
    assert excinfo.value.message == code_message
    assert str(FAKE_CHAT_A) not in excinfo.value.message
    assert str(FAKE_CHAT_B) not in excinfo.value.message


async def test_zero_chat_id_with_multiple_chats_is_chat_required_in_new_tools(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(chat_ids=(FAKE_CHAT_A, FAKE_CHAT_B))
    message = config.CHAT_REQUIRED_MESSAGE
    assert message == (
        "chat_id is required when multiple chats are configured; "
        "call list_hermes_telegram_chats"
    )
    await _expect_chat_required(bridge.read_message(0, 1), message)
    await _expect_chat_required(bridge.read_markdown(0, 1), message)
    await _expect_chat_required(bridge.list_attachments(0, 1), message)
    await _expect_chat_required(bridge.save_attachment(0, 1), message)
    await _expect_chat_required(bridge.search(0, "hello"), message)
    await _expect_chat_required(bridge.prepare_send("hi", 0), message)
    await _expect_chat_required(
        bridge.read_attachment_text(chat_id=0, message_id=1), message
    )
    assert fake.entity_calls == []
    assert fake.get_messages_calls == []
    assert fake.download_calls == []
    assert fake.sent == []


async def test_legacy_tools_keep_value_error_for_zero_chat_id(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(chat_ids=(FAKE_CHAT_A, FAKE_CHAT_B))
    with pytest.raises(ValueError, match="Multiple chats configured") as excinfo:
        await bridge.recent(chat_id=0)
    assert str(FAKE_CHAT_A) not in str(excinfo.value)
    assert str(FAKE_CHAT_B) not in str(excinfo.value)
    with pytest.raises(ValueError, match="Multiple chats configured"):
        await bridge.send("hello", chat_id=0)
    assert fake.entity_calls == []
    assert fake.sent == []


async def test_single_chat_still_defaults_for_new_and_legacy_tools(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(chat_ids=(FAKE_CHAT_A,))
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="only chat"))
    legacy = await bridge.recent(chat_id=0)
    assert legacy["chat_id"] == FAKE_CHAT_A
    modern = await bridge.read_message(0, 1)
    assert modern["chat_id"] == FAKE_CHAT_A
    assert modern["text"] == "only chat"
