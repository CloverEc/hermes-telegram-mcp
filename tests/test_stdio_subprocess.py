"""Real stdio subprocess handshake without credentials or Telegram access.

Spawns ``python -m hermes_telegram_mcp`` with a config file containing fake
placeholder credentials and a non-existent session path. A sitecustomize audit
hook blocks socket connections so any network attempt during initialize or
list_tools fails the subprocess. Both default and store-enabled tool surfaces
are checked for names, defaults and required fields.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from test_contract import (
    EXT_SCHEMAS,
    LEGACY_SCHEMAS,
    STORE_TOOL_SCHEMAS,
    _defaults,
)

from hermes_telegram_mcp import config


def _write_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.env"
    cfg.write_text(
        "TG_API_ID=123456\n"
        "TG_API_HASH=placeholder-not-a-real-hash\n"
        "HERMES_CHAT_IDS=1000000001\n",
        encoding="utf-8",
    )
    cfg.chmod(0o600)
    return cfg


def _write_network_guard(tmp_path: Path) -> tuple[Path, Path]:
    guard_dir = tmp_path / "guard"
    guard_dir.mkdir()
    audit_log = tmp_path / "network-audit.log"
    (guard_dir / "sitecustomize.py").write_text(
        "import os\n"
        "import pathlib\n"
        "import sys\n"
        "LOG = pathlib.Path(os.environ.get('HERMES_TEST_AUDIT_LOG', ''))\n"
        "def _hook(event, args):\n"
        "    if event in {'socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname'}:\n"
        "        if str(LOG):\n"
        "            LOG.write_text(event + ' ' + repr(args), encoding='utf-8')\n"
        "        raise RuntimeError('network access attempted during handshake')\n"
        "sys.addaudithook(_hook)\n",
        encoding="utf-8",
    )
    return guard_dir, audit_log


async def _handshake(
    tmp_path: Path, enable_store: bool, schema_map: dict[str, dict]
) -> None:
    cfg = _write_config(tmp_path)
    session_path = tmp_path / "missing.session"
    guard_dir, audit_log = _write_network_guard(tmp_path)
    env = dict(os.environ)
    env[config.CONFIG_ENV] = str(cfg)
    env[config.SESSION_ENV] = str(session_path)
    env["HERMES_TEST_AUDIT_LOG"] = str(audit_log)
    if enable_store:
        env[config.ENABLE_ATTACHMENT_STORE_ENV] = "true"
    else:
        env.pop(config.ENABLE_ATTACHMENT_STORE_ENV, None)
    env.pop(config.MARKDOWN_CACHE_ENV, None)
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(guard_dir)
        if not existing_pythonpath
        else str(guard_dir) + os.pathsep + existing_pythonpath
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "hermes_telegram_mcp"],
        env=env,
        cwd=str(tmp_path),
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init = await session.initialize()
            assert init.server_info.name == "hermes-telegram"
            assert "untrusted" in (init.instructions or "")
            listing = await session.list_tools()
    names = {tool.name for tool in listing.tools}
    assert names == set(schema_map)
    by_name = {tool.name: tool for tool in listing.tools}
    for name, expected in schema_map.items():
        schema = by_name[name].input_schema
        assert _defaults(schema) == expected, name
        required = set(schema.get("required", []))
        assert required == {param for param, default in expected.items() if default is None}, name
    assert not audit_log.exists()
    assert not session_path.exists()
    assert not cfg.with_name("missing.session").exists()


@pytest.mark.asyncio
async def test_stdio_handshake_default_mode(tmp_path: Path) -> None:
    expected = {**LEGACY_SCHEMAS, **EXT_SCHEMAS}
    await _handshake(tmp_path, False, expected)


@pytest.mark.asyncio
async def test_stdio_handshake_store_enabled_mode(tmp_path: Path) -> None:
    expected = {**LEGACY_SCHEMAS, **EXT_SCHEMAS, **STORE_TOOL_SCHEMAS}
    await _handshake(tmp_path, True, expected)


def test_subprocess_env_unset_keeps_markdown_cache_off(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    session_path = tmp_path / "placeholder.session"
    session_path.write_bytes(b"fake-session-placeholder")
    session_path.chmod(0o600)
    guard_dir, audit_log = _write_network_guard(tmp_path)
    env = dict(os.environ)
    env[config.CONFIG_ENV] = str(cfg)
    env[config.SESSION_ENV] = str(session_path)
    env.pop(config.MARKDOWN_CACHE_ENV, None)
    env["HERMES_TEST_AUDIT_LOG"] = str(audit_log)
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(guard_dir)
        if not existing_pythonpath
        else str(guard_dir) + os.pathsep + existing_pythonpath
    )
    code = (
        "from hermes_telegram_mcp import config; "
        "print(config.load_settings().markdown_cache_enabled)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "False"
    assert not audit_log.exists()
