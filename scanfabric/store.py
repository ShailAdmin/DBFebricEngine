"""Everything the service remembers, in one SQLite file.

Every table with an org_id belongs to customers. Code that answers a person's request reads those tables with that
person's org_id in the query, always. The SQL stays with what SQLite 3.7 knows, because servers can be that old."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS orgs (id INTEGER PRIMARY KEY, name TEXT NOT NULL, plan TEXT NOT NULL, until REAL, trial INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL,
  created REAL NOT NULL, external_id TEXT NOT NULL, enroll TEXT UNIQUE NOT NULL, extra TEXT NOT NULL DEFAULT '{}', wanted TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, email TEXT UNIQUE NOT NULL COLLATE NOCASE, name TEXT NOT NULL,
  password TEXT NOT NULL, role TEXT NOT NULL, operator INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, last_login REAL);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS links (token TEXT PRIMARY KEY, kind TEXT NOT NULL, email TEXT NOT NULL, data TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS targets (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, kind TEXT NOT NULL, name TEXT NOT NULL, config TEXT NOT NULL,
  secrets BLOB NOT NULL, token TEXT, proven REAL, schedule TEXT NOT NULL DEFAULT '{}', next_run REAL, size INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, created_by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS targets_by_org ON targets(org_id);
CREATE TABLE IF NOT EXISTS scans (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
  status TEXT NOT NULL, actor TEXT NOT NULL, created REAL NOT NULL, started REAL, finished REAL, total INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0,
  error TEXT, notes TEXT NOT NULL DEFAULT '[]', summary TEXT);
CREATE INDEX IF NOT EXISTS scans_by_target ON scans(target_id, id);
CREATE TABLE IF NOT EXISTS results (target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, org_id INTEGER NOT NULL, account TEXT NOT NULL, account_name TEXT NOT NULL,
  region TEXT NOT NULL, check_id TEXT NOT NULL, passed INTEGER NOT NULL, failed INTEGER NOT NULL, error TEXT, scan_id INTEGER NOT NULL, PRIMARY KEY (target_id, account, region, check_id));
CREATE INDEX IF NOT EXISTS results_by_org ON results(org_id);
CREATE TABLE IF NOT EXISTS findings (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
  key TEXT NOT NULL, account TEXT NOT NULL, account_name TEXT NOT NULL, region TEXT NOT NULL, check_id TEXT NOT NULL, severity INTEGER NOT NULL, resource TEXT NOT NULL, name TEXT NOT NULL,
  detail TEXT NOT NULL, title TEXT NOT NULL, fix TEXT NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL, scan_id INTEGER NOT NULL, state TEXT NOT NULL, fixed REAL,
  accepted REAL, accepted_until REAL, accepted_by TEXT, accepted_why TEXT, UNIQUE (target_id, key));
CREATE INDEX IF NOT EXISTS findings_by_org ON findings(org_id, state, severity);
CREATE INDEX IF NOT EXISTS findings_by_check ON findings(target_id, check_id);
CREATE TABLE IF NOT EXISTS savings (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
  key TEXT NOT NULL, account TEXT NOT NULL, account_name TEXT NOT NULL, region TEXT NOT NULL, saver TEXT NOT NULL, resource TEXT NOT NULL, name TEXT NOT NULL, detail TEXT NOT NULL,
  options TEXT NOT NULL, monthly REAL, currency TEXT NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL, scan_id INTEGER NOT NULL, dismissed REAL, dismissed_by TEXT, dismissed_why TEXT, UNIQUE (target_id, key));
CREATE INDEX IF NOT EXISTS savings_by_org ON savings(org_id);
CREATE TABLE IF NOT EXISTS saving_errors (org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, account_name TEXT NOT NULL,
  region TEXT NOT NULL, saver TEXT NOT NULL, error TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS saving_errors_by_target ON saving_errors(target_id);
CREATE TABLE IF NOT EXISTS fixing (target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, org_id INTEGER NOT NULL, actor TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY (target_id, account));
CREATE TABLE IF NOT EXISTS fix_runs (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, at REAL NOT NULL, actor TEXT NOT NULL, client TEXT NOT NULL, account TEXT NOT NULL,
  account_name TEXT NOT NULL, region TEXT NOT NULL, name TEXT NOT NULL, title TEXT NOT NULL, call TEXT NOT NULL, was TEXT NOT NULL, becomes TEXT NOT NULL, undo TEXT NOT NULL, status TEXT NOT NULL, error TEXT);
CREATE INDEX IF NOT EXISTS fix_runs_by_org ON fix_runs(org_id, id);
CREATE TABLE IF NOT EXISTS resources (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, cloud TEXT NOT NULL, account TEXT NOT NULL, account_name TEXT NOT NULL,
  region TEXT NOT NULL, kind TEXT NOT NULL, rid TEXT NOT NULL, name TEXT NOT NULL, tags TEXT NOT NULL, here INTEGER NOT NULL, first_seen REAL NOT NULL, scan_id INTEGER NOT NULL, UNIQUE (target_id, account, rid));
CREATE INDEX IF NOT EXISTS resources_by_org ON resources(org_id, account, rid);
CREATE TABLE IF NOT EXISTS resource_errors (org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, account_name TEXT NOT NULL, region TEXT NOT NULL, kind TEXT NOT NULL, error TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS resource_links (org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL, what TEXT NOT NULL, flow INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS links_by_account ON resource_links(target_id, account);
CREATE TABLE IF NOT EXISTS link_ends (org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, rid TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, region TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ends_by_account ON link_ends(target_id, account);
CREATE TABLE IF NOT EXISTS link_errors (org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, region TEXT NOT NULL, kind TEXT NOT NULL, error TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS applications (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, cloud TEXT NOT NULL, account TEXT NOT NULL, account_name TEXT NOT NULL,
  region TEXT NOT NULL, kind TEXT NOT NULL, rid TEXT NOT NULL, name TEXT NOT NULL, url TEXT NOT NULL, wide INTEGER NOT NULL, note TEXT NOT NULL, names TEXT NOT NULL, first_seen REAL NOT NULL, scan_id INTEGER NOT NULL,
  web_id INTEGER REFERENCES targets(id) ON DELETE SET NULL, UNIQUE (target_id, account, rid, url));
CREATE INDEX IF NOT EXISTS applications_by_org ON applications(org_id);
CREATE TABLE IF NOT EXISTS application_errors (org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, region TEXT NOT NULL, kind TEXT NOT NULL, error TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, account_name TEXT NOT NULL, region TEXT NOT NULL,
  service TEXT NOT NULL, rid TEXT NOT NULL, severity INTEGER NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL, resource TEXT NOT NULL, name TEXT NOT NULL, fix TEXT NOT NULL, link TEXT NOT NULL,
  at REAL, first_seen REAL NOT NULL, scan_id INTEGER NOT NULL, UNIQUE (target_id, account, service, rid));
CREATE INDEX IF NOT EXISTS alerts_by_org ON alerts(org_id, service, title);
CREATE TABLE IF NOT EXISTS alert_sources (org_id INTEGER NOT NULL, target_id INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE, account TEXT NOT NULL, account_name TEXT NOT NULL, region TEXT NOT NULL,
  service TEXT NOT NULL, state TEXT NOT NULL, note TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS alert_sources_by_org ON alert_sources(org_id);
CREATE TABLE IF NOT EXISTS tag_rules (org_id INTEGER PRIMARY KEY REFERENCES orgs(id) ON DELETE CASCADE, rules TEXT NOT NULL, actor TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tag_jobs (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, at REAL NOT NULL, actor TEXT NOT NULL, file TEXT NOT NULL, status TEXT NOT NULL, about TEXT NOT NULL, finished REAL);
CREATE TABLE IF NOT EXISTS tag_changes (id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES tag_jobs(id) ON DELETE CASCADE, target_id INTEGER NOT NULL, cloud TEXT NOT NULL, account TEXT NOT NULL, account_name TEXT NOT NULL, region TEXT NOT NULL,
  kind TEXT NOT NULL, rid TEXT NOT NULL, name TEXT NOT NULL, tags TEXT NOT NULL, status TEXT NOT NULL, error TEXT);
CREATE INDEX IF NOT EXISTS tag_changes_by_job ON tag_changes(job_id, status);
CREATE TABLE IF NOT EXISTS reviews (org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, control TEXT NOT NULL, met INTEGER NOT NULL, note TEXT NOT NULL, actor TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY (org_id, control));
CREATE TABLE IF NOT EXISTS payments (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, at REAL NOT NULL, amount REAL NOT NULL, currency TEXT NOT NULL,
  reference TEXT NOT NULL, plan TEXT NOT NULL, until REAL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, org_id INTEGER, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, client TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_by_org ON audit(org_id, id);
"""
KEEP_AUDIT = 200_000


