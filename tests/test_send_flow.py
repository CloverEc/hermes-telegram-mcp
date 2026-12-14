from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import FAKE_CHAT_A, FAKE_CHAT_B, FakeMessage

from hermes_telegram_mcp import core


async def test_send_disabled_by_default(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="old"))
    result = await bridge.send("hello", chat_id=FAKE_CHAT_A)
    assert result["status"] == "send_disabled"
    assert result["error"]["code"] == "send_disabled"
    assert fake.sent == []


async def test_send_enabled_only_for_send_allowlist(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)

    allowed = await bridge.send("hello", chat_id=FAKE_CHAT_A)
    assert allowed["status"] == "sent"
    assert fake.sent[-1]["kwargs"]["parse_mode"] is None
    assert fake.sent[-1]["kwargs"]["link_preview"] is False

    blocked = await bridge.send("hello", chat_id=FAKE_CHAT_B)
    assert blocked["status"] == "send_disabled"
    assert len(fake.sent) == 1


async def test_legacy_switch_restores_any_allowlisted_chat(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(legacy_send=True)
    result = await bridge.send("hello", chat_id=FAKE_CHAT_B)
    assert result["status"] == "sent"
    assert fake.sent[0]["chat_id"] == FAKE_CHAT_B


async def test_prepare_send_does_not_send(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(allow_send=True)
    prepared = await bridge.prepare_send("hello", FAKE_CHAT_A)
    assert prepared["status"] == "confirmation_required"
    assert prepared["chat_id"] == FAKE_CHAT_A
    assert prepared["expires_in_seconds"] == core.TOKEN_TTL_SECONDS
    assert prepared["trust"] == "untrusted"
    assert "token" in prepared
    assert fake.sent == []


async def test_prepare_send_disabled(bridge: core.Bridge, fake) -> None:
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.prepare_send("hello", FAKE_CHAT_A)
    assert excinfo.value.code == "send_disabled"


async def test_confirmed_send_happy_path_and_replay(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    prepared = await bridge.prepare_send("hello", FAKE_CHAT_A)
    result = await bridge.send_confirmed(prepared["token"])
    assert result["status"] == "sent"
    assert fake.sent[-1]["text"] == "hello"

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.send_confirmed(prepared["token"])
    assert excinfo.value.code == "token_used"
    assert len(fake.sent) == 1


async def test_confirmed_send_preserves_reply_to(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    fake.add(FAKE_CHAT_A, FakeMessage(55, text="parent"))
    prepared = await bridge.prepare_send("hello", FAKE_CHAT_A, reply_to_message_id=55)
    await bridge.send_confirmed(prepared["token"])
    assert fake.sent[-1]["kwargs"]["reply_to"] == 55


async def test_token_tampering_rejected(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(allow_send=True)
    token = (await bridge.prepare_send("hello", FAKE_CHAT_A))["token"]
    replacement = "A" if token[-1] != "A" else "B"
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.send_confirmed(token[:-1] + replacement)
    assert excinfo.value.code == "invalid_token"
    assert fake.sent == []


async def test_token_expiry(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(allow_send=True)
    token = (await bridge.prepare_send("hello", FAKE_CHAT_A))["token"]
    fake.now = fake.now + timedelta(seconds=core.TOKEN_TTL_SECONDS + 1)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.send_confirmed(token)
    assert excinfo.value.code == "token_expired"
    assert fake.sent == []


async def test_token_bound_to_chat(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(allow_send=True)
    token = (await bridge.prepare_send("hello", FAKE_CHAT_A))["token"]
    settings_box.replace(
        chat_ids=(FAKE_CHAT_B,), send_chat_ids=(FAKE_CHAT_B,), allow_send=True
    )
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.send_confirmed(token)
    assert excinfo.value.code == "E_FORBIDDEN"
    assert fake.sent == []


async def test_confirmed_send_respects_duplicate_suppression(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    fake.add(FAKE_CHAT_A, FakeMessage(10, age_minutes=1, out=True, text="hello"))
    token = (await bridge.prepare_send("hello", FAKE_CHAT_A))["token"]
    result = await bridge.send_confirmed(token)
    assert result["status"] == "duplicate_blocked"
    assert fake.sent == []


async def test_prepare_send_validates_reply_to_and_text(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.prepare_send("hello", FAKE_CHAT_A, reply_to_message_id=-1)
    assert excinfo.value.code == "invalid_reply_to"

    with pytest.raises(ValueError, match="Empty prompt"):
        await bridge.prepare_send("   ", FAKE_CHAT_A)


async def test_send_disabled_reports_after_enable_then_disable(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    token = (await bridge.prepare_send("hello", FAKE_CHAT_A))["token"]
    settings_box.replace(allow_send=False)
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.send_confirmed(token)
    assert excinfo.value.code == "send_disabled"
    assert fake.sent == []
