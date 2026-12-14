"""Dedicated on-disk attachment store.

Only this module writes into the attachment directory. Callers pass attachment
identifiers, never paths. Stored originals are:

* sanitized basenames only; the on-disk name is ``<sha256-prefix>.<ext>``;
* created with ``O_EXCL`` (never overwrite an existing file) and mode ``0600``;
* written to a temporary file inside the store first, verified against the
  declared size, hashed, fsynced, then hard-linked into place;
* tracked in an owner-only manifest, and only manifest-tracked files are ever
  evicted on TTL or store-cap pressure.

Symlinks anywhere that matters (store root, manifest, tracked file, or the
final resolved path escaping the root) are rejected with ``E_STORE_UNSAFE``.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import secrets
import stat
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MANIFEST_NAME = "manifest.json"
TEMP_PREFIX = ".tmp-"
LOCK_NAME = ".lock"
MANIFEST_VERSION = 1


class StoreFailure(Exception):
    """A store operation failed with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AttachmentStore:
    """Content-addressed, manifest-tracked attachment storage."""

    def __init__(self, root: Path, ttl_hours: int, max_bytes: int) -> None:
        self.root = Path(root)
        self.ttl_hours = int(ttl_hours)
        self.max_bytes = int(max_bytes)
        self._lock = threading.Lock()

    # -- path safety -----------------------------------------------------

    def _check_not_symlink(self, path: Path, label: str) -> None:
        try:
            if path.is_symlink():
                raise StoreFailure("E_STORE_UNSAFE", f"refusing symlink at {label}")
        except OSError as exc:  # pragma: no cover - defensive
            raise StoreFailure("E_STORE_UNSAFE", f"cannot inspect {label}") from exc

    def ensure_root(self) -> Path:
        self._check_not_symlink(self.root, "store root")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._check_not_symlink(self.root, "store root")
        if not self.root.is_dir():
            raise StoreFailure("E_STORE_UNSAFE", "store root is not a directory")
        with contextlib.suppress(OSError):
            self.root.chmod(0o700)
        return self.root.resolve()

    def _inside_root(self, path: Path) -> Path:
        root = self.ensure_root()
        candidate = path if path.is_absolute() else root / path
        self._check_not_symlink(candidate, "store file")
        try:
            resolved = candidate.resolve(strict=False)
        except OSError as exc:  # pragma: no cover - defensive
            raise StoreFailure("E_STORE_UNSAFE", "cannot resolve store path") from exc
        if resolved != root and root not in resolved.parents:
            raise StoreFailure("E_STORE_UNSAFE", "path escapes the attachment store")
        return candidate

    @property
    def manifest_path(self) -> Path:
        return self._inside_root(self.root / MANIFEST_NAME)

    # -- manifest --------------------------------------------------------

    def _read_manifest(self) -> dict[str, dict[str, Any]]:
        path = self.manifest_path
        if not path.exists():
            return {}
        self._check_not_symlink(path, "manifest")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StoreFailure("E_STORE_CORRUPT", "attachment manifest is unreadable") from exc
        if not isinstance(raw, dict) or raw.get("version") != MANIFEST_VERSION:
            raise StoreFailure("E_STORE_CORRUPT", "attachment manifest has an unknown format")
        entries = raw.get("entries")
        if not isinstance(entries, dict):
            raise StoreFailure("E_STORE_CORRUPT", "attachment manifest entries are invalid")
        return {str(key): dict(value) for key, value in entries.items() if isinstance(value, dict)}

    def _write_manifest(self, entries: dict[str, dict[str, Any]]) -> None:
        self.ensure_root()
        path = self.root / MANIFEST_NAME
        self._check_not_symlink(path, "manifest")
        payload = json.dumps(
            {"version": MANIFEST_VERSION, "entries": entries},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ).encode("utf-8")
        temp = self.root / f"{TEMP_PREFIX}manifest-{secrets.token_hex(6)}"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.replace(temp, path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                temp.unlink()

    # -- temp files / cleanup -------------------------------------------

    def create_temp(self) -> Path:
        root = self.ensure_root()
        for _ in range(8):
            candidate = root / f"{TEMP_PREFIX}{secrets.token_hex(8)}"
            try:
                fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            os.close(fd)
            return candidate
        raise StoreFailure("E_STORE_FULL", "could not allocate a temporary file in the store")

    def cleanup_temp(self, path: Path) -> None:
        """Remove a temp file after any failure; never raises."""
        with contextlib.suppress(OSError, StoreFailure):
            self._check_not_symlink(path, "temporary file")
            if path.parent.resolve() == self.root.resolve():
                path.unlink(missing_ok=True)

    # -- retention -------------------------------------------------------

    def purge(self, now: datetime | None = None) -> None:
        """Drop expired entries and enforce the total store cap (oldest first)."""
        now = now or _utcnow()
        with self._lock:
            self.ensure_root()
            entries = self._read_manifest()
            changed = False
            # Orphan temp files from a crashed process are always ours.
            for orphan in self.root.glob(f"{TEMP_PREFIX}*"):
                if orphan.is_symlink():
                    continue
                with contextlib.suppress(OSError):
                    orphan.unlink()
            for attachment_id, entry in list(entries.items()):
                expires_at = self._parse_time(entry.get("expires_at"))
                file_path = self._entry_path(entry)
                if expires_at is None or expires_at <= now or not file_path.exists():
                    if expires_at is not None:
                        self._safe_unlink(file_path, entry)
                    del entries[attachment_id]
                    changed = True
            total = sum(int(entry.get("size_bytes") or 0) for entry in entries.values())
            if total > self.max_bytes:
                ordered = sorted(
                    entries.items(),
                    key=lambda item: self._parse_time(item[1].get("saved_at")) or now,
                )
                for attachment_id, entry in ordered:
                    if total <= self.max_bytes:
                        break
                    self._safe_unlink(self._entry_path(entry), entry)
                    total -= int(entry.get("size_bytes") or 0)
                    del entries[attachment_id]
                    changed = True
            if changed:
                self._write_manifest(entries)

    def _safe_unlink(self, path: Path, entry: dict[str, Any]) -> None:
        """Delete a manifest-tracked file only, and only inside the store."""
        stored_name = str(entry.get("stored_name") or "")
        if (
            not stored_name
            or "/" in stored_name
            or "\\" in stored_name
            or stored_name.startswith(".")
        ):
            return
        candidate = self.root / stored_name
        try:
            if candidate.is_symlink():
                candidate.unlink()
                return
            resolved_root = self.root.resolve()
            resolved = candidate.resolve(strict=False)
            if resolved_root not in resolved.parents:
                return
            if resolved.is_file():
                resolved.unlink()
        except OSError:
            return

    @staticmethod
    def _parse_time(value: Any) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    def _entry_path(self, entry: dict[str, Any]) -> Path:
        stored_name = str(entry.get("stored_name") or "")
        candidate = self.root / stored_name
        try:
            self._check_not_symlink(candidate, "stored attachment")
        except StoreFailure:
            return Path(os.devnull)  # never resolves inside the root
        return candidate

    # -- save ------------------------------------------------------------

    def _read_temp_bounded(
        self,
        temp: Path,
        *,
        declared_size: int | None,
        max_file_bytes: int,
    ) -> bytes:
        """Read at most ``max_file_bytes + 1`` bytes from an opened regular file.

        The open uses ``O_NOFOLLOW``/``O_NONBLOCK`` so symlinks and FIFOs are
        rejected without following or blocking; ``fstat`` on the same fd rejects
        non-regular files and oversized files before any payload is read. The
        bounded read catches a file that grows after the ``fstat``.
        """
        flags = (
            os.O_RDWR
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            fd = os.open(temp, flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise StoreFailure(
                    "E_STORE_UNSAFE", "refusing symlink at temporary file"
                ) from exc
            raise StoreFailure(
                "E_ATTACHMENT_CORRUPT", "downloaded temp file is unreadable"
            ) from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise StoreFailure(
                    "E_STORE_UNSAFE", "temporary file is not a regular file"
                )
            stat_size = int(info.st_size)
            if declared_size is not None and stat_size != int(declared_size):
                raise StoreFailure(
                    "E_ATTACHMENT_CORRUPT",
                    f"downloaded size {stat_size} does not match declared size "
                    f"{declared_size}",
                )
            if stat_size > max_file_bytes:
                raise StoreFailure(
                    "E_ATTACHMENT_TOO_LARGE",
                    f"attachment is {stat_size} bytes; cap is {max_file_bytes} bytes",
                )
            limit = int(max_file_bytes) + 1
            chunks: list[bytes] = []
            total = 0
            while total < limit:
                try:
                    chunk = os.read(fd, limit - total)
                except OSError as exc:
                    raise StoreFailure(
                        "E_ATTACHMENT_CORRUPT", "downloaded temp file is unreadable"
                    ) from exc
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            data = b"".join(chunks)
            if len(data) > max_file_bytes:
                raise StoreFailure(
                    "E_ATTACHMENT_TOO_LARGE",
                    f"attachment exceeds the cap of {max_file_bytes} bytes",
                )
            if declared_size is not None and len(data) != int(declared_size):
                raise StoreFailure(
                    "E_ATTACHMENT_CORRUPT",
                    f"downloaded size {len(data)} does not match declared size "
                    f"{declared_size}",
                )
            with contextlib.suppress(OSError):
                os.fsync(fd)
            return data
        finally:
            os.close(fd)

    def commit_temp(
        self,
        temp: Path,
        *,
        file_name: str,
        mime: str,
        ext: str,
        chat_id: int,
        message_id: int,
        index: int,
        declared_size: int | None,
        max_file_bytes: int,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Verify, hash and publish a downloaded temp file; clean up on failure."""
        now = now or _utcnow()
        try:
            self.ensure_root()
            self._check_not_symlink(temp, "temporary file")
            data = self._read_temp_bounded(
                temp, declared_size=declared_size, max_file_bytes=max_file_bytes
            )
            digest = sha256_bytes(data)
            with self._lock:
                entries = self._read_manifest()
                existing = entries.get(digest)
                if existing is not None:
                    existing_path = self._entry_path(existing)
                    if (
                        existing_path.is_file()
                        and sha256_bytes(existing_path.read_bytes()) == digest
                    ):
                        existing.update(
                            {
                                "file_name": file_name,
                                "mime": mime,
                                "chat_id": chat_id,
                                "message_id": message_id,
                                "index": index,
                                "expires_at": (now + timedelta(hours=self.ttl_hours)).isoformat(),
                            }
                        )
                        entries[digest] = existing
                        self._write_manifest(entries)
                        return dict(existing)
                    del entries[digest]
                record = self._publish_locked(
                    temp,
                    digest=digest,
                    data=data,
                    file_name=file_name,
                    mime=mime,
                    ext=ext,
                    chat_id=chat_id,
                    message_id=message_id,
                    index=index,
                    now=now,
                    entries=entries,
                )
                self.purge_locked(now)
                return record
        finally:
            self.cleanup_temp(temp)

    def _publish_locked(
        self,
        temp: Path,
        *,
        digest: str,
        data: bytes,
        file_name: str,
        mime: str,
        ext: str,
        chat_id: int,
        message_id: int,
        index: int,
        now: datetime,
        entries: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        # Enforce the store cap before publishing: purge first, and if the store
        # cannot fit this file even after eviction, fail with E_STORE_FULL.
        total = sum(int(entry.get("size_bytes") or 0) for entry in entries.values())
        if total + len(data) > self.max_bytes:
            ordered = sorted(
                entries.items(), key=lambda item: self._parse_time(item[1].get("saved_at")) or now
            )
            for old_id, old_entry in ordered:
                if total + len(data) <= self.max_bytes:
                    break
                self._safe_unlink(self._entry_path(old_entry), old_entry)
                total -= int(old_entry.get("size_bytes") or 0)
                entries.pop(old_id, None)
            if total + len(data) > self.max_bytes:
                raise StoreFailure(
                    "E_STORE_FULL",
                    f"attachment store cap of {self.max_bytes} bytes cannot fit {len(data)} bytes",
                )
        suffix = f".{ext}" if ext else ".bin"
        stored_name = ""
        for attempt in range(8):
            candidate_name = (
                f"{digest[:16]}{suffix}"
                if attempt == 0
                else f"{digest[:16]}-{secrets.token_hex(4)}{suffix}"
            )
            candidate = self.root / candidate_name
            self._check_not_symlink(candidate, "stored attachment")
            try:
                os.link(temp, candidate)
            except FileExistsError:
                # Never overwrite: if the existing file is identical content we
                # can reuse it, otherwise pick a unique name.
                try:
                    if candidate.is_file() and sha256_bytes(candidate.read_bytes()) == digest:
                        stored_name = candidate_name
                        break
                except OSError:
                    pass
                continue
            stored_name = candidate_name
            break
        if not stored_name:
            raise StoreFailure("E_STORE_FULL", "could not allocate a unique store name")
        record = {
            "attachment_id": digest,
            "stored_name": stored_name,
            "sha256": digest,
            "file_name": file_name,
            "mime": mime,
            "size_bytes": len(data),
            "chat_id": chat_id,
            "message_id": message_id,
            "index": index,
            "saved_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=self.ttl_hours)).isoformat(),
        }
        entries[digest] = record
        try:
            self._write_manifest(entries)
        except Exception:
            with contextlib.suppress(OSError):
                (self.root / stored_name).unlink()
            raise
        return dict(record)

    def purge_locked(self, now: datetime) -> None:
        """Enforce TTL/cap while already holding ``self._lock``."""
        entries = self._read_manifest()
        changed = False
        now = now or _utcnow()
        for attachment_id, entry in list(entries.items()):
            expires_at = self._parse_time(entry.get("expires_at"))
            if expires_at is None or expires_at <= now:
                self._safe_unlink(self._entry_path(entry), entry)
                del entries[attachment_id]
                changed = True
        if changed:
            self._write_manifest(entries)

    # -- lookup / read ---------------------------------------------------

    def find(
        self,
        *,
        attachment_id: str | None = None,
        chat_id: int | None = None,
        message_id: int | None = None,
        index: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        now = now or _utcnow()
        self.purge(now)
        with self._lock:
            entries = self._read_manifest()
        if attachment_id:
            entry = entries.get(attachment_id)
            return dict(entry) if entry else None
        matches = [
            entry
            for entry in entries.values()
            if entry.get("chat_id") == chat_id
            and entry.get("message_id") == message_id
            and entry.get("index") == index
        ]
        if not matches:
            return None
        matches.sort(key=lambda entry: str(entry.get("saved_at") or ""))
        return dict(matches[-1])

    def read_verified(self, entry: dict[str, Any], *, now: datetime | None = None) -> bytes:
        """Read the stored original and re-verify size and sha256."""
        now = now or _utcnow()
        expires_at = self._parse_time(entry.get("expires_at"))
        if expires_at is not None and expires_at <= now:
            raise StoreFailure(
                "E_ATTACHMENT_MISSING", "saved attachment has expired; save it again"
            )
        try:
            path = self._inside_root(self.root / str(entry.get("stored_name") or ""))
        except StoreFailure as exc:
            raise StoreFailure("E_STORE_UNSAFE", exc.message) from exc
        if not path.is_file():
            raise StoreFailure(
                "E_ATTACHMENT_MISSING", "saved attachment file is gone; save it again"
            )
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise StoreFailure("E_ATTACHMENT_CORRUPT", "saved attachment is unreadable") from exc
        digest = sha256_bytes(data)
        if digest != entry.get("sha256") or len(data) != int(entry.get("size_bytes") or -1):
            raise StoreFailure(
                "E_ATTACHMENT_CORRUPT",
                "saved attachment no longer matches its manifest sha256/size; save it again",
            )
        return data

    def total_bytes(self) -> int:
        with self._lock:
            entries = self._read_manifest()
        return sum(int(entry.get("size_bytes") or 0) for entry in entries.values())

    def iter_files(self) -> Iterator[Path]:
        if not self.root.is_dir():
            return iter(())
        return (path for path in self.root.iterdir() if path.is_file())
