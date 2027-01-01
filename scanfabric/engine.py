"""Runs scans, and turns what the checks say into findings that live from one scan to the next."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

from . import alerts, apps, inventory, plans, providers, relations, savings
from .checks import ALL, SEVERITIES, WEIGHT, of
from .providers import LIMIT, Failed, Place, Problem
from .store import Store

log = logging.getLogger("scanfabric")
OPEN = "state='open' AND (accepted IS NULL OR accepted_until < :now)"  # findings that count


class Stopped(Exception):
    pass


def key(account: str, region: str, check: str, resource: str) -> str:
    return hashlib.sha256("\n".join((account, region, check, resource)).encode()).hexdigest()[:32]


def examine(place: Place, kind: str) -> dict[str, tuple[int, list, str | None]]:
    """Run every check that fits a place. Returns check -> (how many are fine, what is wrong, why it could not be checked)."""
    out = {}
    for c in of(kind):
        if c.scope not in place.scopes:
            continue
        fine, wrong = 0, {}
        try:
            for row in c.run(place):
                if row.ok:
                    fine += 1
                else:
                    wrong[row.resource] = row
            out[c.id] = fine, list(wrong.values()), None
        except Failed as exc:
            if exc.code != "NotOffered":
                out[c.id] = 0, [], str(exc)
        except Exception as exc:  # a check that breaks must never look like one that passed
            log.exception("check %s broke in %s", c.id, place.region)
            out[c.id] = 0, [], f"This check stopped with an error ({type(exc).__name__}). Please report it."
    return out


def next_time(schedule: dict, after: float | None = None) -> float | None:
    if schedule.get("every") not in ("day", "week"):
        return None
    zone = ZoneInfo(schedule["zone"])
    now = dt.datetime.fromtimestamp(after or time.time(), zone)
    at = now.replace(hour=int(schedule["hour"]), minute=0, second=0, microsecond=0)
    while at <= now or schedule["every"] == "week" and at.weekday() != int(schedule["day"]):
        at = (at + dt.timedelta(days=1)).replace(hour=int(schedule["hour"]))
    return at.timestamp()


class Engine:
    def __init__(self, store: Store):
        self.store = store
        self.jobs = ThreadPoolExecutor(int(os.environ.get("SCANFABRIC_JOBS") or 2), "scan")
        self.threads = int(os.environ.get("SCANFABRIC_THREADS") or 8)
        self.stopping = threading.Event()
        self.cancelled: set[int] = set()
        self.saving = threading.Lock()
        store.run("UPDATE fix_runs SET status='unknown', error='The service was restarted meanwhile. Look in AWS whether the change was made.' WHERE status='running'")
        store.run("UPDATE tag_changes SET status='unknown', error='The service was restarted meanwhile. The next scan shows whether the tags were added.' WHERE status='waiting' AND job_id IN (SELECT id FROM tag_jobs WHERE status='running')")
        store.run("UPDATE tag_jobs SET status='partial', finished=? WHERE status='running'", time.time())
        for s in store.all("SELECT id FROM scans WHERE status IN ('queued','running')"):
            store.run("UPDATE scans SET status='failed', finished=?, error='The service was restarted during this scan. Start it again.' WHERE id=?", time.time(), s["id"])

    def start_clock(self) -> None:
        threading.Thread(target=self._clock, name="clock", daemon=True).start()

    def close(self) -> None:
        self.stopping.set()
        self.jobs.shutdown(wait=False, cancel_futures=True)

    # ---- starting -------------------------------------------------------------
    def start(self, target: dict, actor: str) -> int:
        org = self.store.one("SELECT * FROM orgs WHERE id=?", target["org_id"])
        plans.need_active(org)
        if target["kind"] == "server":
            raise Problem("Servers report by themselves. Run the script on the server again for new results.")
        if target["kind"] == "web" and not target["proven"]:
            raise Problem("Prove first that the site is yours.")
        left = plans.room(self.store, org, LIMIT[target["kind"]], target["id"])
        if left is not None and left < 1:
            raise Problem("Your plan has no room for this one any more. Remove another, or ask for a larger plan.")
        with self.store.lock:
            if self.store.one("SELECT id FROM scans WHERE target_id=? AND status IN ('queued','running')", target["id"]):
                raise Problem("A scan is already running.")
            sid = self.store.run("INSERT INTO scans(org_id, target_id, status, actor, created) VALUES (?,?,'queued',?,?)", target["org_id"], target["id"], actor, time.time())
        self.jobs.submit(self._scan, sid)
        return sid

    def cancel(self, sid: int) -> None:
        self.cancelled.add(sid)
        self.store.run("UPDATE scans SET status='cancelled', finished=? WHERE id=? AND status='queued'", time.time(), sid)

    def _clock(self) -> None:
        while not self.stopping.wait(20):
            try:
                self.tick()
            except Exception:
                log.exception("the clock stumbled")

    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        for t in self.store.all("SELECT * FROM targets WHERE next_run IS NOT NULL AND next_run<=?", now):
            schedule = json.loads(t["schedule"])
            org = self.store.one("SELECT * FROM orgs WHERE id=?", t["org_id"])
            if schedule.get("every") == "day" and not plans.limits(self.store, org).get("daily"):
                schedule = {**schedule, "every": "week", "day": 0}  # the plan got smaller
            self.store.run("UPDATE targets SET next_run=? WHERE id=?", next_time(schedule, now), t["id"])
            try:
                self.start(t, "Schedule")
            except Problem as exc:
                log.info("scheduled scan of target %s left out: %s", t["id"], exc)

    # ---- running ----------------------------------------------------------------
    def _check(self, sid: int) -> None:
        if sid in self.cancelled or self.stopping.is_set():
            raise Stopped()

    def _scan(self, sid: int) -> None:
        store = self.store
        scan = store.one("SELECT * FROM scans WHERE id=? AND status='queued'", sid)
        target = scan and store.one("SELECT * FROM targets WHERE id=?", scan["target_id"])
        if not target:
            return
        store.run("UPDATE scans SET status='running', started=? WHERE id=?", time.time(), sid)
        notes: list[dict] = []
        try:
            self._check(sid)
            org = store.one("SELECT * FROM orgs WHERE id=?", target["org_id"])
            room = plans.room(store, org, LIMIT[target["kind"]], target["id"])
            config = {**json.loads(target["config"]), "token": target["token"]}
            if target["kind"] == "web":
                config["sure"] = bool(config.get("app"))
                if config["sure"]:  # the cloud account proves whose it is, and is asked every time
                    config = apps.prove(store, org, config, org["plan"] == plans.OWN)
            found = providers.module(target["kind"]).places(config, store.unseal(target["secrets"]), org["external_id"], org["plan"] == plans.OWN, room)
            store.run("UPDATE scans SET total=? WHERE id=?", len(found), sid)
            store.run("UPDATE targets SET size=? WHERE id=?", max(1, sum(not a.startswith("organizations/") for a, _, _ in found)), target["id"])
            if not found:
                raise Problem("There is nothing to scan. Press Edit and Test to see which accounts this service can reach.")
            with ThreadPoolExecutor(self.threads, f"scan-{sid}") as pool:
                for account, name, enter in found:
                    self._check(sid)
                    try:
                        self._account(sid, target, account, name, enter(), pool)
                    except Problem as exc:
                        notes.append({"account": account, "name": name, "text": str(exc)})
                    store.run("UPDATE scans SET done=done+1, notes=? WHERE id=?", json.dumps(notes), sid)
            self._forget(target, {a for a, _, _ in found})
            if found and len(notes) == len(found):
                raise Problem(notes[0]["text"])
            self.finish(sid)
        except Stopped:
            store.run("UPDATE scans SET status='cancelled', finished=? WHERE id=?", time.time(), sid)
        except Problem as exc:
            store.run("UPDATE scans SET status='failed', finished=?, error=? WHERE id=?", time.time(), str(exc), sid)
        except Exception as exc:
            log.exception("scan %s failed", sid)
            store.run("UPDATE scans SET status='failed', finished=?, error=? WHERE id=?", time.time(), f"The scan stopped with an error ({type(exc).__name__}). The service log has the details.", sid)
        finally:
            self.cancelled.discard(sid)

    def _account(self, sid: int, target: dict, account: str, name: str, places: list[Place], pool: ThreadPoolExecutor) -> None:
        def one(place: Place):
            self._check(sid)
            try:
                found = examine(place, target["kind"]), savings.examine(place, target["kind"])
                there = inventory.examine(place, target["kind"])
                return place, *found, there, apps.examine(place, target["kind"]), relations.examine(place, target["kind"], there), alerts.examine(place, target["kind"])
            finally:
                if place is not places[0]:
                    place.close()
        jobs = [pool.submit(one, p) for p in places]
        try:
            results = [j.result() for j in jobs]
        finally:
            for j in jobs:
                j.cancel()
        places[0].close()
        self.save(sid, target, account, name, {p.region: got for p, got, *_ in results})
        savings.save(self.store, sid, target, account, name, {p.region: got for p, _, got, *_ in results})
        inventory.save(self.store, sid, target, account, name, {p.region: got for p, _, _, got, *_ in results})
        apps.save(self.store, sid, target, account, name, {p.region: got for p, *_, got, _, _ in results})
        relations.save(self.store, target, account, {p.region: got for p, *_, got, _ in results})
        alerts.save(self.store, sid, target, account, name, {p.region: got for p, *_, got in results})
        looked = [r for _, got, *_ in results for r in got.values()]
        if not any(fine or wrong for fine, wrong, _ in looked):  # otherwise nothing found would look like nothing wrong
            errors = Counter(error for _, _, error in looked if error)
            raise Problem(f"Nothing could be read here. {errors.most_common(1)[0][0]}" if errors else "No check found anything to look at here.")

    # ---- keeping ----------------------------------------------------------------
    def save(self, sid: int, target: dict, account: str, name: str, results: dict[str, dict]) -> None:
        now, tid, org = time.time(), target["id"], target["org_id"]
        with self.store.together():
            db = self.store.db
            if not db.execute("SELECT 1 FROM targets WHERE id=?", (tid,)).fetchone():
                raise Stopped()  # somebody deleted it meanwhile
            for region, checks in results.items():
                for cid, (fine, wrong, error) in checks.items():
                    db.execute("INSERT OR REPLACE INTO results(target_id, org_id, account, account_name, region, check_id, passed, failed, error, scan_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                               (tid, org, account, name, region, cid, fine, len(wrong), error, sid))
                    if error is not None:  # what was found before stays, because nobody looked
                        db.execute("UPDATE findings SET scan_id=? WHERE target_id=? AND account=? AND region=? AND check_id=?", (sid, tid, account, region, cid))
                        continue
                    for row in wrong:
                        k = key(account, region, cid, row.resource)
                        level = SEVERITIES.index(row.severity or ALL[cid].severity)
                        old = db.execute("SELECT id, state FROM findings WHERE target_id=? AND key=?", (tid, k)).fetchone()
                        if old:
                            db.execute("UPDATE findings SET last_seen=?, scan_id=?, detail=?, name=?, account_name=?, severity=?, title=?, fix=?, state='open', fixed=NULL" + (", first_seen=?" if old["state"] != "open" else "") + " WHERE id=?",
                                       (now, sid, row.detail, row.name, name, level, row.title, row.fix, *([now] if old["state"] != "open" else []), old["id"]))
                        else:
                            db.execute("INSERT INTO findings(org_id, target_id, key, account, account_name, region, check_id, severity, resource, name, detail, title, fix, first_seen, last_seen, scan_id, state) "
                                       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open')", (org, tid, k, account, name, region, cid, level, row.resource, row.name, row.detail, row.title, row.fix, now, now, sid))
            # What this scan looked at and did not find any more is fixed. That includes regions that are gone.
            db.execute("UPDATE findings SET state='fixed', fixed=? WHERE target_id=? AND account=? AND state='open' AND scan_id<>?", (now, tid, account, sid))
            db.execute("DELETE FROM results WHERE target_id=? AND account=? AND scan_id<>?", (tid, account, sid))
            db.execute("DELETE FROM findings WHERE target_id=? AND state='fixed' AND fixed<?", (tid, now - 180 * 86400))

    def _forget(self, target: dict, accounts: set[str]) -> None:
        """Drop accounts that are not part of the target any more."""
        for r in self.store.all("SELECT DISTINCT account FROM results WHERE target_id=?", target["id"]):
            if r["account"] not in accounts:
                self.store.run("DELETE FROM results WHERE target_id=? AND account=?", target["id"], r["account"])
                for table in ("findings", "savings", "saving_errors", "resources", "resource_errors", "applications", "application_errors", "resource_links", "link_ends", "link_errors", "alerts", "alert_sources", "fixing"):
                    self.store.run(f"DELETE FROM {table} WHERE target_id=? AND account=?", target["id"], r["account"])

    def finish(self, sid: int) -> None:
        scan = self.store.one("SELECT * FROM scans WHERE id=?", sid)
        self.store.run("UPDATE scans SET status='done', finished=?, summary=? WHERE id=?", time.time(), json.dumps(summary(self.store, scan["org_id"], scan["target_id"])), sid)
        for old in self.store.all("SELECT id FROM scans WHERE target_id=? ORDER BY id DESC LIMIT -1 OFFSET 400", scan["target_id"]):
            self.store.run("DELETE FROM scans WHERE id=?", old["id"])


def narrowed(org: int, target: int | None, account: str = "") -> tuple[str, dict]:
    where, args = "org_id=:org", {"org": org, "now": time.time()}
    if target:
        where, args["target"] = where + " AND target_id=:target", target
    if account:
        where, args["account"] = where + " AND account=:account", account
    return where, args


def summary(store: Store, org: int, target: int | None = None, account: str = "") -> dict:
    """Where somebody stands. Accepted findings count as fine."""
    where, args = narrowed(org, target, account)
    with store.lock:
        levels = {r[0]: r[1] for r in store.db.execute(f"SELECT severity, count(*) FROM findings WHERE {where} AND {OPEN} GROUP BY severity", args)}
        wrong = {r[0]: r[1] for r in store.db.execute(f"SELECT check_id, count(*) FROM findings WHERE {where} AND {OPEN} GROUP BY check_id", args)}
        looked = store.db.execute(f"SELECT check_id, sum(passed) AS p, sum(failed) AS f, sum(error IS NOT NULL) AS e, count(*) AS n FROM results WHERE {where} GROUP BY check_id", args).fetchall()
        accounts = store.db.execute(f"SELECT count(DISTINCT account) FROM results WHERE {where}", args).fetchone()[0]
    points = most = passed = failed = unknown = 0
    for r in looked:
        c, bad, total = ALL.get(r["check_id"]), wrong.get(r["check_id"], 0), r["p"] + r["f"]
        if c is None:
            continue
        if not total and not bad:
            unknown += bool(r["e"])
            continue
        failed, passed = failed + bool(bad), passed + (not bad)
        most += WEIGHT[c.severity]
        points += WEIGHT[c.severity] * (1 - min(1, bad / max(total, bad)))
    return {"score": round(100 * points / most) if most else None, "levels": {s: levels.get(i, 0) for i, s in enumerate(SEVERITIES)}, "passed": passed, "failed": failed, "unknown": unknown, "accounts": accounts}
