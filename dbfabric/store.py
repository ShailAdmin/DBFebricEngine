"""The app's own settings, kept in one SQLite file."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS connections (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, engine TEXT NOT NULL, config TEXT NOT NULL,
  secrets BLOB NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, checked REAL, ok INTEGER, message TEXT);
CREATE TABLE IF NOT EXISTS migrations (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  source_id INTEGER NOT NULL REFERENCES connections(id), target_id INTEGER NOT NULL REFERENCES connections(id),
  spec TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, migration_id INTEGER NOT NULL REFERENCES migrations(id) ON DELETE CASCADE,
  status TEXT NOT NULL, created REAL NOT NULL, started REAL, finished REAL, error TEXT, cancel INTEGER NOT NULL DEFAULT 0, tables TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS runs_by_migration ON runs(migration_id, id);
CREATE TABLE IF NOT EXISTS endpoints (id INTEGER PRIMARY KEY, name TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL,
  connection_id INTEGER NOT NULL REFERENCES connections(id), enabled INTEGER NOT NULL, spec TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys (id INTEGER PRIMARY KEY, name TEXT NOT NULL, prefix TEXT NOT NULL, hash TEXT UNIQUE NOT NULL,
  endpoints TEXT, created REAL NOT NULL, last_used REAL);
CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY, endpoint_id INTEGER NOT NULL REFERENCES endpoints(id) ON DELETE CASCADE,
  at REAL NOT NULL, status INTEGER NOT NULL, ms REAL NOT NULL, rows INTEGER, key_name TEXT, client TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS calls_by_endpoint ON calls(endpoint_id, at);
"""
KEEP_CALLS = 20000


def data_dir() -> Path:
    path = Path(os.environ.get("DBFABRIC_DATA", "data")).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


class Store:
    def __init__(self, folder: Path | None = None):
        folder = folder or data_dir()
        old = os.umask(0o077)
        try:
            key_file = folder / "secret.key"
            if not key_file.exists():
                key_file.write_bytes(Fernet.generate_key())
            self.fernet = Fernet(key_file.read_bytes())
            self.db = sqlite3.connect(folder / "dbfabric.sqlite3", check_same_thread=False, isolation_level=None)
        finally:
            os.umask(old)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;" + SCHEMA)

    def all(self, sql: str, *args: Any) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql: str, *args: Any) -> dict | None:
        with self.lock:
            row = self.db.execute(sql, args).fetchone()
            return dict(row) if row else None

    def run(self, sql: str, *args: Any) -> int:
        with self.lock:
            return self.db.execute(sql, args).lastrowid

    # ---- connections ----------------------------------------------------
    def seal(self, secrets: dict) -> bytes:
        return self.fernet.encrypt(json.dumps(secrets).encode())

    def connection(self, cid: int) -> dict | None:
        """A connection with its secrets merged in. Never send this to a browser."""
        row = self.one("SELECT * FROM connections WHERE id = ?", cid)
        if row:
            secrets = json.loads(self.fernet.decrypt(row.pop("secrets")))
            row["secret_values"] = [v for v in secrets.values() if v]
            row["config"] = {**json.loads(row["config"]), **secrets}
        return row

    def log_call(self, endpoint_id: int, status: int, ms: float, rows: int | None, key: str | None, client: str, error: str | None) -> None:
        with self.lock:
            new = self.run("INSERT INTO calls(endpoint_id, at, status, ms, rows, key_name, client, error) VALUES (?,?,?,?,?,?,?,?)",
                           endpoint_id, time.time(), status, ms, rows, key, client, error)
            if new % 500 == 0:
                self.run("DELETE FROM calls WHERE id <= ?", new - KEEP_CALLS)
