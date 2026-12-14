from __future__ import annotations

from pathlib import Path

import pytest

from hermes_telegram_mcp import config


def write_config(path: Path, text: str, mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def test_reads_owner_only_file(tmp_path: Path) -> None:
    path = write_config(
        tmp_path / "config.env",
        "# comment\nTG_API_ID=123456\nTG_API_HASH=abc\nHERMES_CHAT_IDS=1000000001, 1000000002\n",
    )
    conf = config.read_config_file(path)
    assert conf["TG_API_ID"] == "123456"
    assert config.parse_chat_ids(conf) == (1000000001, 1000000002)


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o666])
def test_permissive_file_mode_rejected(tmp_path: Path, mode: int) -> None:
    path = write_config(tmp_path / "config.env", "TG_API_ID=1\n", mode=mode)
    with pytest.raises(RuntimeError, match="too permissive"):
        config.read_config_file(path)


def test_unknown_key_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path / "config.env", "TG_API_ID=1\nTG_API_HASH=h\nBOGUS=1\n")
    with pytest.raises(ValueError, match="Unknown config key: BOGUS"):
        config.read_config_file(path)


def test_missing_equals_rejected(tmp_path: Path) -> None:
    path = write_config(tmp_path / "config.env", "TG_API_ID=1\nnot a line\n")
    with pytest.raises(ValueError, match="Invalid config line 2"):
        config.read_config_file(path)


def test_no_shell_execution(tmp_path: Path) -> None:
    marker = tmp_path / "pwned"
    path = write_config(
        tmp_path / "config.env",
        f"TG_API_ID=123456\nTG_API_HASH=$(touch {marker})\nHERMES_CHAT_IDS=1000000001\n",
    )
    conf = config.read_config_file(path)
    assert conf["TG_API_HASH"] == f"$(touch {marker})"
    assert not marker.exists()


def test_quotes_are_stripped(tmp_path: Path) -> None:
    path = write_config(
        tmp_path / "config.env",
        'TG_API_ID=123456\nTG_API_HASH="quoted"\nHERMES_CHAT_IDS=\'1000000001\'\n',
    )
    conf = config.read_config_file(path)
    assert conf["TG_API_HASH"] == "quoted"
    assert config.parse_chat_ids(conf) == (1000000001,)


@pytest.mark.parametrize(
    "raw",
    ["1000000001,", ",1000000001", "1000000001,1000000001", "0", "abc", "1;2", ""],
)
def test_bad_chat_ids_rejected(raw: str) -> None:
    with pytest.raises((ValueError, RuntimeError)):
        config.parse_chat_ids({"HERMES_CHAT_IDS": raw})


def test_legacy_single_chat_fallback_and_precedence() -> None:
    assert config.parse_chat_ids({"HERMES_CHAT_ID": "1000000001"}) == (1000000001,)
    assert config.parse_chat_ids(
        {"HERMES_CHAT_ID": "1000000001", "HERMES_CHAT_IDS": "1000000002,1000000003"}
    ) == (1000000002, 1000000003)


def test_negative_dialog_ids_allowed() -> None:
    assert config.parse_chat_ids({"HERMES_CHAT_IDS": "-100123456,1000000001"}) == (
        -100123456,
        1000000001,
    )


def test_too_many_chats_rejected() -> None:
    ids = ",".join(str(2000000000 + index) for index in range(config.MAX_CHATS + 1))
    with pytest.raises(RuntimeError, match="Too many"):
        config.parse_chat_ids({"HERMES_CHAT_IDS": ids})


def test_send_ids_must_be_subset() -> None:
    conf = {"HERMES_CHAT_IDS": "1000000001,1000000002", "HERMES_SEND_CHAT_IDS": "1000000003"}
    with pytest.raises(ValueError, match="subset"):
        config.parse_send_chat_ids(conf, (1000000001, 1000000002))


def test_send_ids_parsed_and_empty_by_default() -> None:
    assert config.parse_send_chat_ids({"HERMES_CHAT_IDS": "1000000001"}, (1000000001,)) == ()
    assert config.parse_send_chat_ids(
        {"HERMES_SEND_CHAT_IDS": "1000000001"}, (1000000001, 1000000002)
    ) == (1000000001,)


def test_send_policy_defaults_and_legacy_switch(tmp_path: Path) -> None:
    base = config.BridgeSettings(
        api_id=1,
        api_hash="h",
        chat_ids=(1000000001, 1000000002),
        send_chat_ids=(1000000001,),
        allow_send=False,
        legacy_send=False,
        session_path=tmp_path / "telegram.session",
        max_attachment_bytes=1024,
        response_budget_bytes=65536,
        attachment_dir=tmp_path / "attachments",
    )
    assert not base.can_send(1000000001)
    assert base.can_send(1000000002) is False

    enabled = config.BridgeSettings(**{**base.__dict__, "allow_send": True})
    assert enabled.can_send(1000000001)
    assert not enabled.can_send(1000000002)

    legacy = config.BridgeSettings(**{**base.__dict__, "legacy_send": True})
    assert legacy.can_send(1000000002)
    assert not legacy.can_send(1000000003)


def test_bool_parsing() -> None:
    for raw in ("true", "TRUE", "1", "yes", "on", " true "):
        assert config.parse_bool(raw)
    for raw in ("", "false", "0", "no", "off", "maybe", None):
        assert not config.parse_bool(raw)


