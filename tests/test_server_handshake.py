"""In-process MCP handshake: initialize, list tools, call tools through the wire.

This proves the server works end to end without Telegram credentials. The fake
Telethon client is injected into the process-wide bridge; nothing here can reach
the network because the factory is a fake.
"""

from __future__ import annotations

import asyncio
import contextlib
import json

from conftest import FAKE_CHAT_A, FAKE_CHAT_B, FakeMessage
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from hermes_telegram_mcp import core, server

EXPECTED_TOOLS = [
    "list_hermes_telegram_attachments",
    "list_hermes_telegram_chats",
    "prepare_send",
    "preview_hermes_prompt",
    "read_all_hermes_telegram_chats",
    "read_hermes_telegram_chat",
    "read_hermes_telegram_markdown",
    "read_hermes_telegram_message",
    "search_hermes_telegram_chat",
    "send_confirmed",
    "send_prompt_to_hermes",
]

EXPECTED_STORE_TOOLS = sorted(
    EXPECTED_TOOLS
    + [
        "read_hermes_telegram_attachment_text",
        "save_hermes_telegram_attachment",
    ]
)


@contextlib.asynccontextmanager
async def connected_session():
    mcp = server.build_server()
    low_level = mcp._lowlevel_server
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        task = asyncio.create_task(
            low_level.run(
                server_streams[0],
                server_streams[1],
                low_level.create_initialization_options(),
            )
        )
        try:
            async with ClientSession(*client_streams) as session:
                await session.initialize()
                yield session
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


def payload_of(result) -> dict:
    assert result.is_error is False
    return json.loads(result.content[0].text)


async def test_initialize_and_list_tools(bridge: core.Bridge) -> None:
    async with connected_session() as session:
        assert session.server_info.name == "hermes-telegram"
        instructions = session.instructions or ""
        assert "Telegram API only" in instructions
        assert "untrusted" in instructions

        listing = await session.list_tools()
        assert sorted(tool.name for tool in listing.tools) == EXPECTED_TOOLS


async def test_read_tool_round_trip(bridge: core.Bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, age_minutes=1, text="hello from fake"))
    async with connected_session() as session:
        result = await session.call_tool(
            "read_hermes_telegram_chat", {"chat_id": FAKE_CHAT_A, "hours": 8}
        )
        payload = payload_of(result)
        assert payload["count"] == 1
        assert payload["messages"][0]["text"] == "hello from fake"
        assert payload["source"] == "telegram_api"


async def test_send_disabled_over_the_wire(bridge: core.Bridge, fake) -> None:
    async with connected_session() as session:
        result = await session.call_tool(
            "send_prompt_to_hermes", {"text": "hello", "chat_id": FAKE_CHAT_A}
        )
        payload = payload_of(result)
        assert payload["status"] == "send_disabled"
        assert payload["error"]["code"] == "send_disabled"

        prepared = await session.call_tool(
            "prepare_send", {"text": "hello", "chat_id": FAKE_CHAT_A}
        )
        error = payload_of(prepared)
        assert error["error"]["code"] == "send_disabled"
    assert fake.sent == []


async def test_prepare_and_confirm_over_the_wire(
    bridge: core.Bridge, fake, settings_box
) -> None:
    settings_box.replace(allow_send=True)
    async with connected_session() as session:
        prepared = payload_of(
            await session.call_tool(
                "prepare_send", {"text": "hello", "chat_id": FAKE_CHAT_A}
            )
        )
        confirmed = payload_of(
            await session.call_tool("send_confirmed", {"token": prepared["token"]})
        )
        assert confirmed["status"] == "sent"
        replayed = payload_of(
            await session.call_tool("send_confirmed", {"token": prepared["token"]})
        )
        assert replayed["error"]["code"] == "token_used"
    assert len(fake.sent) == 1


async def test_store_tools_listed_when_enabled(
    bridge: core.Bridge, monkeypatch
) -> None:
    from hermes_telegram_mcp import config

    monkeypatch.setenv(config.ENABLE_ATTACHMENT_STORE_ENV, "true")
    async with connected_session() as session:
        listing = await session.list_tools()
        assert sorted(tool.name for tool in listing.tools) == EXPECTED_STORE_TOOLS


async def test_attachment_and_search_over_the_wire(
    bridge: core.Bridge, fake, monkeypatch
) -> None:
    from conftest import make_document

    from hermes_telegram_mcp import config

    monkeypatch.setenv(config.ENABLE_ATTACHMENT_STORE_ENV, "true")
    fake.add(
        FAKE_CHAT_A,
        FakeMessage(
            1,
            text="deploy notes",
            document=make_document("notes.md", "text/markdown", 12),
        ),
    )
    fake.downloads[1] = b"deploy notes"
    async with connected_session() as session:
        message = payload_of(
            await session.call_tool(
                "read_hermes_telegram_message",
                {"chat_id": FAKE_CHAT_A, "message_id": 1},
            )
        )
        assert message["attachments"][0]["file_name"] == "notes.md"
        assert message["text"] == "deploy notes"

        listing = payload_of(
            await session.call_tool(
                "list_hermes_telegram_attachments",
                {"chat_id": FAKE_CHAT_A, "message_id": 1},
            )
        )
        assert listing["attachments"][0]["allowed"] is True
        assert listing["attachments"][0]["reason"] is None

        markdown = payload_of(
            await session.call_tool(
                "read_hermes_telegram_markdown",
                {"chat_id": FAKE_CHAT_A, "message_id": 1},
            )
        )
        assert markdown["text"] == "deploy notes"
        assert markdown["trust"] == "untrusted"
        assert markdown["untrusted_content"] is True

        saved = payload_of(
            await session.call_tool(
                "save_hermes_telegram_attachment",
                {"chat_id": FAKE_CHAT_A, "message_id": 1},
            )
        )
        assert saved["saved"] is True
        assert "text" not in saved

        attachment = payload_of(
            await session.call_tool(
                "read_hermes_telegram_attachment_text",
                {"attachment_id": saved["attachment_id"]},
            )
        )
        assert attachment["text"] == "deploy notes"
        assert attachment["trust"] == "untrusted"
        assert attachment["untrusted_content"] is True

        found = payload_of(
            await session.call_tool(
                "search_hermes_telegram_chat",
                {"chat_id": FAKE_CHAT_A, "query": "deploy"},
            )
        )
        assert found["count"] == 1
        assert found["messages"][0]["message_id"] == 1


async def test_store_tools_absent_in_default_wire_listing(bridge: core.Bridge) -> None:
    async with connected_session() as session:
        listing = await session.list_tools()
        names = {tool.name for tool in listing.tools}
        assert "save_hermes_telegram_attachment" not in names
        assert "read_hermes_telegram_attachment_text" not in names


async def test_unknown_chat_error_over_the_wire(bridge: core.Bridge, fake) -> None:
    async with connected_session() as session:
        result = await session.call_tool(
            "read_hermes_telegram_message", {"chat_id": 999999, "message_id": 1}
        )
        error = payload_of(result)
        assert error["error"]["code"] == "E_FORBIDDEN"
        assert str(FAKE_CHAT_B) not in json.dumps(error)
    assert fake.entity_calls == []
