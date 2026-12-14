"""The five original MCP tools, registered with unchanged names and parameters.

These tools keep their legacy exception behaviour on invalid input so existing
clients see the same failures as before. The only behavioural change is that
sending is gated by the read-only-by-default policy and reports
``status="send_disabled"`` instead of sending.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import config, core

LEGACY_TOOL_NAMES = (
    "list_hermes_telegram_chats",
    "read_hermes_telegram_chat",
    "read_all_hermes_telegram_chats",
    "preview_hermes_prompt",
    "send_prompt_to_hermes",
)


def _bridge() -> core.Bridge:
    return core.get_bridge()


def _dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)


def register(mcp: MCPServer) -> None:
    """Register the legacy tool surface on ``mcp``."""

    @mcp.tool()
    async def list_hermes_telegram_chats() -> str:
        """List allowed Telegram chat IDs, types, display names and usernames (read-only)."""
        return _dumps(await _bridge().list_chats())

    @mcp.tool()
    async def read_hermes_telegram_chat(
        chat_id: int = 0,
        limit: int = 30,
        hours: int = 8,
        after_message_id: int = 0,
        before_message_id: int = 0,
    ) -> str:
        """Read one allowed Telegram chat, newest 1-200 messages within 1-168 hours.

        For multiple configured chats, chat_id is REQUIRED. after_message_id
        fetches new messages; before_message_id pages older results. No Hermes DB.
        """
        result = await _bridge().recent(
            limit=limit,
            hours=hours,
            after_message_id=after_message_id,
            before_message_id=before_message_id,
            chat_id=chat_id,
        )
        return _dumps(result)

    @mcp.tool()
    async def read_all_hermes_telegram_chats(
        hours: int = 8, limit_per_chat: int = 20
    ) -> str:
        """Read recent messages for every configured Telegram chat via Telegram API."""
        return _dumps(await _bridge().recent_all(hours=hours, limit_per_chat=limit_per_chat))

    @mcp.tool()
    def preview_hermes_prompt(text: str, chat_id: int = 0) -> str:
        """Show the exact outgoing text and destination; never sends a message."""
        settings = _bridge().settings()
        selected = config.select_chat(chat_id, settings.chat_ids)
        return f"Target Telegram chat_id={selected}\n{config.preview_text(text)}"

    @mcp.tool()
    async def send_prompt_to_hermes(
        text: str, chat_id: int, reply_to_message_id: int = 0
    ) -> str:
        """REAL SEND to an allow-listed Telegram chat under the user's account.

        Disabled by default: requires HERMES_TELEGRAM_MCP_ALLOW_SEND=true and a
        chat on HERMES_SEND_CHAT_IDS. Always pass chat_id explicitly, preview and
        obtain user permission first. reply_to_message_id must exist in the same
        chat. Prefer prepare_send + send_confirmed for a two-step confirmation.
        """
        result = await _bridge().send(
            text, reply_to=reply_to_message_id or None, chat_id=chat_id
        )
        return _dumps(result)
