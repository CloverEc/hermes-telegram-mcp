from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import FAKE_CHAT_A, FAKE_CHAT_B, FakeMessage

from hermes_telegram_mcp import core


async def test_search_passes_query_to_telegram(bridge: core.Bridge, fake) -> None:
    fake.add(
        FAKE_CHAT_A,
        FakeMessage(1, age_minutes=10, text="deploy finished"),
        FakeMessage(2, age_minutes=5, text="unrelated"),
        FakeMessage(3, age_minutes=1, text="deploy rolled back"),
    )
    payload = await bridge.search(FAKE_CHAT_A, "deploy")
    assert [message["message_id"] for message in payload["messages"]] == [3, 1]
    assert payload["query"] == "deploy"
    assert payload["chat_id"] == FAKE_CHAT_A
    assert fake.iter_calls[-1]["search"] == "deploy"
    assert "server-side search" in payload["note"]


async def test_search_is_scoped_to_one_chat(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="deploy a"))
    fake.add(FAKE_CHAT_B, FakeMessage(2, text="deploy b"))
    await bridge.search(FAKE_CHAT_A, "deploy")
    assert {call["chat_id"] for call in fake.iter_calls} == {FAKE_CHAT_A}


async def test_search_limit_is_clamped(bridge: core.Bridge, fake) -> None:
    fake.add(
        FAKE_CHAT_A,
        *[FakeMessage(index, age_minutes=index, text=f"deploy {index}") for index in range(1, 61)],
    )
    low = await bridge.search(FAKE_CHAT_A, "deploy", limit=0)
    assert len(low["messages"]) == 1

    high = await bridge.search(FAKE_CHAT_A, "deploy", limit=999)
    assert len(high["messages"]) == core.MAX_SEARCH_LIMIT
    assert fake.iter_calls[-1]["limit"] == core.MAX_SEARCH_LIMIT

    default = await bridge.search(FAKE_CHAT_A, "deploy")
    assert len(default["messages"]) == 20


async def test_search_hours_window(bridge: core.Bridge, fake) -> None:
    fake.add(
        FAKE_CHAT_A,
        FakeMessage(1, age_minutes=600, text="deploy old"),
        FakeMessage(2, age_minutes=90, text="deploy recent"),
    )
    recent = await bridge.search(FAKE_CHAT_A, "deploy", hours=8)
    assert [message["message_id"] for message in recent["messages"]] == [2]

    everything = await bridge.search(FAKE_CHAT_A, "deploy", hours=0)
    assert [message["message_id"] for message in everything["messages"]] == [2, 1]


async def test_search_query_validation(bridge: core.Bridge) -> None:
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.search(FAKE_CHAT_A, "   ")
    assert excinfo.value.code == "E_INVALID_ARGUMENT"

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.search(FAKE_CHAT_A, "x" * 201)
    assert excinfo.value.code == "E_INVALID_ARGUMENT"

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.search(FAKE_CHAT_A, 123)  # type: ignore[arg-type]
    assert excinfo.value.code == "E_INVALID_ARGUMENT"

    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.search(FAKE_CHAT_A, "deploy", hours=-1)
    assert excinfo.value.code == "E_INVALID_ARGUMENT"


async def test_search_hours_is_capped(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="deploy"))
    payload = await bridge.search(FAKE_CHAT_A, "deploy", hours=100000)
    assert payload["hours"] == core.MAX_SEARCH_HOURS


async def test_search_rejects_unknown_chat(bridge: core.Bridge, fake) -> None:
    with pytest.raises(core.ToolFailure) as excinfo:
        await bridge.search(999999, "deploy")
    assert excinfo.value.code == "E_FORBIDDEN"
    assert fake.iter_calls == []


async def test_search_respects_response_budget(bridge: core.Bridge, fake, settings_box) -> None:
    settings_box.replace(response_budget_bytes=700)
    fake.add(
        FAKE_CHAT_A,
        *[FakeMessage(index, age_minutes=index, text=f"deploy {index} " + "x" * 200) for index in range(1, 21)],
    )
    payload = await bridge.search(FAKE_CHAT_A, "deploy")
    assert payload["truncated_by_budget"] is True
    assert payload["dropped_by_budget"] > 0
    assert payload["count"] == len(payload["messages"]) < 20
    import json

    assert len(json.dumps(payload, ensure_ascii=False).encode()) <= 700


async def test_search_recent_window_uses_clock_offset(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, age_minutes=5, text="deploy"))
    fake.now = fake.now + timedelta(hours=9)
    payload = await bridge.search(FAKE_CHAT_A, "deploy", hours=8)
    assert payload["messages"] == []
