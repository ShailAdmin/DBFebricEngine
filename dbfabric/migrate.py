"""Plans and runs migrations."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import types as T
from .connectors import Column, Connector, ConnectorError, Filter, TableRef, explain
from .pool import Pool
from .store import Store

log = logging.getLogger("dbfabric.migrate")
BATCH = 1000
MODES = {"append", "replace", "upsert"}


class Cancelled(Exception):
    pass


@dataclass
class Plan:
    index: int
    source: str
    ref: TableRef
    mode: str
    keys: list[str]
    filters: list[Filter]
    read_columns: list[str]
    creates: bool
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _similar(a: list[Column], name: str) -> Column | None:
    return next((c for c in a if c.name == name), None) or next((c for c in a if c.name.lower() == name.lower()), None)


def _narrowing(source: Column, target: Column) -> str | None:
    s, t = source.type, target.type
    a, b = s["kind"], t["kind"]
    if b == "text" or (a == b and a not in ("string", "decimal", "integer")):
        return None
    if b == "string":
        if a in ("text", "json") or a == "string" and (s.get("length") or 0) > (t.get("length") or 10**9):
            return f"{source.name}: {T.describe(s)} may not fit in {T.describe(t)}. Longer values stop the run."
        return None
    if a == b == "decimal" and t.get("precision") and (not s.get("precision") or (s.get("scale") or 0) > (t.get("scale") or 0)):
        return f"{source.name}: {T.describe(s)} may be rounded to {T.describe(t)}."
    if a == b == "integer":
        return f"{source.name}: large numbers may not fit in the smaller target column." if s.get("bits", 64) > t.get("bits", 64) else None
    fine = {("integer", "decimal"), ("integer", "float"), ("boolean", "integer"), ("boolean", "decimal"), ("date", "datetime"),
            ("date", "datetimetz"), ("datetime", "datetimetz"), ("datetimetz", "datetime"), ("string", "text"), ("decimal", "decimal"), ("string", "json"),
            ("text", "json"), ("uuid", "string")}
    if (a, b) in fine:
        return None
    if (a, b) in {("decimal", "float"), ("datetime", "date"), ("datetimetz", "date"), ("float", "decimal"), ("datetime", "time"), ("datetimetz", "time")}:
        return f"{source.name}: {T.describe(s)} loses detail as {T.describe(t)}."
    return f"{source.name}: {T.describe(s)} is converted to {T.describe(t)}. Values that cannot be converted stop the run."


def build_plans(source: Connector, target: Connector, spec: dict, same_connection: bool = False) -> list[Plan]:
    """Turn a saved migration into concrete work, listing anything that would fail."""
    src_schema = spec.get("source_schema") or source.default_schema()
    dst_schema = spec.get("target_schema") or target.default_schema()
    existing = {t["name"]: t for t in target.tables(dst_schema)}
    plans = []
    seen: set[str] = set()
    for i, t in enumerate(spec.get("tables") or []):
        name = (t.get("target") or t["source"]).strip()
        match = name if name in existing else next((n for n in existing if n.lower() == name.lower()), None)
        plan = Plan(i, t["source"], TableRef(dst_schema, match or name), t.get("mode") or "append", list(t.get("keys") or []),
                    [Filter(f["column"], f["op"], f.get("value")) for f in t.get("filters") or []], [], creates=match is None)
        plans.append(plan)
        if plan.mode not in MODES:
            plan.problems.append(f"Unknown way of writing rows: {plan.mode}.")
        if plan.ref.name.lower() in seen:
            plan.problems.append(f"Two source tables write to {plan.ref.name}. Give one of them another target name.")
        seen.add(plan.ref.name.lower())
        if same_connection and src_schema == dst_schema and plan.ref.name == t["source"]:
            plan.problems.append("The source and the target are the same table.")
        try:
            columns = source.columns(src_schema, t["source"], fresh=True)
            source.typed_filters(src_schema, t["source"], plan.filters)
        except ConnectorError as exc:
            plan.problems.append(str(exc))
            continue
        chosen, automatic = t.get("columns"), False
        if chosen is None:
            chosen = [{"source": c.name, "target": c.name} for c in columns if not getattr(c, "computed", False)]
            automatic = True
        if not chosen:
            plan.problems.append("No columns are selected.")
            continue
        dst_columns = target.columns(dst_schema, plan.ref.name, fresh=True) if match else []
        if match and existing[match]["kind"] == "view":
            plan.problems.append(f"{match} is a view, so rows cannot be written to it.")
        used: set[str] = set()
        # Document and key-value stores take any field, whether or not a sample shows it.
        open_ended = getattr(target, "db", None) is not None
        for c in chosen:
            src = _similar(columns, c["source"])
            if src is None:
                plan.problems.append(f"Column {c['source']} is no longer in {t['source']}.")
                continue
            out_name = (c.get("target") or src.name).strip()
            if match:
                dst = _similar(dst_columns, out_name)
                if dst is None and open_ended:
                    dst = Column(out_name, dict(c.get("type") or src.type))
                if dst is None and automatic:
                    plan.warnings.append(f"{src.name} is left out, because {match} has no column with that name.")
                    continue
                if dst is None:
                    plan.problems.append(f"{match} has no column called {out_name}. Pick an existing column or leave {src.name} out.")
                    continue
                if getattr(dst, "computed", False):
                    plan.problems.append(f"{match}.{dst.name} is calculated by the database and cannot be written. Leave it out.")
                    continue
                if open_ended and not dst.pk:
                    dst = Column(dst.name, dict(c.get("type") or src.type), native=dst.native)
            else:
                keys = plan.keys if plan.mode == "upsert" and plan.keys else None
                pk = out_name in keys if keys else src.pk
                dst = Column(out_name, dict(c.get("type") or src.type), nullable=src.nullable and not pk, pk=pk, auto=src.auto and not c.get("type"))
            if dst.name in used:
                plan.problems.append(f"Two columns are mapped to {dst.name}.")
            used.add(dst.name)
            note = _narrowing(src, dst)
            if note:
                plan.warnings.append(note)
            plan.read_columns.append(src.name)
            plan.ref.columns.append(dst)
        if not plan.ref.columns and not plan.problems:
            plan.problems.append(f"No column of {t['source']} exists in {plan.ref.name}. Map the columns by hand.")
        if match:
            for d in dst_columns:
                if d.name not in used and not d.nullable and not d.auto and not getattr(d, "computed", False) and not open_ended:
                    plan.warnings.append(f"{match}.{d.name} must have a value but nothing is mapped to it. This only works if it has a default.")
        elif target.needs_key and not any(c.pk for c in plan.ref.columns):
            plan.problems.append(f"{name} needs a key column in this database. Choose “Update or add” and pick the key columns.")
        if plan.mode == "upsert":
            if not plan.keys:
                plan.keys = [c.name for c in plan.ref.columns if c.pk]
            resolved = [_similar(plan.ref.columns, k) for k in plan.keys]
            if not plan.keys or None in resolved:
                plan.problems.append("Pick at least one mapped column to match rows by.")
            else:
                plan.keys = [c.name for c in resolved]
    return plans


def group_plans(target: Connector, plans: list[Plan]) -> list[list[Plan]]:
    """Tables linked by foreign keys load together, parents first."""
    by_name = {p.ref.name: p for p in plans}
    needs = {n: set() for n in by_name}
    for n, p in by_name.items():
        if not p.creates:
            needs[n] = {r for r in target.references(p.ref.schema, n) if r in by_name and r != n}
    links = {n: set(v) for n, v in needs.items()}
    for n, refs in needs.items():
        for r in refs:
            links[r].add(n)
    groups, done = [], set()
    for start in by_name:
        if start in done:
            continue
        members, todo = [], [start]
        while todo:
            n = todo.pop()
            if n not in done:
                done.add(n)
                members.append(n)
                todo += links[n]
        ordered: list[str] = []
        pending = sorted(members, key=lambda n: by_name[n].index)
        while pending:
            ready = [n for n in pending if needs[n] <= set(ordered)] or pending[:1]  # a cycle: take them as listed
            ordered += ready
            pending = [n for n in pending if n not in ready]
        groups.append([by_name[n] for n in ordered])
    return groups


class Runner:
    def __init__(self, store: Store, pool: Pool, finished: Callable[[int], None] | None = None):
        """`finished` is called with the run's id whenever a run ends, however it ends."""
        self.store, self.pool, self.finished = store, pool, finished
        self.jobs = ThreadPoolExecutor(max_workers=3, thread_name_prefix="migration")
        self.lock = threading.Lock()
        cut_short = store.all("SELECT id FROM runs WHERE status IN ('queued','running')")
        store.run("UPDATE runs SET status='failed', finished=?, error='The app was restarted during this run. Tables marked done are complete.' "
                  "WHERE status IN ('queued','running')", time.time())
        for r in cut_short:
            self._tell(r["id"])

    def _tell(self, rid: int) -> None:
        if self.finished:
            try:
                self.finished(rid)
            except Exception:
                log.exception("reporting the end of run %s failed", rid)

    def start(self, migration_id: int, actor: str | None = None) -> int:
        with self.lock:
            if self.store.one("SELECT id FROM runs WHERE migration_id=? AND status IN ('queued','running')", migration_id):
                raise ConnectorError("This migration is already running.")
            row = self.store.one("SELECT * FROM migrations WHERE id=?", migration_id)
            spec = json.loads(row["spec"])
            tables = [{"source": t["source"], "target": t.get("target") or t["source"], "status": "waiting", "read": 0, "written": 0, "total": None}
                      for t in spec["tables"]]
            rid = self.store.run("INSERT INTO runs(migration_id, status, created, tables, actor) VALUES (?,?,?,?,?)", migration_id, "queued", time.time(), json.dumps(tables), actor)
        self.jobs.submit(self._run, rid, row, spec, tables)
        return rid

    def cancel(self, run_id: int) -> None:
        self.store.run("UPDATE runs SET cancel=1 WHERE id=? AND status IN ('queued','running')", run_id)

    def _save(self, rid: int, tables: list[dict], **fields) -> None:
        sets = "".join(f", {k}=?" for k in fields)
        self.store.run(f"UPDATE runs SET tables=?{sets} WHERE id=?", json.dumps(tables), *fields.values(), rid)

    def _check_cancel(self, rid: int) -> None:
        if self.store.one("SELECT cancel FROM runs WHERE id=?", rid)["cancel"]:
            raise Cancelled

    def _run(self, rid: int, row: dict, spec: dict, tables: list[dict]) -> None:
        source = target = None
        secrets: list[str] = []
        try:
            self._save(rid, tables, status="running", started=time.time())
            for cid in (row["source_id"], row["target_id"]):
                secrets += (self.store.connection(cid) or {}).get("secret_values", [])
            source, target = self.pool.job(row["source_id"]), self.pool.job(row["target_id"])
            plans = build_plans(source, target, spec, row["source_id"] == row["target_id"])
            bad = [p for p in plans if p.problems]
            if bad:
                for p in bad:
                    tables[p.index].update(status="failed", error=" ".join(p.problems))
                raise ConnectorError("Nothing was moved, because the plan has problems. They are listed by table.")
            self._check_cancel(rid)
            for p in plans:
                if p.creates:
                    try:
                        target.create_table(p.ref)
                        actual = {c.name.lower(): c for c in target.columns(p.ref.schema, p.ref.name, fresh=True)}
                        # Some engines fold names, so use what the database says it created.
                        p.ref.columns = [actual.get(c.name.lower(), c) for c in p.ref.columns]
                    except Exception as exc:
                        tables[p.index].update(status="failed", error=f"Could not create the table: {explain(exc, secrets)}")
                        raise ConnectorError(f"Could not create {p.ref.name}, so no rows were moved.") from exc
            failed = 0
            for group in group_plans(target, plans):
                try:
                    self._load(rid, source, target, spec, group, tables)
                except Cancelled:
                    raise
                except Exception as exc:
                    log.info("run %s: group failed", rid, exc_info=True)
                    failed += len(group)
                    current = next((p for p in group if tables[p.index]["status"] == "running"), group[0])
                    for p in group:
                        state = tables[p.index]
                        if p is current:
                            state.update(status="failed", error=explain(exc, secrets))
                        elif target.transactional:
                            state.update(status="failed", error=f"Not saved, because {current.ref.name} is linked to it and failed.")
                        elif state["status"] == "waiting":
                            state.update(status="failed", error=f"Not started, because {current.ref.name} failed.")
                        if target.transactional:
                            state["written"] = 0
                    self._save(rid, tables)
            status = "failed" if failed == len(plans) else "partial" if failed else "done"
            self._save(rid, tables, status=status, finished=time.time(), error=f"{failed} of {len(plans)} tables failed." if failed else None)
        except Cancelled:
            for t in tables:
                if t["status"] in ("waiting", "running", "saving"):
                    if t["status"] != "waiting" and target is not None and target.transactional:
                        t["written"] = 0
                    t["status"] = "cancelled"
            self._save(rid, tables, status="cancelled", finished=time.time(), error="Stopped by you. Tables marked done are complete.")
        except Exception as exc:
            if not isinstance(exc, ConnectorError):
                log.warning("run %s failed", rid, exc_info=True)
            for t in tables:
                if t["status"] in ("waiting", "running", "saving"):
                    t["status"] = "cancelled"
            self._save(rid, tables, status="failed", finished=time.time(), error=explain(exc, secrets))
        finally:
            for c in (source, target):
                if c is not None:
                    try:
                        c.close()
                    except Exception:
                        log.debug("closing a connector failed", exc_info=True)
            self._tell(rid)

    def _load(self, rid: int, source: Connector, target: Connector, spec: dict, group: list[Plan], tables: list[dict]) -> None:
        schema = spec.get("source_schema") or source.default_schema()
        for p in group:
            try:
                tables[p.index]["total"] = source.count(schema, p.source, p.filters) if source.supports_sql else None
            except Exception:
                tables[p.index]["total"] = None  # only used for the progress bar
        with target.writer() as w:
            for p in reversed(group):
                if p.mode == "replace":
                    tables[p.index]["status"] = "running"
                    self._save(rid, tables)
                    w.clear(p.ref)
                    tables[p.index]["status"] = "waiting"
            for p in group:
                state = tables[p.index]
                state["status"] = "running"
                self._save(rid, tables)
                saved = time.monotonic()
                origin = {c.name: c.type["kind"] for c in source.columns(schema, p.source)}
                kinds = [(c.name, c.type["kind"], c.type.get("length") if c.type["kind"] == "string" else None, origin[r] == "json")
                         for c, r in zip(p.ref.columns, p.read_columns)]
                for part in source.read(schema, p.source, p.read_columns, filters=p.filters, batch=BATCH):
                    rows = []
                    for offset, raw in enumerate(part):
                        row = []
                        for (name, kind, length, from_json), value in zip(kinds, raw):
                            try:
                                row.append(T.coerce(value, kind, length, from_json))
                            except T.ConversionError as exc:
                                raise ConnectorError(f"Row {state['read'] + offset + 1}, column {name}: {exc}.") from None
                        rows.append(row)
                    state["read"] += len(rows)
                    if p.mode == "upsert":
                        w.upsert(p.ref, rows, p.keys)
                    else:
                        w.insert(p.ref, rows)
                    state["written"] += len(rows)
                    self._check_cancel(rid)
                    if time.monotonic() - saved > 0.5:
                        self._save(rid, tables)
                        saved = time.monotonic()
                w.finish(p.ref)
                state["status"] = "saving" if target.transactional else "done"
                self._save(rid, tables)
        for p in group:
            tables[p.index]["status"] = "done"
        self._save(rid, tables)
