"""Keeps a target close behind its source: a migration that goes round every few seconds.

Each round reads the rows above the last mark (see changes.py), compares them with what the
round before wrote, and writes only the ones that differ. A table without a column that shows
what changed is read whole and compared with the rows seen last time. Rows deleted in the
source leave no trace in a query, so they are found by comparing keys, less often.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from typing import Any

from . import changes
from . import types as T
from .connectors import Connector, ConnectorError, TableRef, explain
from .connectors.sql import _key
from .migrate import BATCH, Cancelled, Plan, Runner, build_plans, group_plans, weight
from .store import Store

log = logging.getLogger("dbfabric.sync")
MOST_SYNCS = 20           # each one holds a thread and two connections
MOST_WHOLE = 500_000      # rows of a table that has to be compared as a whole
MOST_KEYS = 2_000_000     # rows of a table whose deleted rows are looked for
HEAVY = threading.BoundedSemaphore(4)  # hosted service: rounds that read whole tables, for all organisations together
REPORT_AFTER = 3          # rounds in a row that fail before anyone is told
SAFE_KEYS = {"integer", "string", "text", "uuid", "date", "boolean", "decimal"}  # come back from every database exactly as written


def validate(body: dict) -> dict:
    def number(name: str, low: int, high: int, what: str) -> int:
        v = body.get(name)
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise ConnectorError(f"{what} has to be a whole number from {low} to {high}.")
        return v
    deletes = bool(body.get("deletes"))
    return {"seconds": number("seconds", 1, 3600, "The seconds between rounds"), "deletes": deletes, "sweep": number("sweep", 1, 1440, "The minutes between checks for deleted rows") if deletes else 5}


def check(plans: list[Plan], deletes: bool) -> None:
    """Refuse what cannot be kept in step."""
    for p in plans:
        if p.problems:
            raise ConnectorError(f"{p.source}: {' '.join(p.problems)}")
        if p.mode != "upsert":
            raise ConnectorError(f"{p.source} has to be set to “Update or add”, because rows are written again whenever they change. Change it in the mapping.")
        if deletes:
            odd = [c.name for c in p.ref.columns if c.name in p.keys and c.type["kind"] not in SAFE_KEYS]
            if odd:
                raise ConnectorError(f"Deleted rows of {p.source} cannot be followed, because its key {odd[0]} may be stored less exactly in the target. Turn that option off.")


def _digest(values: Any) -> bytes:
    return hashlib.blake2b(repr(values).encode("utf-8", "surrogatepass"), digest_size=12).digest()


class Watch:
    """One live sync and what it remembers between rounds."""

    def __init__(self, row: dict, totals: dict):
        self.row, self.stop = row, threading.Event()
        self.settings = json.loads(totals["settings"])
        self.state = {"state": "starting", "last_ok": totals["last_ok"], "last_change": totals["last_change"], "written": totals["written"], "deleted": totals["deleted"],
                      "failures": 0, "error": None, "took": None, "tables": {}}
        self.seen: dict[int, dict[bytes, bytes]] = {}
        self.swept = self.saved = 0.0
        self.thread: threading.Thread | None = None

    def check(self) -> None:
        if self.stop.is_set():
            raise Cancelled


class Syncer:
    def __init__(self, store: Store, runner: Runner, report: Callable[[int, bool, str], None]):
        """`report` is told once when a sync keeps failing, and once when it works again."""
        self.store, self.runner, self.pool, self.report = store, runner, runner.pool, report
        self.watches: dict[int, Watch] = {}
        self.lock = threading.RLock()
        self.heavy = threading.Lock()  # hosted service: only one round of an organisation reads whole tables at a time

    # ---- turning on and off ----------------------------------------------
    def start(self, mid: int, settings: dict, actor: str) -> None:
        with self.lock, self.runner.lock:
            if self.store.host and (full := self.store.host.full("syncs", len(self.watches))):
                raise ConnectorError(full)
            row = self.store.one("SELECT * FROM migrations WHERE id=?", mid)
            if self.store.one("SELECT id FROM runs WHERE migration_id=? AND status IN ('queued','running')", mid):
                raise ConnectorError("This migration is running. Wait until it ends.")
            if row["schedule"] and json.loads(row["schedule"])["on"]:
                raise ConnectorError("Turn off the schedule first. A live sync takes its place.")
            if mid in self.watches:
                raise ConnectorError("The live sync is already on.")
            if len(self.watches) >= MOST_SYNCS:
                raise ConnectorError(f"At most {MOST_SYNCS} live syncs can be on at the same time.")
            self.store.run("INSERT INTO syncs(migration_id, running, settings, actor, started) VALUES (?,1,?,?,?) ON CONFLICT(migration_id) DO UPDATE SET "
                           "running=1, settings=excluded.settings, actor=excluded.actor, started=excluded.started, written=0, deleted=0, last_ok=NULL, last_change=NULL, error=NULL",
                           mid, json.dumps(settings), actor, time.time())
            self.store.run("UPDATE migrations SET retry_at=NULL WHERE id=?", mid)
            self._launch(mid)

    def _launch(self, mid: int) -> None:
        row, totals = self.store.one("SELECT * FROM migrations WHERE id=?", mid), self.store.one("SELECT * FROM syncs WHERE migration_id=?", mid)
        w = self.watches[mid] = Watch(row, totals)
        w.thread = threading.Thread(target=self._work, args=(w,), name=f"sync-{mid}", daemon=True)
        w.thread.start()

    def turn_off(self, mid: int) -> None:
        self.store.run("UPDATE syncs SET running=0 WHERE migration_id=?", mid)
        self._halt([mid])

    def resume(self) -> None:
        """Go on with the syncs that were on when the app stopped."""
        self.fit()
        with self.lock:
            for r in self.store.all("SELECT migration_id FROM syncs WHERE running=1"):
                if r["migration_id"] not in self.watches:
                    self._launch(r["migration_id"])

    def fit(self) -> None:
        """Turn off the newest syncs when the plan allows fewer than are on."""
        most = self.store.host.limits.get("syncs") if self.store.host else None
        for r in self.store.all("SELECT s.migration_id AS id, m.name FROM syncs s JOIN migrations m ON m.id=s.migration_id WHERE s.running=1 ORDER BY s.started")[most:] if most is not None else []:
            self.turn_off(r["id"])
            self.store.record("Plan", "Live sync turned off", r["name"], f"The plan includes {most} live syncs")

    def pause(self) -> None:
        self._halt(list(self.watches))

    def _halt(self, mids: list[int]) -> None:
        with self.lock:
            gone = [w for m in mids if (w := self.watches.pop(m, None))]
        for w in gone:
            w.stop.set()
        for w in gone:
            w.thread.join(timeout=30)

    def shown(self, mid: int) -> dict | None:
        saved = self.store.one("SELECT * FROM syncs WHERE migration_id=?", mid)
        if not saved:
            return None
        out = {"on": bool(saved["running"]), **json.loads(saved["settings"]), "actor": saved["actor"], "started": saved["started"], "written": saved["written"], "deleted": saved["deleted"],
               "last_ok": saved["last_ok"], "last_change": saved["last_change"], "error": saved["error"], "state": "off", "failures": 0, "took": None, "tables": {}}
        w = self.watches.get(mid)
        if w and saved["running"]:
            out |= {**w.state, "tables": {k: dict(v) for k, v in dict(w.state["tables"]).items()}}
        return out

    # ---- the work --------------------------------------------------------
    def _work(self, w: Watch) -> None:
        mid, seconds, reported = w.row["id"], w.settings["seconds"], False
        source = target = None
        plans: list[Plan] = []
        secrets: list[str] = []
        versions: list = []

        def let_go() -> None:
            nonlocal source, target
            for c in (source, target):
                try:
                    if c is not None:
                        c.close()
                except Exception:
                    log.debug("closing a connector failed", exc_info=True)
            source = target = None
        while not w.stop.is_set():
            begun = time.monotonic()
            try:
                rows = [self.store.connection(c) or {} for c in (w.row["source_id"], w.row["target_id"])]
                if versions != [r.get("updated") for r in rows]:  # someone changed a password or an address
                    let_go()
                if source is None:
                    versions, secrets = [r.get("updated") for r in rows], [s for r in rows for s in r.get("secret_values", [])]
                    source, target = self.pool.job(w.row["source_id"]), self.pool.job(w.row["target_id"])
                    plans = self._prepare(w, source, target)
                heavy = self._is_heavy(w, source, plans)
                with self._turn(w, heavy):
                    begun = time.monotonic()
                    self._round(w, source, target, plans)
                took = time.monotonic() - begun
                w.state.update(state="watching", last_ok=time.time(), took=round(took, 2), failures=0, error=None)
                if reported:
                    reported = False
                    self._tell(mid, True, "")
                # Leave the source room for its own work, and on a shared server the other customers too
                pause = max(seconds, took * ((12 if heavy else 3) if self.store.host else 3 if heavy else 1))
            except Cancelled:
                break
            except Exception as exc:
                if w.stop.is_set():
                    break
                if not isinstance(exc, ConnectorError):
                    log.info("sync %s: a round failed", mid, exc_info=True)
                let_go()
                n = w.state["failures"] + 1
                w.state.update(state="failing", failures=n, error=explain(exc, secrets))
                if n == REPORT_AFTER and not reported:
                    reported = True
                    self._tell(mid, False, w.state["error"])
                pause = min(300, max(seconds, 2) * 2 ** min(n, 8))
            self._keep(w)
            w.stop.wait(pause)
        let_go()
        w.state["state"] = "off"
        self._keep(w, True)

    def _tell(self, mid: int, good: bool, text: str) -> None:
        try:
            self.report(mid, good, text)
        except Exception:
            log.exception("reporting on sync %s failed", mid)

    def _keep(self, w: Watch, now: bool = False) -> None:
        """Save the totals, though not on every quiet round."""
        s = w.state
        if now or s["error"] or time.monotonic() - w.saved > 15:
            w.saved = time.monotonic()
            self.store.run("UPDATE syncs SET written=?, deleted=?, last_ok=?, last_change=?, error=? WHERE migration_id=?", s["written"], s["deleted"], s["last_ok"], s["last_change"], s["error"], w.row["id"])

    def _prepare(self, w: Watch, source: Connector, target: Connector) -> list[Plan]:
        plans = build_plans(source, target, json.loads(w.row["spec"]), w.row["source_id"] == w.row["target_id"])
        check(plans, w.settings["deletes"])
        for p in plans:
            if p.creates:
                target.create_table(p.ref)
                actual = {c.name.lower(): c for c in target.columns(p.ref.schema, p.ref.name, fresh=True)}
                p.ref.columns = [actual.get(c.name.lower(), c) for c in p.ref.columns]
                p.keys = [actual[k.lower()].name if k.lower() in actual else k for k in p.keys]
            w.state["tables"].setdefault(p.source, {"written": 0, "deleted": 0, "last_change": None, "note": None, "whole": p.changed is None})
        w.seen.clear()  # another program may have changed the target while we were away
        return plans

    def _is_heavy(self, w: Watch, source: Connector, plans: list[Plan]) -> bool:
        """Whether the next round reads whole tables."""
        return not (all(p.changed for p in plans) and source.can_sort) or w.settings["deletes"] and time.monotonic() - w.swept >= w.settings["sweep"] * 60

    @contextmanager
    def _turn(self, w: Watch, heavy: bool):
        """On the shared server, rounds that read whole tables wait for each other."""
        if not (heavy and self.store.host):
            yield
            return
        with ExitStack() as stack:
            for lock in (self.heavy, HEAVY):
                while not lock.acquire(timeout=0.5):
                    w.check()
                stack.callback(lock.release)
            yield

    def _remembered(self, but: dict | None) -> int:
        """Rows that the live syncs of this organisation keep in memory, without one table."""
        return sum(len(d) for w in list(self.watches.values()) for d in list(w.seen.values()) if d is not but)

    def _round(self, w: Watch, source: Connector, target: Connector, plans: list[Plan]) -> None:
        if self.store.host:
            self.store.host.may_copy()
        spec = json.loads(w.row["spec"])
        schema = spec.get("source_schema") or source.default_schema()
        groups = group_plans(target, plans)
        for group in groups:
            spent: list[int] = []
            try:
                self._copy(w, source, target, spec, schema, group, spent)
            except BaseException:
                if spent and target.transactional:
                    self.store.host.spend(-sum(spent))
                raise
        if w.settings["deletes"] and time.monotonic() - w.swept >= w.settings["sweep"] * 60 or w.settings["deletes"] and not w.swept:
            for group in groups:
                for p in reversed(group):  # rows that point at others go first
                    self._sweep(w, source, target, schema, p)
            w.swept = time.monotonic()

    def _copy(self, w: Watch, source: Connector, target: Connector, spec: dict, schema: str | None, group: list[Plan], spent: list[int]) -> None:
        """Bring the tables of one group up to date, in one transaction where the target has them."""
        written: dict[int, int] = {}
        seen: dict[int, dict[bytes, bytes]] = {}
        with ExitStack() as stack:
            writer = None
            for p in group:
                w.check()
                state, first = w.state["tables"][p.source], False
                p.passes, p.mark = [p.filters], None
                if p.changed:
                    sign = changes.signature(w.row, spec, next(t for t in spec["tables"] if t["source"] == p.source), p.changed.name)
                    mark = changes.load(self.store, w.row["id"], p.source, sign)
                    p.passes, bound, _ = changes.passes(source, schema, p.source, p.changed, p.filters, p.mode, mark, ahead=False)
                    p.mark, first = (sign, bound), mark is None
                old, now, at = w.seen.get(p.index, {}), {}, [p.ref.names.index(k) for k in p.keys]
                done = total = 0
                for rows in self.runner._rows(source, schema, p):
                    w.check()
                    total += len(rows)
                    if p.changed is None and total > MOST_WHOLE:
                        raise ConnectorError(f"{p.source} has more than {MOST_WHOLE:,} rows. In the mapping, choose a column that shows what changed.")
                    if p.changed is None and self.store.host and total + self._remembered(old) > MOST_WHOLE:
                        raise ConnectorError(f"The live syncs of your organisation compare more than {MOST_WHOLE:,} rows as a whole. In the mapping of {p.source}, choose a column that shows what changed.")
                    fresh = []
                    for r in rows:
                        k, d = _digest(_key(r[i] for i in at)), _digest(r)
                        if old.get(k) != d:
                            fresh.append(r)
                        if not first and len(now) < MOST_WHOLE:
                            now[k] = d
                    if fresh:
                        if writer is None:
                            writer = stack.enter_context(target.writer())
                        if self.store.host:
                            self.store.host.spend(len(fresh), weight(fresh))
                            spent.append(len(fresh))
                        writer.upsert(p.ref, fresh, p.keys)
                        done += len(fresh)
                    if w.state["state"] == "starting" or first:
                        w.state["state"], state["copying"] = "copying", done
                if done:
                    writer.finish(p.ref)
                written[p.index], seen[p.index] = done, now
                state.pop("copying", None)
        for p in group:
            w.seen[p.index] = seen[p.index]
            if p.mark:
                changes.save(self.store, w.row["id"], p.source, *p.mark)
            self._count(w, p, "written", written[p.index])

    def _count(self, w: Watch, p: Plan, what: str, n: int) -> None:
        if n:
            for s in (w.state, w.state["tables"][p.source]):
                s[what] += n
                s["last_change"] = time.time()

    def _sweep(self, w: Watch, source: Connector, target: Connector, schema: str | None, p: Plan) -> None:
        """Delete rows from the target whose key is no longer in the source."""
        state = w.state["tables"][p.source]
        state["note"] = None
        cols = [c for c in p.ref.columns if c.name in p.keys]
        only = dataclasses.replace(p, ref=TableRef(p.ref.schema, p.ref.name, cols), read_columns=[r for r, c in zip(p.read_columns, p.ref.columns) if c.name in p.keys],
                                   alter={k: v for k, v in p.alter.items() if k in p.keys}, passes=[p.filters])
        names = only.ref.names
        most = MOST_WHOLE if self.store.host else MOST_KEYS

        def there() -> set[bytes]:
            out: set[bytes] = set()
            for rows in self.runner._rows(source, schema, only):
                w.check()
                out.update(_digest(_key(r)) for r in rows)
                if len(out) > most:
                    raise LookupError(f"Deleted rows are not looked for, because the table has more than {most:,} rows.")
            return out
        try:
            held, extra, total = there(), {}, 0
            for rows in target.read(p.ref.schema, p.ref.name, names, batch=BATCH):
                w.check()
                for r in rows:
                    total += 1
                    values = [T.coerce(v, c.type["kind"]) for v, c in zip(r, cols)]
                    k = _digest(_key(values))
                    if k not in held:
                        extra[k] = values
            if not extra:
                return
            if not held:
                raise LookupError("The source table is empty, so nothing was deleted from the target. If that is right, empty the target table yourself.")
            if len(extra) > 100 and len(extra) > total / 2:
                raise LookupError(f"{len(extra):,} of {total:,} rows in the target are not in the source. That is too many to delete without a person looking, so nothing was deleted.")
            for k in there():  # a second look, in case a row was only being replaced at that moment
                extra.pop(k, None)
        except LookupError as exc:
            state["note"] = str(exc)
            return
        rows = list(extra.values())
        with target.writer() as writer:
            for i in range(0, len(rows), BATCH):
                w.check()
                writer.delete(only.ref, rows[i:i + BATCH], names)
            writer.finish(only.ref)
        for k in extra:
            w.seen.get(p.index, {}).pop(k, None)
        self._count(w, p, "deleted", len(rows))
