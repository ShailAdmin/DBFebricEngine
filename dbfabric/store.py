"""The app's own settings, kept in one SQLite file."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from . import backup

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
KEEP_AUDIT = 200000

# Changes made after the first release, applied once each, in order. Never edit an
# entry that has shipped: installed copies have already run it. SQLite comes from the
# server, so use only what version 3.34 knows (no outer columns in ORDER BY, no HAVING without GROUP BY).
UPGRADES = [
    """
    ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'reader';
    ALTER TABLE users ADD COLUMN source TEXT NOT NULL DEFAULT 'local';
    ALTER TABLE users ADD COLUMN external_id TEXT;
    ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE users ADD COLUMN must_change INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE users ADD COLUMN last_login REAL;
    UPDATE users SET role = 'admin';
    CREATE UNIQUE INDEX users_external ON users(source, external_id) WHERE external_id IS NOT NULL;
    CREATE TABLE settings (name TEXT PRIMARY KEY, value BLOB NOT NULL);
    """,
    """
    ALTER TABLE runs ADD COLUMN actor TEXT;
    CREATE TABLE emails (id INTEGER PRIMARY KEY, created REAL NOT NULL, event TEXT NOT NULL, recipient TEXT NOT NULL, subject TEXT NOT NULL,
      text TEXT NOT NULL, page TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL, sent REAL, error TEXT);
    CREATE INDEX emails_waiting ON emails(status, next_try);
    """,
    """
    ALTER TABLE migrations ADD COLUMN schedule TEXT;
    ALTER TABLE migrations ADD COLUMN next_run REAL;
    ALTER TABLE migrations ADD COLUMN retry_at REAL;
    ALTER TABLE migrations ADD COLUMN retry_attempt INTEGER;
    ALTER TABLE migrations ADD COLUMN retry_tables TEXT;
    ALTER TABLE runs ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual';
    ALTER TABLE runs ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1;
    CREATE TABLE marks (migration_id INTEGER NOT NULL REFERENCES migrations(id) ON DELETE CASCADE, source TEXT NOT NULL, signature TEXT NOT NULL,
      value TEXT, updated REAL NOT NULL, PRIMARY KEY (migration_id, source));
    CREATE TABLE audit (id INTEGER PRIMARY KEY, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL, client TEXT NOT NULL);
    """,
    """
    ALTER TABLE api_keys ADD COLUMN expires REAL;
    ALTER TABLE api_keys ADD COLUMN per_minute INTEGER;
    """,
    # Who made what. Older items are matched to the audit log, or to the only account there is.
    """
    ALTER TABLE users ADD COLUMN full_name TEXT NOT NULL DEFAULT '';
    ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT '';
    ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT '';
    ALTER TABLE users ADD COLUMN job_title TEXT NOT NULL DEFAULT '';
    ALTER TABLE users ADD COLUMN department TEXT NOT NULL DEFAULT '';
    ALTER TABLE users ADD COLUMN employee_id TEXT NOT NULL DEFAULT '';
    ALTER TABLE connections ADD COLUMN created_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
    ALTER TABLE migrations ADD COLUMN created_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
    ALTER TABLE endpoints ADD COLUMN created_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
    ALTER TABLE api_keys ADD COLUMN created_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
    ALTER TABLE runs ADD COLUMN actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL;
    CREATE INDEX runs_by_actor ON runs(actor_id);
    UPDATE connections SET created_by = coalesce(
      (SELECT u.id FROM audit a JOIN users u ON u.username=a.actor AND u.created<=a.at WHERE a.action='Database connection added' AND a.at>=connections.created AND a.at<connections.created+2 ORDER BY a.id LIMIT 1),
      (SELECT id FROM users WHERE (SELECT count(*) FROM users)=1));
    UPDATE migrations SET created_by = coalesce(
      (SELECT u.id FROM audit a JOIN users u ON u.username=a.actor AND u.created<=a.at WHERE a.action='Migration created' AND a.at>=migrations.created AND a.at<migrations.created+2 ORDER BY a.id LIMIT 1),
      (SELECT id FROM users WHERE (SELECT count(*) FROM users)=1));
    UPDATE endpoints SET created_by = coalesce(
      (SELECT u.id FROM audit a JOIN users u ON u.username=a.actor AND u.created<=a.at WHERE a.action='API endpoint created' AND a.at>=endpoints.created AND a.at<endpoints.created+2 ORDER BY a.id LIMIT 1),
      (SELECT id FROM users WHERE (SELECT count(*) FROM users)=1));
    UPDATE api_keys SET created_by = coalesce(
      (SELECT u.id FROM audit a JOIN users u ON u.username=a.actor AND u.created<=a.at WHERE a.action='API key created' AND a.at>=api_keys.created AND a.at<api_keys.created+2 ORDER BY a.id LIMIT 1),
      (SELECT id FROM users WHERE (SELECT count(*) FROM users)=1));
    UPDATE runs SET actor_id = coalesce((SELECT id FROM users u WHERE u.username=runs.actor AND u.created<=runs.created),
      (SELECT id FROM users WHERE runs.actor IS NULL AND (SELECT count(*) FROM users)=1)) WHERE origin='manual';
    """,
    # Totals for each quarter of an hour (time zones can differ by half an hour), because single calls are only kept for a while.
    """
    CREATE TABLE call_slots (slot INTEGER NOT NULL, endpoint_id INTEGER NOT NULL REFERENCES endpoints(id) ON DELETE CASCADE,
      calls INTEGER NOT NULL, errors INTEGER NOT NULL, PRIMARY KEY (slot, endpoint_id));
    INSERT INTO call_slots(slot, endpoint_id, calls, errors) SELECT CAST(at/900 AS INTEGER), endpoint_id, count(*), sum(status>=500) FROM calls GROUP BY 1, 2;
    CREATE INDEX calls_by_time ON calls(at);
    CREATE INDEX runs_by_time ON runs(created);
    """,
    """
    ALTER TABLE api_keys ADD COLUMN writes INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE syncs (migration_id INTEGER PRIMARY KEY REFERENCES migrations(id) ON DELETE CASCADE, running INTEGER NOT NULL, settings TEXT NOT NULL, actor TEXT,
      started REAL NOT NULL, last_ok REAL, last_change REAL, written INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0, error TEXT);
    """,
    # Links in emails that let one person choose a password, once.
    """
    CREATE TABLE links (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
    """,
]


def data_dir() -> Path:
    path = Path(os.environ.get("DBFABRIC_DATA", "data")).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


class Store:
    def __init__(self, folder: Path | None = None):
        self.host: Any = None  # in the hosted service: the organisation this belongs to (see cloud.py)
        self.folder = folder = folder or data_dir()
        old = os.umask(0o077)
        try:
            if not (folder / "secret.key").exists():
                (folder / "secret.key").write_bytes(Fernet.generate_key())
            self.db = sqlite3.connect(folder / "dbfabric.sqlite3", check_same_thread=False, isolation_level=None)
        finally:
            os.umask(old)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        old_version = self.db.execute("PRAGMA user_version").fetchone()[0]
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;" + SCHEMA)
        if old_version < len(UPGRADES) and self.db.execute("SELECT 1 FROM users").fetchone():
            backup.keep(folder, self.db, "update")
        self._upgrade()
        self._use_key()

    def _use_key(self) -> None:
        """Load the key. If the app stopped in the middle of a restore, find out which of the two keys fits."""
        file, fresh = self.folder / "secret.key", self.folder / "secret.key.new"
        if fresh.exists():
            row = self.one("SELECT secrets AS s FROM connections UNION ALL SELECT value FROM settings LIMIT 1")
            try:
                if row:
                    Fernet(fresh.read_bytes()).decrypt(row["s"])
                os.replace(fresh, file)
            except InvalidToken:
                fresh.unlink()
        self.fernet = Fernet(file.read_bytes())
        self.mask_key = hashlib.sha256(b"scramble values" + file.read_bytes()).digest()

    def restore(self, data: bytes) -> None:
        """Put a backup in place of everything here. A copy of what was here is kept."""
        raw, key = backup.unpack(data, len(UPGRADES))
        with self.lock:
            backup.keep(self.folder, self.db, "restore")
            fd = os.open(self.folder / "secret.key.new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
            path = self.folder / "restore.sqlite3"
            old = os.umask(0o077)
            try:
                path.write_bytes(raw)
                source = sqlite3.connect(path)
                try:
                    source.backup(self.db)
                finally:
                    source.close()
            finally:
                os.umask(old)
                path.unlink(missing_ok=True)
            self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;" + SCHEMA)
            self._upgrade()
            self._use_key()
            self.run("DELETE FROM sessions")
            self.run("UPDATE runs SET status='failed', finished=created, error='The app was restored from a backup that was made during this run.' WHERE status IN ('queued','running')")

    def _upgrade(self) -> None:
        for number, script in enumerate(UPGRADES, 1):
            if self.db.execute("PRAGMA user_version").fetchone()[0] < number:
                self.db.executescript(f"BEGIN IMMEDIATE; {script} PRAGMA user_version = {number}; COMMIT;")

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

    def setting(self, name: str) -> dict | None:
        """A stored setting. Settings are encrypted, because some hold secrets."""
        row = self.one("SELECT value FROM settings WHERE name=?", name)
        return json.loads(self.fernet.decrypt(row["value"])) if row else None

    def save_setting(self, name: str, value: dict) -> None:
        self.run("INSERT INTO settings(name, value) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", name, self.seal(value))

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

    def record(self, actor: str, action: str, target: str = "", detail: str = "", client: str = "") -> None:
        """Add a line to the audit log. Nothing in the app can change or remove one."""
        with self.lock:
            new = self.run("INSERT INTO audit(at, actor, action, target, detail, client) VALUES (?,?,?,?,?,?)", time.time(), actor[:200], action, target[:300], detail[:500], client)
            if new % 500 == 0:
                self.run("DELETE FROM audit WHERE id <= ?", new - KEEP_AUDIT)

    def log_call(self, endpoint_id: int, status: int, ms: float, rows: int | None, key: str | None, client: str, error: str | None) -> None:
        with self.lock:
            new = self.run("INSERT INTO calls(endpoint_id, at, status, ms, rows, key_name, client, error) VALUES (?,?,?,?,?,?,?,?)",
                           endpoint_id, time.time(), status, ms, rows, key, client, error)
            self.run("INSERT INTO call_slots(slot, endpoint_id, calls, errors) VALUES (?,?,1,?) ON CONFLICT(slot, endpoint_id) DO UPDATE SET calls=calls+1, errors=errors+excluded.errors",
                     int(time.time() // 900), endpoint_id, int(status >= 500))
            if new % 500 == 0:
                self.run("DELETE FROM calls WHERE id <= ?", new - KEEP_CALLS)
                self.run("DELETE FROM call_slots WHERE slot < ?", int(time.time() // 900) - 96 * 400)
