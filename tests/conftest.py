"""Offline test harness: fake Telethon client, fake messages, fixed clock.

No test touches Telegram, and the legacy observer paths are redirected into a
temporary directory so a developer's real config/session is never read.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hermes_telegram_mcp import config, core

FAKE_CHAT_A = 1000000001
FAKE_CHAT_B = 1000000002
FAKE_NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def isolated_legacy_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never let tests discover a real legacy config or session file."""
    monkeypatch.setattr(config, "legacy_config_path", lambda: tmp_path / "legacy" / "bridge.env")
    monkeypatch.setattr(
        config, "legacy_session_path", lambda: tmp_path / "legacy" / "telegram.session"
    )
    # Also keep server tool registration isolated from any developer config.
    monkeypatch.setenv(config.CONFIG_ENV, str(tmp_path / "no-such-config.env"))
    monkeypatch.delenv(config.ENABLE_ATTACHMENT_STORE_ENV, raising=False)


class FakeButton:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeMessage:
    def __init__(
        self,
        message_id: int,
        *,
        age_minutes: float = 5,
        out: bool = False,
        text: str = "",
        buttons: list[list[FakeButton]] | None = None,
        reply_to_msg_id: int | None = None,
        document: Any = None,
        photo: Any = None,
        date: datetime | None = None,
        edit_date: datetime | None = None,
    ) -> None:
        self.id = message_id
        self.date = date or (FAKE_NOW - timedelta(minutes=age_minutes))
        self.edit_date = edit_date
        self.out = out
        self.raw_text = text
        self.buttons = buttons
        self.reply_to_msg_id = reply_to_msg_id
        self.document = document
        self.photo = photo


def make_document(file_name: str, mime: str, size: int) -> Any:
    return SimpleNamespace(
        mime_type=mime, size=size, attributes=[SimpleNamespace(file_name=file_name)]
    )


class FakeTelegram:
    """Mutable state shared by all fake clients in one test."""

    def __init__(self) -> None:
        self.now = FAKE_NOW
        self.authorized = True
        self.messages_by_chat: dict[int, list[FakeMessage]] = {}
        self.entities: dict[int, Any] = {}
        self.unknown_ids: set[int] = set()
        self.dialog_entities: dict[int, Any] = {}
        self.downloads: dict[int, bytes] = {}
        self.download_override: Any = None
        self.sent: list[dict[str, Any]] = []
        self.iter_calls: list[dict[str, Any]] = []
        self.get_messages_calls: list[dict[str, Any]] = []
        self.deleted_ids: set[int] = set()
        self.call_delay = 0.0
        self.entity_calls: list[int] = []
        self.download_calls: list[int] = []
        self.download_chunk_size: int | None = None
        self.next_message_id = 9000

    def entity(self, peer_id: int) -> Any:
        if peer_id in self.entities:
            return self.entities[peer_id]
        return SimpleNamespace(
            id=peer_id,
            bot=True,
            first_name=f"Hermes-{peer_id}",
            username=f"hermes_{peer_id}",
        )

    def add(self, chat_id: int, *messages: FakeMessage) -> None:
        self.messages_by_chat.setdefault(chat_id, []).extend(messages)


