"""Regression tests for bounded, race-safe temp-file reads in the store."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hermes_telegram_mcp import store


def make_store(tmp_path: Path) -> store.AttachmentStore:
    return store.AttachmentStore(tmp_path / "store", 24, 1024)


def commit(store_obj: store.AttachmentStore, temp: Path, **overrides):
    values = {
        "file_name": "notes.md",
        "mime": "text/markdown",
        "ext": "md",
        "chat_id": 1000000001,
        "message_id": 1,
        "index": 0,
        "declared_size": None,
        "max_file_bytes": 10,
    }
    values.update(overrides)
    return store_obj.commit_temp(temp, **values)


@pytest.mark.parametrize("declared_size", [None, 50])
def test_oversize_temp_refused_before_any_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declared_size: int | None
) -> None:
    store_obj = make_store(tmp_path)
    root = store_obj.ensure_root()
    temp = root / "oversize.md"
    temp.write_bytes(b"x" * 50)
    read_lengths: list[int] = []
    real_read = os.read

    def spy(fd: int, length: int) -> bytes:
        read_lengths.append(length)
        return real_read(fd, length)

    monkeypatch.setattr(store.os, "read", spy)
    with pytest.raises(store.StoreFailure) as excinfo:
        commit(store_obj, temp, declared_size=declared_size, max_file_bytes=10)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    assert read_lengths == []
    assert not temp.exists()


def test_growing_file_after_fstat_is_caught_by_bounded_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_obj = make_store(tmp_path)
    root = store_obj.ensure_root()
    temp = root / "growing.md"
    temp.write_bytes(b"a" * 5)
    read_lengths: list[int] = []
    received: list[int] = []
    real_read = os.read

    def spy(fd: int, length: int) -> bytes:
        read_lengths.append(length)
        if len(read_lengths) == 1:
            with temp.open("ab") as handle:
                handle.write(b"b" * 25)
        chunk = real_read(fd, length)
        received.append(len(chunk))
        return chunk

    monkeypatch.setattr(store.os, "read", spy)
    with pytest.raises(store.StoreFailure) as excinfo:
        commit(store_obj, temp, declared_size=None, max_file_bytes=10)
    assert excinfo.value.code == "E_ATTACHMENT_TOO_LARGE"
    assert read_lengths and all(length <= 11 for length in read_lengths)
    assert sum(received) <= 11
    assert not temp.exists()


def test_growing_file_mismatching_declared_size_is_corrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_obj = make_store(tmp_path)
    root = store_obj.ensure_root()
    temp = root / "growing-small.md"
    temp.write_bytes(b"a" * 5)
    real_read = os.read
    appended = False

    def spy(fd: int, length: int) -> bytes:
        nonlocal appended
        if not appended:
            appended = True
            with temp.open("ab") as handle:
                handle.write(b"b" * 3)
        return real_read(fd, length)

    monkeypatch.setattr(store.os, "read", spy)
    with pytest.raises(store.StoreFailure) as excinfo:
        commit(store_obj, temp, declared_size=5, max_file_bytes=100)
    assert excinfo.value.code == "E_ATTACHMENT_CORRUPT"
    assert not temp.exists()


def test_symlink_temp_is_rejected_without_touching_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_obj = make_store(tmp_path)
    root = store_obj.ensure_root()
    outside = tmp_path / "outside.md"
    outside.write_bytes(b"secret")
    temp = root / "symlink.md"
    temp.symlink_to(outside)
    read_lengths: list[int] = []
    real_read = os.read

    def spy(fd: int, length: int) -> bytes:
        read_lengths.append(length)
        return real_read(fd, length)

    monkeypatch.setattr(store.os, "read", spy)
    with pytest.raises(store.StoreFailure) as excinfo:
        commit(store_obj, temp, declared_size=6, max_file_bytes=1024)
    assert excinfo.value.code == "E_STORE_UNSAFE"
    assert read_lengths == []
    assert outside.read_bytes() == b"secret"


def test_fifo_temp_is_rejected_without_blocking(tmp_path: Path) -> None:
    store_obj = make_store(tmp_path)
    root = store_obj.ensure_root()
    temp = root / "fifo.md"
    os.mkfifo(temp)
    with pytest.raises(store.StoreFailure) as excinfo:
        commit(store_obj, temp, declared_size=None, max_file_bytes=1024)
    assert excinfo.value.code == "E_STORE_UNSAFE"
    assert "regular file" in excinfo.value.message
    assert not temp.exists()
