"""Encrypted storage for documents and confirmed values.

The database is encrypted with a random key. Windows protects that key for this user account, so
the files are unreadable elsewhere. Each document also has its own content key, and deleting a
document destroys that key first. The tables say "policy" because the first version saved nothing
else. Chats and bills are never written here.
"""

import base64
import contextlib
import ctypes
import json
import os
import secrets
import sys
import time
import uuid
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlcipher3 import dbapi2

SCHEMA = """
CREATE TABLE IF NOT EXISTS policy (
    id TEXT PRIMARY KEY,
    created REAL NOT NULL,
    key BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS content (
    policy TEXT NOT NULL REFERENCES policy(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    data BLOB NOT NULL,
    PRIMARY KEY (policy, name)
);
"""


# The package builds this module in C and ships no types for it.
sqlcipher: Any = dbapi2
LOCK_SECONDS = 10  # how long to wait for another window of the app

DAMAGED = "The file with your saved documents is damaged and cannot be opened."
IN_USE = "Your saved documents are in use by another window. Close it and try again."
NOT_SAVED = "This could not be saved. Check that the disk has room, then try again."
ONE_DAMAGED = "This saved document is damaged. Please add the file again."


class VaultError(Exception):
    """Stored data cannot be opened. The message is written for the person."""


@dataclass(frozen=True, slots=True)
class Saved:
    id: str
    created: float


class Vault:
    def __init__(self, folder: Path) -> None:
        self._path = folder / "policies.db"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self._key = _database_key(folder / "key.bin", new=not self._path.exists())
        except OSError as error:
            raise VaultError(
                "The folder for your saved documents cannot be used. Check that the disk has room."
            ) from error
        with self._open() as db:
            db.executescript(SCHEMA)

    @contextlib.contextmanager
    def _open(self) -> Iterator[Any]:
        """The open database. All changes made inside count together, or none of them does."""
        try:
            connection = sqlcipher.connect(str(self._path), timeout=LOCK_SECONDS)
            with contextlib.closing(connection) as db:
                db.execute(f"PRAGMA key = \"x'{self._key.hex()}'\"")
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("PRAGMA secure_delete = ON")
                with db:
                    yield db
        except sqlcipher.DatabaseError as error:
            raise VaultError(_in_words(error)) from error

    def add(self, content: dict[str, bytes], policy: str = "") -> str:
        policy = policy or uuid.uuid4().hex
        key = AESGCM.generate_key(256)
        with self._open() as db:
            db.execute("INSERT INTO policy VALUES (?, ?, ?)", (policy, time.time(), key))
            for name, data in content.items():
                self._write(db, policy, key, name, data)
        return policy

    def put(self, policy: str, name: str, data: bytes) -> None:
        with self._open() as db:
            self._write(db, policy, self._content_key(db, policy), name, data)

    def get(self, policy: str, name: str) -> bytes | None:
        with self._open() as db:
            key = self._content_key(db, policy)
            row = db.execute(
                "SELECT data FROM content WHERE policy = ? AND name = ?", (policy, name)
            ).fetchone()
        if row is None:
            return None
        sealed = bytes(row[0])
        try:
            plain = AESGCM(key).decrypt(sealed[:12], sealed[12:], f"{policy}/{name}".encode())
            return zlib.decompress(plain)
        except (InvalidTag, ValueError, zlib.error) as error:
            raise VaultError(ONE_DAMAGED) from error

    def put_json(self, policy: str, name: str, value: Any) -> None:
        self.put(policy, name, json.dumps(value, ensure_ascii=False).encode())

    def get_json(self, policy: str, name: str) -> Any:
        data = self.get(policy, name)
        return None if data is None else json.loads(data)

    def saved(self) -> list[Saved]:
        with self._open() as db:
            rows = db.execute("SELECT id, created FROM policy ORDER BY created DESC").fetchall()
        return [Saved(*row) for row in rows]

    def delete(self, policy: str) -> None:
        with self._open() as db:
            db.execute("UPDATE policy SET key = zeroblob(32) WHERE id = ?", (policy,))
            db.execute("DELETE FROM policy WHERE id = ?", (policy,))
        # This only makes the file smaller. Without room for it, the document is gone all the same.
        with contextlib.suppress(VaultError), self._open() as db:
            db.execute("VACUUM")

    @staticmethod
    def _content_key(db: Any, policy: str) -> bytes:
        row = db.execute("SELECT key FROM policy WHERE id = ?", (policy,)).fetchone()
        if row is None:
            raise VaultError("This document is no longer saved.")
        return bytes(row[0])

    @staticmethod
    def _write(db: Any, policy: str, key: bytes, name: str, data: bytes) -> None:
        nonce = secrets.token_bytes(12)
        sealed = AESGCM(key).encrypt(nonce, zlib.compress(data, 6), f"{policy}/{name}".encode())
        db.execute(
            "INSERT OR REPLACE INTO content VALUES (?, ?, ?)", (policy, name, nonce + sealed)
        )


def _in_words(error: Exception) -> str:
    """What the person can do about a failed database. SQLite tells its faults apart by name."""
    name = getattr(error, "sqlite_errorname", "")
    if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
        return IN_USE
    return DAMAGED if name.startswith(("SQLITE_CORRUPT", "SQLITE_NOTADB")) else NOT_SAVED


def _database_key(path: Path, new: bool) -> bytes:
    if path.exists():
        try:
            sealed = base64.b64decode(path.read_bytes(), validate=True)
        except ValueError as error:
            raise VaultError(DAMAGED) from error
        return _windows_protection(sealed, protect=False)
    if not new:
        raise VaultError("The key for your saved documents is missing. They cannot be opened.")
    key = secrets.token_bytes(32)
    part = path.with_suffix(".part")
    with part.open("wb") as out:
        out.write(base64.b64encode(_windows_protection(key, protect=True)))
        out.flush()
        os.fsync(out.fileno())  # a power cut must not leave documents behind without their key
    part.replace(path)
    return key


class _Blob(ctypes.Structure):
    _fields_ = (("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char)))


def _windows_protection(data: bytes, protect: bool) -> bytes:
    """Encrypt or decrypt with the Windows account (DPAPI)."""
    if sys.platform != "win32":
        raise VaultError("Saved documents need Windows.")
    source = _Blob(len(data), ctypes.create_string_buffer(data, len(data)))
    result = _Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    call = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not call(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(result)):
        raise VaultError("Your saved documents cannot be opened with this Windows account.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(result.data, ctypes.c_void_p))
