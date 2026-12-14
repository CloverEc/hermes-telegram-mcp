"""Thin Telethon boundary.

Everything above this module talks to :class:`TelegramClientProtocol`, so tests
inject a fake and never need network access, credentials or a session file. The
only place that imports ``telethon`` is :class:`TelethonClientFactory`.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Protocol, runtime_checkable

from .config import BridgeSettings


@runtime_checkable
class TelegramClientProtocol(Protocol):
    """Subset of the Telethon client used by this package.

    ``iter_messages`` and ``iter_dialogs`` are regular methods returning async
    iterators, mirroring Telethon's own API.
    """

    async def is_user_authorized(self) -> bool: ...

    async def get_entity(self, peer_id: int) -> Any: ...

    def iter_dialogs(self, limit: int = 100) -> AsyncIterator[Any]: ...

    def iter_messages(
        self,
        entity: Any,
        limit: int | None = None,
        min_id: int = 0,
        max_id: int = 0,
        search: str | None = None,
    ) -> AsyncIterator[Any]: ...

    async def get_messages(self, entity: Any, ids: Any = None) -> Any: ...

    async def send_message(self, entity: Any, message: str, **kwargs: Any) -> Any: ...

    async def download_media(self, message: Any, file: Any = None) -> Any: ...


class TelethonClientFactory:
    """Create one Telethon client at a time.

    A single lock serialises sessions in this process because a Telethon session
    file must not be used by concurrent clients.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def __call__(self, settings: BridgeSettings) -> AsyncIterator[TelegramClientProtocol]:
        from telethon import TelegramClient  # imported lazily; keeps import-time light

        async with self._lock:
            client = TelegramClient(str(settings.session_path), settings.api_id, settings.api_hash)
            async with client:
                yield client


def canonical_peer_id(entity: Any) -> int:
    """Return the dialog-style ID for an entity.

    Telethon canonicalises chat/channel IDs (for example to ``-100…``). Fakes and
    duck-typed entities fall back to their plain ``id`` attribute.
    """
    try:
        from telethon import utils

        return int(utils.get_peer_id(entity))
    except (ImportError, TypeError, ValueError, AttributeError):
        return int(entity.id)


def peer_kind(entity: Any) -> str:
    """Informational peer type; no privilege is ever inferred from a name."""
    if hasattr(entity, "first_name") or hasattr(entity, "last_name") or hasattr(entity, "bot"):
        return "bot" if bool(getattr(entity, "bot", False)) else "user"
    if hasattr(entity, "broadcast"):
        return "channel" if bool(getattr(entity, "broadcast", False)) else "supergroup"
    if hasattr(entity, "title"):
        return "group"
    return "unknown"


def peer_name(entity: Any) -> str:
    first = getattr(entity, "first_name", "") or ""
    last = getattr(entity, "last_name", "") or ""
    joined = " ".join(part for part in (first, last) if part).strip()
    return joined or getattr(entity, "title", "") or "(unnamed)"
