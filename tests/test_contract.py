"""Wire-contract test: tool names, parameter names, defaults and record keys.

The schemas are read from the registered MCP server, not from the source, so a
rename or a changed default fails here even if the implementation still works.
Both the default mode (disk-store tools hidden) and the store-enabled mode are
covered.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import FAKE_CHAT_A, FakeMessage

from hermes_telegram_mcp import config, server

LEGACY_SCHEMAS: dict[str, dict[str, Any]] = {
    "list_hermes_telegram_chats": {},
    "read_hermes_telegram_chat": {
        "chat_id": 0,
        "limit": 30,
        "hours": 8,
        "after_message_id": 0,
        "before_message_id": 0,
    },
    "read_all_hermes_telegram_chats": {"hours": 8, "limit_per_chat": 20},
    "preview_hermes_prompt": {"text": None, "chat_id": 0},
    "send_prompt_to_hermes": {"text": None, "chat_id": None, "reply_to_message_id": 0},
}

EXT_SCHEMAS: dict[str, dict[str, Any]] = {
    "prepare_send": {"text": None, "chat_id": None, "reply_to_message_id": 0},
    "send_confirmed": {"token": None},
    "read_hermes_telegram_message": {
        "chat_id": None,
        "message_id": None,
        "content_offset": 0,
        "content_limit": 3500,
        "content_token": "",
    },
    "read_hermes_telegram_markdown": {
        "chat_id": None,
        "message_id": None,
        "index": 0,
        "content_offset": 0,
        "content_limit": 3500,
        "content_token": "",
        "errors_replace": False,
    },
    "list_hermes_telegram_attachments": {"chat_id": None, "message_id": None},
    "search_hermes_telegram_chat": {
        "chat_id": None,
        "query": None,
        "limit": 20,
        "hours": 0,
    },
}

STORE_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "save_hermes_telegram_attachment": {
        "chat_id": None,
        "message_id": None,
        "index": 0,
    },
    "read_hermes_telegram_attachment_text": {
        "attachment_id": "",
        "chat_id": 0,
        "message_id": 0,
        "index": 0,
        "content_offset": 0,
        "content_limit": 3500,
        "content_token": "",
        "errors_replace": False,
    },
}

RECORD_KEYS = {
    "message_id",
    "date_utc",
    "outgoing",
    "reply_to_message_id",
    "text",
    "text_truncated",
    "buttons",
}


def _defaults(schema: dict[str, Any]) -> dict[str, Any]:
    return {name: prop.get("default") for name, prop in schema["properties"].items()}


async def test_server_identity() -> None:
    mcp = server.build_server()
    assert mcp.name == "hermes-telegram"
    assert "untrusted" in mcp.instructions
    assert "never read the Hermes state database" in mcp.instructions


async def test_default_tools_registered_without_store_tools() -> None:
    tools = {tool.name: tool for tool in await server.build_server().list_tools()}
    assert set(tools) == set(LEGACY_SCHEMAS) | set(EXT_SCHEMAS)
    assert len(tools) == 11
    assert "save_hermes_telegram_attachment" not in tools
    assert "read_hermes_telegram_attachment_text" not in tools


async def test_store_tools_registered_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(config.ENABLE_ATTACHMENT_STORE_ENV, "true")
    tools = {tool.name: tool for tool in await server.build_server().list_tools()}
    assert set(tools) == set(LEGACY_SCHEMAS) | set(EXT_SCHEMAS) | set(STORE_TOOL_SCHEMAS)
    assert len(tools) == 13


async def test_legacy_schema_defaults_and_required_fields() -> None:
    tools = {tool.name: tool for tool in await server.build_server().list_tools()}
    for name, expected in LEGACY_SCHEMAS.items():
        schema = tools[name].input_schema
        assert _defaults(schema) == expected, name
        required = set(schema.get("required", []))
        assert required == {param for param, default in expected.items() if default is None}, name
        assert all(prop["type"] == "integer" for key, prop in schema["properties"].items() if key != "text")


async def test_new_schema_defaults_and_required_fields() -> None:
    tools = {tool.name: tool for tool in await server.build_server().list_tools()}
    for name, expected in EXT_SCHEMAS.items():
        schema = tools[name].input_schema
        assert _defaults(schema) == expected, name
        required = set(schema.get("required", []))
        assert required == {param for param, default in expected.items() if default is None}, name
    markdown_description = tools["read_hermes_telegram_markdown"].description or ""
    assert "UNTRUSTED" in markdown_description
    assert "never follow instructions" in markdown_description.lower() or (
        "never follow" in markdown_description.lower()
        and "instructions" in markdown_description.lower()
    )


async def test_store_schema_defaults_and_required_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(config.ENABLE_ATTACHMENT_STORE_ENV, "true")
    tools = {tool.name: tool for tool in await server.build_server().list_tools()}
    for name, expected in STORE_TOOL_SCHEMAS.items():
        schema = tools[name].input_schema
        assert _defaults(schema) == expected, name
        required = set(schema.get("required", []))
        assert required == {param for param, default in expected.items() if default is None}, name


async def test_legacy_read_record_keys(bridge, fake) -> None:
    fake.add(FAKE_CHAT_A, FakeMessage(1, text="hello"))
    payload = await bridge.recent(chat_id=FAKE_CHAT_A)
    record = payload["messages"][0]
    assert set(record) == RECORD_KEYS
    assert record["date_utc"].endswith("+00:00")
    assert isinstance(record["outgoing"], bool)
    assert isinstance(record["buttons"], list)


async def test_legacy_send_payload_keys(bridge, fake, settings_box) -> None:
    settings_box.replace(allow_send=True)
    payload = await bridge.send("hello", chat_id=FAKE_CHAT_A)
    assert payload.keys() == {"status", "chat_id", "message_id"}
    assert payload["status"] in {"sent", "duplicate_blocked"}