def test_numeric_caps_are_clamped() -> None:
    assert config.parse_max_attachment_bytes({}) == config.DEFAULT_MAX_ATTACHMENT_BYTES
    assert config.parse_max_attachment_bytes({"HERMES_MAX_ATTACHMENT_BYTES": "999999999"}) == (
        config.HARD_MAX_ATTACHMENT_BYTES
    )
    assert config.parse_max_attachment_bytes({"HERMES_MAX_ATTACHMENT_BYTES": "0"}) == 1
    assert config.parse_max_attachment_bytes({"HERMES_MAX_ATTACHMENT_BYTES": "nope"}) == (
        config.DEFAULT_MAX_ATTACHMENT_BYTES
    )
    assert config.parse_response_budget_bytes({}) == config.DEFAULT_RESPONSE_BUDGET_BYTES
    assert config.parse_response_budget_bytes({"HERMES_RESPONSE_BUDGET_BYTES": "1"}) == (
        config.MIN_RESPONSE_BUDGET_BYTES
    )


def test_path_resolution_prefers_new_then_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    legacy = tmp_path / "legacy" / "bridge.env"
    monkeypatch.setattr(config, "legacy_config_path", lambda: legacy)
    monkeypatch.setattr(config, "legacy_session_path", lambda: tmp_path / "legacy" / "s.session")

    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg-config")}
    new_path = config.default_config_path(env)
    assert config.resolve_config_path(env) == new_path

    write_config(legacy, "TG_API_ID=1\n")
    assert config.resolve_config_path(env) == legacy

    write_config(new_path, "TG_API_ID=1\n")
    assert config.resolve_config_path(env) == new_path

    explicit = tmp_path / "elsewhere.env"
    assert config.resolve_config_path({**env, config.CONFIG_ENV: str(explicit)}) == explicit


def test_session_path_env_override(tmp_path: Path) -> None:
    target = tmp_path / "custom" / "tg.session"
    assert config.resolve_session_path({config.SESSION_ENV: str(target)}) == target


def test_load_settings_requires_owner_only_session(tmp_path: Path) -> None:
    cfg = write_config(
        tmp_path / "config.env",
        "TG_API_ID=123456\nTG_API_HASH=h\nHERMES_CHAT_IDS=1000000001\n",
    )
    session = tmp_path / "telegram.session"
    session.write_bytes(b"x")
    session.chmod(0o644)
    env = {config.SESSION_ENV: str(session)}
    with pytest.raises(RuntimeError, match="chmod 600"):
        config.load_settings(config_path=cfg, environ=env)

    session.chmod(0o600)
    loaded = config.load_settings(config_path=cfg, environ=env)
    assert loaded.chat_ids == (1000000001,)
    assert loaded.session_path == session


def test_load_settings_missing_session(tmp_path: Path) -> None:
    cfg = write_config(
        tmp_path / "config.env",
        "TG_API_ID=123456\nTG_API_HASH=h\nHERMES_CHAT_IDS=1000000001\n",
    )
    with pytest.raises(RuntimeError, match="session not found"):
        config.load_settings(
            config_path=cfg, environ={config.SESSION_ENV: str(tmp_path / "missing.session")}
        )


def test_load_settings_requires_credentials(tmp_path: Path) -> None:
    cfg = write_config(tmp_path / "config.env", "HERMES_CHAT_IDS=1000000001\n")
    with pytest.raises(RuntimeError, match="TG_API_ID"):
        config.load_settings(config_path=cfg, environ={}, check_session=False)


def test_env_overrides_file(tmp_path: Path) -> None:
    cfg = write_config(
        tmp_path / "config.env",
        "TG_API_ID=123456\nTG_API_HASH=file\nHERMES_CHAT_IDS=1000000001\n",
    )
    conf = config.settings(config_path=cfg, environ={"TG_API_HASH": "env-value"})
    assert conf["TG_API_HASH"] == "env-value"

    loaded = config.load_settings(
        config_path=cfg,
        environ={
            "TG_API_HASH": "env-value",
            "HERMES_TELEGRAM_MCP_ALLOW_SEND": "true",
            "HERMES_SEND_CHAT_IDS": "1000000001",
        },
        check_session=False,
    )
    assert loaded.api_hash == "env-value"
    assert loaded.allow_send is True
    assert loaded.send_chat_ids == (1000000001,)


def test_attachment_store_flag_defaults_off_and_parses(tmp_path: Path) -> None:
    assert config.attachment_store_enabled(environ={}) is False
    cfg = write_config(
        tmp_path / "config.env",
        "TG_API_ID=123456\nTG_API_HASH=h\nHERMES_CHAT_IDS=1000000001\n"
        "HERMES_TELEGRAM_MCP_ENABLE_ATTACHMENT_STORE=true\n",
    )
    assert config.attachment_store_enabled(environ={config.CONFIG_ENV: str(cfg)}) is True

    loaded = config.load_settings(
        config_path=cfg,
        environ={},
        check_session=False,
    )
    assert loaded.enable_attachment_store is True

    cfg_off = write_config(
        tmp_path / "off.env",
        "TG_API_ID=123456\nTG_API_HASH=h\nHERMES_CHAT_IDS=1000000001\n",
    )
    assert config.attachment_store_enabled(environ={config.CONFIG_ENV: str(cfg_off)}) is False
    loaded_off = config.load_settings(
        config_path=cfg_off,
        environ={},
        check_session=False,
    )
    assert loaded_off.enable_attachment_store is False
