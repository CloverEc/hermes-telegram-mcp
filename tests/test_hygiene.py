"""Repository hygiene: no secrets, no absolute user paths, no Hermes DB access.

These are guard rails for an open-source release. They scan the working tree, not
the git history, and they tolerate obviously fake IDs inside test fixtures.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "node_modules",
}
SKIP_SUFFIXES = {".session", ".zip", ".pyc", ".png", ".jpg", ".woff", ".woff2"}
ALLOWED_FAKE_IDS = {"1000000001", "1000000002", "1000000003"}

# Split so this file does not trip its own scanner.
USER_PATH_PATTERNS = [
    "/" + "Users" + "/",
    "/" + "Volumes" + "/",
]
HOME_PATH = re.compile(r"/home/[a-z_][a-z0-9_.-]*/")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
API_HASH = re.compile(r"(?<![0-9a-fA-F])([0-9a-f]{32})(?![0-9a-fA-F])")
BOT_TOKEN = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")
API_KEY = re.compile(r"\bsk-[A-Za-z0-9]{20,}")
LONG_ID = re.compile(r"(?<![\d-])(\d{9,13})(?![\d])")


def repository_files() -> list[Path]:
    files = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        files.append(path)
    return files


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def test_no_absolute_user_paths_or_private_keys() -> None:
    problems = []
    for path in repository_files():
        text = read_text(path)
        relative = path.relative_to(ROOT)
        for marker in USER_PATH_PATTERNS:
            if marker in text:
                problems.append(f"{relative}: contains {marker}")
        if HOME_PATH.search(text):
            problems.append(f"{relative}: contains a /home/<user>/ path")
        if PRIVATE_KEY.search(text):
            problems.append(f"{relative}: contains a private key header")
    assert problems == []


def test_no_token_like_strings() -> None:
    problems = []
    for path in repository_files():
        text = read_text(path)
        relative = path.relative_to(ROOT)
        if API_HASH.search(text):
            problems.append(f"{relative}: possible 32-hex API hash")
        if BOT_TOKEN.search(text):
            problems.append(f"{relative}: possible bot token")
        if API_KEY.search(text):
            problems.append(f"{relative}: possible API key")
    assert problems == []


def test_no_unexpected_numeric_chat_ids() -> None:
    problems = []
    for path in repository_files():
        relative = path.relative_to(ROOT)
        if relative.parts and relative.parts[0] == "tests":
            continue
        if path.name == "uv.lock":
            continue
        for match in LONG_ID.finditer(read_text(path)):
            if match.group(1) not in ALLOWED_FAKE_IDS:
                problems.append(f"{relative}: {match.group(1)}")
    assert problems == []


def test_no_secret_files_present() -> None:
    offenders = []
    for path in ROOT.rglob("*"):
        if ".git" in path.parts:
            continue
        name = path.name
        if name == ".env" or name.endswith(".session") or name.endswith(".session-journal"):
            offenders.append(str(path.relative_to(ROOT)))
        if name.endswith(".zip"):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_no_hermes_database_access_in_source() -> None:
    forbidden = ("sqlite3", "aiosqlite", "state.db", "hermes.db", "db_sessions")
    problems = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        text = read_text(path)
        for needle in forbidden:
            if needle in text:
                problems.append(f"{path.relative_to(ROOT)}: {needle}")
    pyproject = read_text(ROOT / "pyproject.toml")
    for needle in forbidden:
        if needle in pyproject:
            problems.append(f"pyproject.toml: {needle}")
    assert problems == []


def test_examples_parse_and_use_placeholders() -> None:
    example_env = read_text(ROOT / "examples" / "config.example.env")
    assert "TG_API_ID=123456" in example_env
    assert "/path/to/" in example_env

    example_config = json.loads(
        read_text(ROOT / "examples" / "claude_desktop_config.example.json")
    )
    servers = example_config["mcpServers"]
    command = next(iter(servers.values()))
    assert command["command"].endswith("hermes-telegram-mcp")
    assert "/path/to/" in command["command"]
    assert all("/path/to/" in value for value in command["env"].values())


def test_license_is_present_and_unmodified_mit() -> None:
    text = read_text(ROOT / "LICENSE")
    assert text.startswith("MIT License")
    assert "Permission is hereby granted, free of charge" in text
