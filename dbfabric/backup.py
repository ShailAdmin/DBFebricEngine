"""Copies of the app's own settings: made by itself every day and before an update, or downloaded with a password.

A copy is a zip file with the settings database and the key that opens the secrets in it. It holds
no data from the connected databases, only how to reach them, so treat it like a password.
"""

from __future__ import annotations

import base64
import io
import os
import re
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

FOLDER = "backups"
KEEP = {"daily": 7, "update": 5, "restore": 3}
NAME = re.compile(r"(daily|update|restore)-\d{8}-\d{6}\.zip")
MAGIC = b"DBFABRIC BACKUP 1\n"
MOST = 1_000_000_000


class BackupError(Exception):
    """A problem worth showing, in plain words."""


def pack(folder: Path, db: sqlite3.Connection) -> bytes:
    """A copy taken while the app is in use. Sign-ins and waiting emails stay out of it."""
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "copy.sqlite3"
        copy = sqlite3.connect(path, isolation_level=None)
        try:
            db.backup(copy)
            have = {r[0] for r in copy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            copy.execute("DELETE FROM sessions")
            if "links" in have:
                copy.execute("DELETE FROM links")
            if "emails" in have:
                copy.execute("DELETE FROM emails WHERE status='queued'")
            copy.execute("PRAGMA journal_mode=DELETE")
        finally:
            copy.close()
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(path, "dbfabric.sqlite3")
            z.write(folder / "secret.key", "secret.key")
        return out.getvalue()


def keep(folder: Path, db: sqlite3.Connection, why: str) -> str:
    """Save a copy on this server and remove the oldest ones of the same kind."""
    place = folder / FOLDER
    place.mkdir(mode=0o700, exist_ok=True)
    name = f"{why}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.zip"
    fd = os.open(place / (name + ".part"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pack(folder, db))
    os.replace(place / (name + ".part"), place / name)
    for old in sorted(place.glob(f"{why}-*.zip"), reverse=True)[KEEP[why]:]:
        old.unlink(missing_ok=True)
    return name


def listed(folder: Path) -> list[dict]:
    files = [p for p in (folder / FOLDER).glob("*.zip") if NAME.fullmatch(p.name)] if (folder / FOLDER).is_dir() else []
    return [{"name": p.name, "why": p.name.split("-")[0], "at": p.stat().st_mtime, "size": p.stat().st_size} for p in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)]


def read(folder: Path, name: str) -> bytes:
    path = folder / FOLDER / name
    if not NAME.fullmatch(name) or not path.is_file():
        raise BackupError("That backup is no longer on the server.")
    return path.read_bytes()


def _lock(password: str, salt: bytes) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode())))


def seal(data: bytes, password: str) -> bytes:
    if len(password) < 10:
        raise BackupError("Choose a password of at least 10 characters for the file.")
    salt = os.urandom(16)
    return MAGIC + salt + _lock(password, salt).encrypt(data)


def unseal(data: bytes, password: str) -> bytes:
    if not data.startswith(MAGIC):
        raise BackupError("This is not a backup file of DB Fabric.")
    at = len(MAGIC)
    try:
        return _lock(password, data[at:at + 16]).decrypt(data[at + 16:])
    except InvalidToken:
        raise BackupError("The password does not open this file, or the file is damaged.") from None


def unpack(data: bytes, newest: int) -> tuple[bytes, bytes]:
    """The database and its key, checked before anything is replaced."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo("dbfabric.sqlite3").file_size > MOST or z.getinfo("secret.key").file_size > 1000:
                raise BackupError("The backup is larger than expected.")
            raw, key = z.read("dbfabric.sqlite3"), z.read("secret.key")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "check.sqlite3"
            path.write_bytes(raw)
            db = sqlite3.connect(path)
            try:
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupError("The backup is damaged.")
                if db.execute("PRAGMA user_version").fetchone()[0] > newest:
                    raise BackupError("This backup comes from a newer version of the app. Update the app first.")
                if not db.execute("SELECT 1 FROM users").fetchone():
                    raise BackupError("This backup has no accounts in it, so nobody could sign in.")
                for (secret,) in db.execute("SELECT secrets FROM connections"):
                    Fernet(key).decrypt(secret)
            finally:
                db.close()
    except (zipfile.BadZipFile, KeyError, sqlite3.Error, InvalidToken, ValueError):
        raise BackupError("The backup is damaged or incomplete.") from None
    return raw, key