class FakeClient:
    def __init__(self, fake: FakeTelegram) -> None:
        self.fake = fake

    async def is_user_authorized(self) -> bool:
        return self.fake.authorized

    async def get_entity(self, peer_id: int) -> Any:
        self.fake.entity_calls.append(peer_id)
        if peer_id in self.fake.unknown_ids:
            raise ValueError("Could not find input entity")
        return self.fake.entity(peer_id)

    def iter_dialogs(self, limit: int = 100) -> AsyncIterator[Any]:
        async def generate() -> AsyncIterator[Any]:
            for peer_id, entity in list(self.fake.dialog_entities.items())[:limit]:
                yield SimpleNamespace(id=peer_id, entity=entity, name=f"Dialog-{peer_id}")

        return generate()

    def iter_messages(
        self,
        entity: Any,
        limit: int | None = None,
        min_id: int = 0,
        max_id: int = 0,
        search: str | None = None,
    ) -> AsyncIterator[FakeMessage]:
        self.fake.iter_calls.append(
            {
                "chat_id": entity.id,
                "limit": limit,
                "min_id": min_id,
                "max_id": max_id,
                "search": search,
            }
        )

        async def generate() -> AsyncIterator[FakeMessage]:
            items = [
                message
                for message in self.fake.messages_by_chat.get(entity.id, [])
                if message.id > min_id and (max_id == 0 or message.id < max_id)
            ]
            if search is not None:
                needle = search.casefold()
                items = [
                    message for message in items if needle in (message.raw_text or "").casefold()
                ]
            items.sort(key=lambda message: message.id, reverse=True)
            for index, message in enumerate(items):
                if limit is not None and index >= limit:
                    break
                yield message

        return generate()

    async def get_messages(self, entity: Any, ids: Any = None) -> Any:
        self.fake.get_messages_calls.append({"chat_id": entity.id, "ids": ids})
        if self.fake.call_delay:
            await asyncio.sleep(self.fake.call_delay)
        messages = {
            message.id: message
            for message in self.fake.messages_by_chat.get(entity.id, [])
            if message.id not in self.fake.deleted_ids
        }
        if isinstance(ids, int):
            return messages.get(ids)
        if ids is None:
            return list(messages.values())
        return [messages.get(item) for item in ids]

    async def send_message(self, entity: Any, message: str, **kwargs: Any) -> Any:
        self.fake.next_message_id += 1
        self.fake.sent.append(
            {"chat_id": entity.id, "text": message, "kwargs": kwargs, "id": self.fake.next_message_id}
        )
        return SimpleNamespace(id=self.fake.next_message_id)

    async def download_media(self, message: Any, file: Any = None) -> Any:
        self.fake.download_calls.append(message.id)
        payload = self.fake.downloads.get(message.id, b"")
        override = self.fake.download_override
        if override is not None:
            payload = override(message, payload) if callable(override) else override
        if file is None:
            return payload
        if isinstance(file, (str, bytes)) or hasattr(file, "__fspath__"):
            with open(file, "wb") as handle:
                handle.write(payload)
            return file
        chunk_size = self.fake.download_chunk_size
        if chunk_size:
            for start in range(0, len(payload), chunk_size):
                file.write(payload[start : start + chunk_size])
        else:
            file.write(payload)
        return file


class FakeFactory:
    def __init__(self, fake: FakeTelegram) -> None:
        self.fake = fake

    @asynccontextmanager
    async def __call__(self, settings: config.BridgeSettings) -> AsyncIterator[FakeClient]:
        yield FakeClient(self.fake)


class SettingsBox:
    def __init__(self, value: config.BridgeSettings) -> None:
        self.value = value

    def replace(self, **changes: Any) -> None:
        self.value = dataclasses.replace(self.value, **changes)


def build_settings(tmp_path: Path, **overrides: Any) -> config.BridgeSettings:
    session = tmp_path / "telegram.session"
    session.write_bytes(b"fake")
    session.chmod(0o600)
    values: dict[str, Any] = {
        "api_id": 123456,
        "api_hash": "fake-api-hash",
        "chat_ids": (FAKE_CHAT_A, FAKE_CHAT_B),
        "send_chat_ids": (FAKE_CHAT_A,),
        "allow_send": False,
        "legacy_send": False,
        "session_path": session,
        "max_attachment_bytes": 1024 * 1024,
        "response_budget_bytes": 65536,
        "attachment_dir": tmp_path / "attachments",
        "call_timeout_s": 30.0,
        "attachment_ttl_hours": 24,
        "attachment_store_max_bytes": 64 * 1024 * 1024,
        "enable_attachment_store": False,
    }
    values.update(overrides)
    return config.BridgeSettings(**values)


@pytest.fixture
def fake() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def settings_box(tmp_path: Path) -> SettingsBox:
    return SettingsBox(build_settings(tmp_path))


@pytest.fixture
def bridge(settings_box: SettingsBox, fake: FakeTelegram) -> Iterator[core.Bridge]:
    instance = core.Bridge(
        settings_loader=lambda: settings_box.value,
        client_factory=FakeFactory(fake),
        clock=lambda: fake.now,
    )
    core.configure(instance)
    yield instance
    core.configure(None)
