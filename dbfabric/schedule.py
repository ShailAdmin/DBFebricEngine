"""Starts migrations at set times, and tries again after a failure."""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
import time
from zoneinfo import ZoneInfo

from . import backup
from .connectors import ConnectorError
from .migrate import Runner
from .store import Store

log = logging.getLogger("dbfabric.schedule")
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MANUAL, SCHEDULE, RETRY = "manual", "schedule", "retry"


def validate(body: dict) -> dict:
    """Check a schedule typed in by a person and return only the parts we know."""
    def number(name: str, low: int, high: int, what: str) -> int:
        v = body.get(name)
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise ConnectorError(f"{what} has to be a whole number from {low} to {high}.")
        return v
    kind = body.get("kind")
    out = {"on": bool(body.get("on")), "kind": kind, "retries": number("retries", 0, 10, "The number of new tries"), "wait": number("wait", 1, 1440, "The minutes before a new try")}
    try:
        ZoneInfo(body.get("zone") or "")
    except Exception:
        raise ConnectorError("Choose a time zone.") from None
    out["zone"] = body["zone"]
    if kind == "interval":
        out["minutes"] = number("minutes", 5, 1440, "The minutes between runs")
    elif kind == "times":
        days, times = body.get("days"), body.get("times")
        if not isinstance(days, list) or not days or any(d not in range(7) for d in days):
            raise ConnectorError("Choose at least one day.")
        if not isinstance(times, list) or not 0 < len(times) <= 24 or any(not isinstance(t, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) for t in times):
            raise ConnectorError("Enter at least one time, such as 02:00.")
        out["days"], out["times"] = sorted(set(days)), sorted(set(times))
    else:
        raise ConnectorError("Choose how often the migration runs.")
    return out


def next_time(s: dict, after: float) -> float | None:
    """The first moment later than `after` at which this schedule is due."""
    if not s["on"]:
        return None
    zone = ZoneInfo(s["zone"])
    local = dt.datetime.fromtimestamp(after, zone)
    if s["kind"] == "interval":  # counted from midnight, so every hour means on the hour
        step, shift = s["minutes"] * 60, local.utcoffset().total_seconds()
        return ((after + shift) // step + 1) * step - shift
    found = []
    for ahead in range(9):
        day = local.date() + dt.timedelta(days=ahead)
        if day.weekday() in s["days"]:
            for t in s["times"]:
                at = dt.datetime.combine(day, dt.time.fromisoformat(t), zone).timestamp()
                if at > after:
                    found.append(at)
        if found:
            return min(found)
    return None


def describe(s: dict) -> str:
    if not s["on"]:
        return "off"
    if s["kind"] == "interval":
        return f"every {s['minutes']} minutes"
    days = "every day" if len(s["days"]) == 7 else ", ".join(DAYS[d] for d in s["days"])
    return f"{days} at {', '.join(s['times'])} ({s['zone']})"


class Scheduler:
    def __init__(self, store: Store, runner: Runner):
        self.store, self.runner = store, runner
        self.wake, self.stopping = threading.Event(), False
        self.thread: threading.Thread | None = None

    def save(self, mid: int, s: dict) -> None:
        self.store.run("UPDATE migrations SET schedule=?, next_run=?, retry_at=NULL WHERE id=?", json.dumps(s), next_time(s, time.time()), mid)
        self.wake.set()

    def tick(self, now: float | None = None) -> None:
        """Start everything that is due. A time missed while the app was off is made up for once."""
        now = now or time.time()
        for m in self.store.all("SELECT * FROM migrations WHERE next_run<=? OR retry_at<=?", now, now):
            full = m["next_run"] is not None and m["next_run"] <= now
            try:
                if full:
                    # Plan the next time first, so that a problem here cannot start the same run over and over.
                    self.store.run("UPDATE migrations SET next_run=? WHERE id=?", next_time(json.loads(m["schedule"]), now), m["id"])
                    self.runner.start(m["id"], "Schedule", origin=SCHEDULE)
                else:
                    self.store.run("UPDATE migrations SET retry_at=NULL WHERE id=?", m["id"])
                    self.runner.start(m["id"], "Schedule", origin=RETRY, attempt=m["retry_attempt"], only=json.loads(m["retry_tables"]))
            except ConnectorError as exc:
                log.info("migration %s was due but not started: %s", m["name"], exc)
            except Exception:
                log.exception("migration %s could not be started", m["name"])

    def run_finished(self, rid: int) -> None:
        """Plan a new try for the tables that failed, if this run came from the schedule."""
        r = self.store.one("SELECT r.*, m.schedule FROM runs r JOIN migrations m ON m.id=r.migration_id WHERE r.id=?", rid)
        if not r or r["origin"] == MANUAL or r["status"] not in ("failed", "partial") or not r["schedule"]:
            return
        s = json.loads(r["schedule"])
        if not s["on"] or r["attempt"] > s["retries"]:
            return
        failed = [t for t in json.loads(r["tables"]) if t["status"] != "done"]
        unsafe = [t["source"] for t in failed if t.get("mode") == "append" and (t.get("unsure") or not t.get("atomic", True) and t["written"])]
        again = [t["source"] for t in failed if t["source"] not in unsafe]
        if unsafe:
            self.store.run("UPDATE runs SET error=? WHERE id=?", f"{r['error'] or ''} Not tried again: {', '.join(unsafe)}, because some rows are already in the target and would be added twice.".strip(), rid)
        if again:
            self.store.run("UPDATE migrations SET retry_at=?, retry_attempt=?, retry_tables=? WHERE id=?", time.time() + s["wait"] * 60, r["attempt"] + 1, json.dumps(again), r["migration_id"])

    def daily_backup(self) -> None:
        last = next((b["at"] for b in backup.listed(self.store.folder) if b["why"] == "daily"), 0)
        if time.time() - last >= 86400 and self.store.one("SELECT id FROM users LIMIT 1"):
            with self.store.lock:
                backup.keep(self.store.folder, self.store.db, "daily")

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, name="schedule", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stopping = True
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)

    def _loop(self) -> None:
        look = 0.0
        while not self.stopping:
            self.wake.clear()
            try:
                self.tick()
            except Exception:
                log.exception("the schedule had a problem")
            try:
                if time.monotonic() >= look:
                    look = time.monotonic() + 600
                    self.daily_backup()
            except Exception:
                log.exception("the daily backup had a problem")
            self.wake.wait(10)