def data_dir() -> Path:
    folder = Path(os.environ.get("SCANFABRIC_DATA", "data-scanfabric"))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


class Store:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or data_dir()
        old = os.umask(0o077)
        try:
            key = self.folder / "secret.key"
            if not key.exists():
                key.write_bytes(Fernet.generate_key())
            self.db = sqlite3.connect(self.folder / "scanfabric.sqlite3", check_same_thread=False, isolation_level=None)
        finally:
            os.umask(old)
        self.fernet = Fernet(key.read_bytes())
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;" + SCHEMA)
        # Columns that came later. They are empty until the next scan.
        for table, columns in (("resources", {"used_state": "TEXT", "used_at": "REAL", "used_note": "TEXT", "created": "REAL", "size": "REAL", "size_note": "TEXT", "act_at": "REAL", "act_note": "TEXT"}), ("applications", {"since": "REAL", "since_note": "TEXT"})):
            there = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
            for column, kind in columns.items():
                if column not in there:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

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

    @contextmanager
    def together(self):
        """All or nothing."""
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def seal(self, value: dict) -> bytes:
        return self.fernet.encrypt(json.dumps(value).encode())

    def unseal(self, value: bytes) -> dict:
        return json.loads(self.fernet.decrypt(value))

    def setting(self, name: str) -> dict | None:
        row = self.one("SELECT value FROM settings WHERE name=?", name)
        return self.unseal(row["value"]) if row else None

    def save_setting(self, name: str, value: dict) -> None:
        self.run("INSERT OR REPLACE INTO settings(name, value) VALUES (?,?)", name, self.seal(value))

    def record(self, org: int | None, actor: str, action: str, target: str = "", client: str = "") -> None:
        new = self.run("INSERT INTO audit(org_id, at, actor, action, target, client) VALUES (?,?,?,?,?,?)", org, time.time(), actor[:200], action, target[:300], client)
        if new % 500 == 0:
            self.run("DELETE FROM audit WHERE id <= ?", new - KEEP_AUDIT)
