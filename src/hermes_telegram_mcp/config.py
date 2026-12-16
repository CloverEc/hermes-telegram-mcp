"""Configuration loading and validation.

The config file is a strict ``KEY=VALUE`` file (no shell sourcing, no ``export``
prefixes, no interpolation). Values may be single- or double-quoted. Unknown keys
are rejected so a typo cannot silently widen access.

All paths are resolved lazily from the environment so tests and alternative
deployments never depend on one absolute home directory.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "hermes-telegram-mcp"
LEGACY_APP_NAME = "hermes-telegram-observer"

CONFIG_ENV = "HERMES_TELEGRAM_MCP_CONFIG"
SESSION_ENV = "HERMES_TELEGRAM_MCP_SESSION"
ENABLE_ATTACHMENT_STORE_ENV = "HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE"
MARKDOWN_CACHE_ENV = "HERMES_TELEGRAM_MCP_MARKDOWN_CACHE"
MARKDOWN_CACHE_TTL_ENV = "HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_TTL_S"
MARKDOWN_CACHE_MAX_BYTES_ENV = "HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_BYTES"
MARKDOWN_CACHE_MAX_ENTRIES_ENV = "HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_ENTRIES"
MARKDOWN_CACHE_MAX_DOWNLOADS_ENV = "HERMES_TELEGRAM_MCP_MARKDOWN_CACHE_MAX_DOWNLOADS"
CHAT_REQUIRED_MESSAGE = (
    "chat_id is required when multiple chats are configured; "
    "call list_hermes_telegram_chats"
)

MAX_TEXT = 3500  # Conservative bound below Telegram's 4096 UTF-16-unit limit
MAX_CHATS = 20
MAX_SEND_CHATS = 20
DEFAULT_MAX_ATTACHMENT_BYTES = 1024 * 1024
HARD_MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024
DEFAULT_RESPONSE_BUDGET_BYTES = 65536
MIN_RESPONSE_BUDGET_BYTES = 1024
MAX_RESPONSE_BUDGET_BYTES = 1024 * 1024
DEFAULT_CALL_TIMEOUT_S = 30.0
MIN_CALL_TIMEOUT_S = 1.0
MAX_CALL_TIMEOUT_S = 300.0
DEFAULT_ATTACHMENT_TTL_HOURS = 24
MIN_ATTACHMENT_TTL_HOURS = 1
MAX_ATTACHMENT_TTL_HOURS = 720
DEFAULT_ATTACHMENT_STORE_MAX_BYTES = 64 * 1024 * 1024
MIN_ATTACHMENT_STORE_MAX_BYTES = 1024
MAX_ATTACHMENT_STORE_MAX_BYTES = 1024 * 1024 * 1024
DEFAULT_MARKDOWN_CACHE_TTL_S = 120
MAX_MARKDOWN_CACHE_TTL_S = 900
DEFAULT_MARKDOWN_CACHE_MAX_BYTES = 8 * 1024 * 1024
MAX_MARKDOWN_CACHE_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MARKDOWN_CACHE_MAX_ENTRIES = 4
MAX_MARKDOWN_CACHE_MAX_ENTRIES = 32
DEFAULT_MARKDOWN_CACHE_MAX_DOWNLOADS = 2
MAX_MARKDOWN_CACHE_MAX_DOWNLOADS = 8

ALLOWED_KEYS = frozenset(
    {
        "TG_API_ID",
        "TG_API_HASH",
        "HERMES_CHAT_ID",
        "HERMES_CHAT_IDS",
        "HERMES_SEND_CHAT_IDS",
        "HERMES_TELEGRAM_MCP_ALLOW_SEND",
        "HERMES_TELEGRAM_MCP_LEGACY_SEND",
        "HERMES_MAX_ATTACHMENT_BYTES",
        "HERMES_RESPONSE_BUDGET_BYTES",
        "HERMES_CALL_TIMEOUT_S",
        "HERMES_ATTACHMENT_DIR",
        "HERMES_ATTACHMENT_TTL_HOURS",
        "HERMES_ATTACHMENT_STORE_MAX_BYTES",
        "HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE",
        MARKDOWN_CACHE_ENV,
        MARKDOWN_CACHE_TTL_ENV,
        MARKDOWN_CACHE_MAX_BYTES_ENV,
        MARKDOWN_CACHE_MAX_ENTRIES_ENV,
        MARKDOWN_CACHE_MAX_DOWNLOADS_ENV,
    }
)

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_CHAT_ID_RE = re.compile(r"-?[0-9]+")


@dataclass(frozen=True)
class BridgeSettings:
    """Fully validated runtime settings for one bridge process."""

    api_id: int
    api_hash: str
    chat_ids: tuple[int, ...]
    send_chat_ids: tuple[int, ...]
    allow_send: bool
    legacy_send: bool
    session_path: Path
    max_attachment_bytes: int
    response_budget_bytes: int
    attachment_dir: Path
    call_timeout_s: float = DEFAULT_CALL_TIMEOUT_S
    attachment_ttl_hours: int = DEFAULT_ATTACHMENT_TTL_HOURS
    attachment_store_max_bytes: int = DEFAULT_ATTACHMENT_STORE_MAX_BYTES
    enable_attachment_store: bool = False
    markdown_cache_enabled: bool = False
    markdown_cache_ttl_s: int = DEFAULT_MARKDOWN_CACHE_TTL_S
    markdown_cache_max_bytes: int = DEFAULT_MARKDOWN_CACHE_MAX_BYTES
    markdown_cache_max_entries: int = DEFAULT_MARKDOWN_CACHE_MAX_ENTRIES
    markdown_cache_max_downloads: int = DEFAULT_MARKDOWN_CACHE_MAX_DOWNLOADS

    def can_send(self, chat_id: int) -> bool:
        """Return True only when the chat is explicitly cleared for sending.

        ``HERMES_TELEGRAM_MCP_LEGACY_SEND=true`` restores the pre-0.1 behaviour
        where any allow-listed chat is sendable. It is intentionally opt-in and
        does not widen the read allow-list.
        """
        if self.legacy_send:
            return chat_id in self.chat_ids
        return self.allow_send and chat_id in self.send_chat_ids


def _xdg_dir(env: dict[str, str], variable: str, fallback: str) -> Path:
    raw = env.get(variable, "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / fallback


def default_config_path(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    explicit = env.get(CONFIG_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return _xdg_dir(env, "XDG_CONFIG_HOME", ".config") / APP_NAME / "config.env"


def legacy_config_path() -> Path:
    return Path.home() / ".config" / LEGACY_APP_NAME / "bridge.env"


def default_session_path(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    explicit = env.get(SESSION_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return _xdg_dir(env, "XDG_DATA_HOME", ".local/share") / APP_NAME / "telegram.session"


def legacy_session_path() -> Path:
    return Path.home() / ".local" / "share" / LEGACY_APP_NAME / "telegram.session"


def default_attachment_dir(
    env: dict[str, str] | None = None,
    conf: dict[str, str] | None = None,
) -> Path:
    env = dict(os.environ) if env is None else env
    explicit = (conf or {}).get("HERMES_ATTACHMENT_DIR", "").strip() or env.get(
        "HERMES_ATTACHMENT_DIR", ""
    ).strip()
    if explicit:
        return Path(explicit).expanduser()
    return _xdg_dir(env, "XDG_DATA_HOME", ".local/share") / APP_NAME / "attachments"


def resolve_config_path(env: dict[str, str] | None = None) -> Path:
    """Pick the config file, preferring the new location.

    The legacy observer path is only consulted when the new file is absent, so a
    deployment copied over from ``hermes-telegram-observer`` keeps working while
    users migrate.
    """
    env = dict(os.environ) if env is None else env
    explicit = env.get(CONFIG_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    new_path = default_config_path(env)
    if new_path.is_file():
        return new_path
    old_path = legacy_config_path()
    if old_path.is_file():
        return old_path
    return new_path


def resolve_session_path(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    explicit = env.get(SESSION_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    new_path = default_session_path(env)
    if new_path.is_file():
        return new_path
    old_path = legacy_session_path()
    if old_path.is_file():
        return old_path
    return new_path


def parse_bool(value: str | None) -> bool:
    return value is not None and value.strip().lower() in _TRUTHY


def read_config_file(path: Path) -> dict[str, str]:
    """Parse an owner-private ``KEY=VALUE`` file without executing anything."""
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise RuntimeError(f"Credentials file too permissive: chmod 600 {path}")
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise ValueError(f"Invalid config line {number}")
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key not in ALLOWED_KEYS:
            raise ValueError(f"Unknown config key: {key}")
        result[key] = value.strip().strip('"').strip("'")
    return result


def settings(
    config_path: Path | None = None,
    environ: dict[str, str] | None = None,
) -> dict[str, str]:
    """Merge the config file with allow-listed environment overrides."""
    env = dict(os.environ) if environ is None else environ
    path = resolve_config_path(env) if config_path is None else config_path
    result = read_config_file(path)
    result.update({key: val for key, val in env.items() if key in ALLOWED_KEYS and val})
    return result


def parse_chat_ids(conf: dict[str, str]) -> tuple[int, ...]:
    """Parse ``HERMES_CHAT_IDS`` with legacy ``HERMES_CHAT_ID`` fallback."""
    raw = conf.get("HERMES_CHAT_IDS", "").strip() or conf.get("HERMES_CHAT_ID", "").strip()
    if not raw:
        raise RuntimeError("Configure HERMES_CHAT_IDS=123,456 (or legacy HERMES_CHAT_ID)")
    return _parse_id_list(raw, "HERMES_CHAT_IDS", MAX_CHATS)


def _parse_id_list(raw: str, label: str, limit: int) -> tuple[int, ...]:
    parts = raw.split(",")
    if len(parts) > limit:
        raise RuntimeError(f"Too many Telegram chat IDs in {label} (max {limit})")
    ids: list[int] = []
    for item in parts:
        token = item.strip()
        if not _CHAT_ID_RE.fullmatch(token):
            raise ValueError(f"{label} must contain comma-separated Telegram dialog IDs")
        peer_id = int(token)
        if peer_id == 0 or peer_id in ids:
            raise ValueError(f"{label} contains duplicate or zero IDs")
        ids.append(peer_id)
    return tuple(ids)


def parse_send_chat_ids(conf: dict[str, str], allowed_ids: tuple[int, ...]) -> tuple[int, ...]:
    """Parse the send allow-list; it must be a subset of the read allow-list."""
    raw = conf.get("HERMES_SEND_CHAT_IDS", "").strip()
    if not raw:
        return ()
    ids = _parse_id_list(raw, "HERMES_SEND_CHAT_IDS", MAX_SEND_CHATS)
    if any(peer_id not in allowed_ids for peer_id in ids):
        raise ValueError("HERMES_SEND_CHAT_IDS must be a subset of HERMES_CHAT_IDS")
    return ids


def _clamped_int(raw: str | None, default: int, low: int, high: int) -> int:
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        return default
    return max(low, min(value, high))


def parse_max_attachment_bytes(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get("HERMES_MAX_ATTACHMENT_BYTES"),
        DEFAULT_MAX_ATTACHMENT_BYTES,
        1,
        HARD_MAX_ATTACHMENT_BYTES,
    )


def parse_response_budget_bytes(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get("HERMES_RESPONSE_BUDGET_BYTES"),
        DEFAULT_RESPONSE_BUDGET_BYTES,
        MIN_RESPONSE_BUDGET_BYTES,
        MAX_RESPONSE_BUDGET_BYTES,
    )


def parse_call_timeout_s(conf: dict[str, str]) -> float:
    raw = conf.get("HERMES_CALL_TIMEOUT_S")
    if raw is None or not str(raw).strip():
        return DEFAULT_CALL_TIMEOUT_S
    try:
        value = float(str(raw).strip())
    except ValueError:
        return DEFAULT_CALL_TIMEOUT_S
    return max(MIN_CALL_TIMEOUT_S, min(value, MAX_CALL_TIMEOUT_S))


def parse_attachment_ttl_hours(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get("HERMES_ATTACHMENT_TTL_HOURS"),
        DEFAULT_ATTACHMENT_TTL_HOURS,
        MIN_ATTACHMENT_TTL_HOURS,
        MAX_ATTACHMENT_TTL_HOURS,
    )


def parse_attachment_store_max_bytes(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get("HERMES_ATTACHMENT_STORE_MAX_BYTES"),
        DEFAULT_ATTACHMENT_STORE_MAX_BYTES,
        MIN_ATTACHMENT_STORE_MAX_BYTES,
        MAX_ATTACHMENT_STORE_MAX_BYTES,
    )


def parse_markdown_cache_enabled(conf: dict[str, str]) -> bool:
    """Opt-in snapshot cache: default OFF (fail-closed).

    Unset, empty, whitespace-only, false-like (``off``/``false``/``0``/``no``)
    and any invalid value leave the cache OFF. It turns ON only for an explicit
    truthy value (``1``/``true``/``yes``/``on``).
    """
    return parse_bool(conf.get(MARKDOWN_CACHE_ENV))


def parse_markdown_cache_ttl_s(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get(MARKDOWN_CACHE_TTL_ENV),
        DEFAULT_MARKDOWN_CACHE_TTL_S,
        1,
        MAX_MARKDOWN_CACHE_TTL_S,
    )


def parse_markdown_cache_max_bytes(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get(MARKDOWN_CACHE_MAX_BYTES_ENV),
        DEFAULT_MARKDOWN_CACHE_MAX_BYTES,
        0,
        MAX_MARKDOWN_CACHE_MAX_BYTES,
    )


def parse_markdown_cache_max_entries(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get(MARKDOWN_CACHE_MAX_ENTRIES_ENV),
        DEFAULT_MARKDOWN_CACHE_MAX_ENTRIES,
        0,
        MAX_MARKDOWN_CACHE_MAX_ENTRIES,
    )


def parse_markdown_cache_max_downloads(conf: dict[str, str]) -> int:
    return _clamped_int(
        conf.get(MARKDOWN_CACHE_MAX_DOWNLOADS_ENV),
        DEFAULT_MARKDOWN_CACHE_MAX_DOWNLOADS,
        1,
        MAX_MARKDOWN_CACHE_MAX_DOWNLOADS,
    )


def attachment_store_enabled(
    environ: dict[str, str] | None = None,
    config_path: Path | None = None,
) -> bool:
    """Return whether the optional disk-store tools should be registered.

    This reads only the raw config key (file plus environment) and never
    validates credentials or the session file, so MCP initialize/list_tools
    stay lazy and work without Telegram access. Failures fail closed.
    """
    try:
        conf = settings(config_path=config_path, environ=environ)
    except (OSError, RuntimeError, ValueError):
        return False
    return parse_bool(conf.get(ENABLE_ATTACHMENT_STORE_ENV))


def check_session_file(path: Path) -> None:
    """Require an existing, owner-only Telethon session file."""
    if not path.is_file():
        raise RuntimeError(
            f"Telethon session not found: {path}; log in once with a trusted Telethon client"
        )
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise RuntimeError(f"Protect session with chmod 600 {path}")


def load_settings(
    config_path: Path | None = None,
    environ: dict[str, str] | None = None,
    *,
    check_session: bool = True,
) -> BridgeSettings:
    """Build validated :class:`BridgeSettings` from file + environment."""
    env = dict(os.environ) if environ is None else environ
    conf = settings(config_path=config_path, environ=env)
    try:
        api_id = int(conf.get("TG_API_ID", ""))
        api_hash = conf["TG_API_HASH"]
    except (KeyError, ValueError) as exc:
        raise RuntimeError("Configure numeric TG_API_ID and TG_API_HASH") from exc
    if api_id <= 0 or not api_hash.strip():
        raise RuntimeError("Invalid Telegram credentials")

    chat_ids = parse_chat_ids(conf)
    send_chat_ids = parse_send_chat_ids(conf, chat_ids)
    session_path = resolve_session_path(env)
    if check_session:
        check_session_file(session_path)
    return BridgeSettings(
        api_id=api_id,
        api_hash=api_hash.strip(),
        chat_ids=chat_ids,
        send_chat_ids=send_chat_ids,
        allow_send=parse_bool(conf.get("HERMES_TELEGRAM_MCP_ALLOW_SEND")),
        legacy_send=parse_bool(conf.get("HERMES_TELEGRAM_MCP_LEGACY_SEND")),
        session_path=session_path,
        max_attachment_bytes=parse_max_attachment_bytes(conf),
        response_budget_bytes=parse_response_budget_bytes(conf),
        attachment_dir=default_attachment_dir(env, conf),
        call_timeout_s=parse_call_timeout_s(conf),
        attachment_ttl_hours=parse_attachment_ttl_hours(conf),
        attachment_store_max_bytes=parse_attachment_store_max_bytes(conf),
        enable_attachment_store=parse_bool(conf.get(ENABLE_ATTACHMENT_STORE_ENV)),
        markdown_cache_enabled=parse_markdown_cache_enabled(conf),
        markdown_cache_ttl_s=parse_markdown_cache_ttl_s(conf),
        markdown_cache_max_bytes=parse_markdown_cache_max_bytes(conf),
        markdown_cache_max_entries=parse_markdown_cache_max_entries(conf),
        markdown_cache_max_downloads=parse_markdown_cache_max_downloads(conf),
    )


def select_chat(chat_id: int | None, allowed_ids: tuple[int, ...]) -> int:
    """Resolve the destination, failing closed when the choice is ambiguous."""
    if chat_id is None or int(chat_id) == 0:
        if len(allowed_ids) == 1:
            return allowed_ids[0]
        raise ValueError(
            "Multiple chats configured: specify chat_id from list_hermes_telegram_chats"
        )
    selected = int(chat_id)
    if selected not in allowed_ids:
        raise ValueError("chat_id is not on the configured allowlist")
    return selected


def preview_text(text: str) -> str:
    """Render the never-sent preview and enforce Telegram's practical size cap."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty prompt")
    units = len(text.encode("utf-16-le")) // 2
    if units > MAX_TEXT:
        raise ValueError(f"Message too long: {units} UTF-16 units (max {MAX_TEXT})")
    return f"DRY RUN — not sent ({units} UTF-16 units)\n\n{text}"
