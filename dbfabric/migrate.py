"""Plans and runs migrations."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import changes, structure, transform, verify
from . import types as T
from .connectors import Column, Connector, ConnectorError, Filter, TableRef, explain
from .pool import Pool
from .store import Store

log = logging.getLogger("dbfabric.migrate")
BATCH = 1000
MODES = {"append", "replace", "upsert"}


def _rows(n: int) -> str:
    return "1 row is" if n == 1 else f"{n:,} rows are"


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
    source_keys: list[str] = field(default_factory=list)  # target names of the source's key columns, if all are copied
    alter: dict[str, dict] = field(default_factory=dict)  # changes to values, by target column
    changed: Column | None = None  # copy only rows above the last value of this source column
    passes: list[list[Filter]] = field(default_factory=list)
    mark: tuple[str, str | None] | None = None
    before: int | None = None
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
        if t.get("changed"):
            _plan_changes(plan, source, columns, t["changed"])
        # Document and key-value stores take any field, whether or not a sample shows it.
        open_ended = target.open_ended
        for c in chosen:
            src = _similar(columns, c["source"])
            if src is None:
                plan.problems.append(f"Column {c['source']} is no longer in {t['source']}.")
                continue
            out_name = (c.get("target") or src.name).strip()
            alter = c.get("change")
            if alter:
                try:
                    transform.check(alter, src, {x.name: x for x in columns})
                except ConnectorError as exc:
                    plan.problems.append(str(exc))
                    continue
                src = Column(src.name, transform.result_type(alter, src.type), nullable=src.nullable or alter["do"] == "empty", pk=src.pk)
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
            if alter:
                plan.alter[dst.name] = alter
                if (dst.pk or plan.mode == "upsert" and dst.name in plan.keys) and not transform.DOES[alter["do"]]:
                    plan.problems.append(f"{dst.name} is a key, and this change would give several rows the same key. Use “Scramble” to hide a key.")
                if alter["do"] == "empty" and not dst.nullable and not dst.auto:
                    plan.problems.append(f"{dst.name} must have a value in the target, so it cannot be left empty.")
                for value in transform.writes(alter):
                    try:
                        T.coerce(value, dst.type["kind"], dst.type.get("length"))
                    except T.ConversionError as exc:
                        plan.problems.append(f"{dst.name}: {exc}.")
            note = _narrowing(src, dst) if not alter or alter["do"] != "fixed" else None
            if note:
                plan.warnings.append(note)
            plan.read_columns.append(src.name)
            plan.ref.columns.append(dst)
        pairs = {r: c.name for r, c in zip(plan.read_columns, plan.ref.columns)}
        own = [c.name for c in columns if c.pk]
        plan.source_keys = [pairs[k] for k in own] if own and all(k in pairs for k in own) else []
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


def _plan_changes(plan: Plan, source: Connector, columns: list[Column], name: str) -> None:
    col = _similar(columns, name)
    if col is None:
        plan.problems.append(f"Column {name}, which shows what changed, is no longer in {plan.source}.")
    elif col.type["kind"] not in changes.KINDS:
        plan.problems.append(f"{col.name} cannot show what changed. Pick a whole number, a date, or a date and time that only goes up.")
    elif plan.mode == "replace":
        plan.problems.append("Replacing all rows and copying only changed rows do not go together. Choose “Update or add”, or copy all rows.")
    elif plan.mode == "append" and col.type["kind"] == "date":
        plan.problems.append(f"{col.name} has no time of day, so rows added later the same day would be missed. Choose “Update or add”.")
    else:
        plan.changed = col
        if plan.mode == "append" and col.type["kind"] in ("datetime", "datetimetz"):
            plan.warnings.append(f"A row whose {col.name} changes later is added a second time. Choose “Update or add” if rows are updated.")
        if col.nullable:
            plan.warnings.append(f"Rows without a value in {col.name} are only copied by the first run.")
        if not source.can_sort:
            plan.warnings.append("This source still reads the whole table each time, because it cannot search by that column. Only the changed rows are written.")


class Shaper:
    """Turns source rows into rows the target should hold."""

    def __init__(self, p: Plan, source: Connector, schema: str | None, secret: bytes):
        origin = {c.name: c.type["kind"] for c in source.columns(schema, p.source)}
        self.columns = list(dict.fromkeys([*p.read_columns, *(n for a in p.alter.values() for n in transform.reads(a))]))
        self.secret = secret
        self.kinds = [(c.name, c.type["kind"], c.type.get("length") if c.type["kind"] == "string" else None, origin[r] == "json", self.columns.index(r), p.alter.get(c.name))
                      for c, r in zip(p.ref.columns, p.read_columns)]
        self.whole = any(a for *_, a in self.kinds)

    def convert(self, raw: tuple, number: int) -> list:
        out = []
        row = dict(zip(self.columns, raw)) if self.whole else {}
        for name, kind, length, from_json, at, alter in self.kinds:
            value = raw[at]
            try:
                if alter:
                    changed = transform.apply(alter, value, row, self.secret)
                    from_json, value = from_json and changed is value, changed
                out.append(T.coerce(value, kind, length, from_json))
            except T.ConversionError as exc:
                raise ConnectorError(f"Row {number}, column {name}: {exc}.") from None
        return out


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


def weight(rows: list) -> int:
    """About how many bytes these rows are on their way to a database."""
    return sum(30 + sum(4 if v is None else 8 + (len(v) if isinstance(v, (str, bytes)) else len(json.dumps(v, default=str)) if isinstance(v, (dict, list)) else 8) for v in r) for r in rows)


class Runner:
    def __init__(self, store: Store, pool: Pool, finished: Callable[[int], None] | None = None):
        """`finished` is called with the run's id whenever a run ends, however it ends."""
        self.store, self.pool, self.finished = store, pool, finished
        self.jobs = ThreadPoolExecutor(max_workers=8 if store.host else 3, thread_name_prefix="migration")
        self.lock = threading.Lock()
        self.stopping = False
        cut_short = store.all("SELECT id, tables FROM runs WHERE status IN ('queued','running')")
        store.run("UPDATE runs SET status='failed', finished=?, error='The app was restarted during this run. Tables marked done are complete.' "
                  "WHERE status IN ('queued','running')", time.time())
        for r in cut_short:
            tables = json.loads(r["tables"])
            for t in tables:
                if t["status"] == "checking":
                    t["status"] = "done"
                elif t["status"] != "done":
                    t.update(status="cancelled", unsure=t["status"] == "saving")  # the save may or may not have reached the target
            self._save(r["id"], tables)
            self._tell(r["id"])

    def _tell(self, rid: int) -> None:
        if self.finished:
            try:
                self.finished(rid)
            except Exception:
                log.exception("reporting the end of run %s failed", rid)

    def start(self, migration_id: int, actor: str | None = None, origin: str = "manual", attempt: int = 1, only: list[str] | None = None, actor_id: int | None = None) -> int:
        with self.lock:
            if self.store.host:
                self.store.host.may_copy()
            if self.store.one("SELECT id FROM runs WHERE migration_id=? AND status IN ('queued','running')", migration_id):
                raise ConnectorError("This migration is already running.")
            if self.store.one("SELECT 1 FROM syncs WHERE migration_id=? AND running=1", migration_id):
                raise ConnectorError("The live sync of this migration is on. Turn it off before you run the migration.")
            row = self.store.one("SELECT * FROM migrations WHERE id=?", migration_id)
            spec = json.loads(row["spec"])
            if only is not None:
                spec["tables"] = [t for t in spec["tables"] if t["source"] in only]
                if not spec["tables"]:
                    raise ConnectorError("The tables to try again are no longer part of this migration.")
            self.store.run("UPDATE migrations SET retry_at=NULL WHERE id=?", migration_id)
            tables = [{"source": t["source"], "target": t.get("target") or t["source"], "mode": t.get("mode") or "append", "status": "waiting", "read": 0, "written": 0, "total": None}
                      for t in spec["tables"]]
            rid = self.store.run("INSERT INTO runs(migration_id, status, created, tables, actor, origin, attempt, actor_id) VALUES (?,?,?,?,?,?,?,?)", migration_id, "queued", time.time(),
                                 json.dumps(tables), actor, origin, attempt, actor_id)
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
        host, turn = self.store.host, False
        try:
            while host and not turn:  # the hosted service shares its capacity between organisations
                self._check_cancel(rid)
                turn = host.take_turn(0.5)
            self._save(rid, tables, status="running", started=time.time())
            for cid in (row["source_id"], row["target_id"]):
                secrets += (self.store.connection(cid) or {}).get("secret_values", [])
            source, target = self.pool.job(row["source_id"]), self.pool.job(row["target_id"])
            for t in tables:
                t["atomic"] = target.transactional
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
                    self._load(rid, row, source, target, spec, group, tables)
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
                            self._give_back(state)
                    self._save(rid, tables)
            self._structure(source, target, spec, plans, tables, secrets)
            self._save(rid, tables)
            odd = self._check(rid, source, target, spec, plans, tables, secrets)
            status = "failed" if failed == len(plans) else "partial" if failed else "mismatch" if odd else "done"
            says = [f"{failed} of {len(plans)} tables failed."] if failed else []
            if odd:
                says.append(f"The check after the run found a problem in {odd} of {len(plans)} tables. If other programs write to these databases, their changes show up here too.")
            self._save(rid, tables, status=status, finished=time.time(), error=" ".join(says) or None)
        except Cancelled:
            for t in tables:
                if t["status"] in ("waiting", "running", "saving"):
                    if t["status"] != "waiting" and target is not None and target.transactional:
                        self._give_back(t)
                    t["status"] = "cancelled"
                elif t["status"] == "checking":
                    t["status"] = "done"
            if self.stopping:
                self._save(rid, tables, status="failed", finished=time.time(), error="The app was stopped during this run. Tables marked done are complete.")
            else:
                self._save(rid, tables, status="cancelled", finished=time.time(), error="Stopped before it finished. Tables marked done are complete.")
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
            if turn:
                host.end_turn()
            self._tell(rid)

    def _give_back(self, state: dict) -> None:
        """These rows were undone, so they do not count."""
        if self.store.host:
            self.store.host.spend(-state["written"])
        state["written"] = 0

    def _load(self, rid: int, row: dict, source: Connector, target: Connector, spec: dict, group: list[Plan], tables: list[dict]) -> None:
        schema = spec.get("source_schema") or source.default_schema()
        for p in group:
            p.passes = [p.filters]
            if p.changed:
                sign = changes.signature(row, spec, next(t for t in spec["tables"] if t["source"] == p.source), p.changed.name)
                p.passes, bound, note = changes.passes(source, schema, p.source, p.changed, p.filters, p.mode, changes.load(self.store, row["id"], p.source, sign))
                p.mark = (sign, bound)
                if note:
                    tables[p.index]["note"] = note
            try:
                tables[p.index]["total"] = sum(source.count(schema, p.source, f) for f in p.passes) if source.supports_sql else None
            except Exception:
                tables[p.index]["total"] = None  # only used for the progress bar
            if spec.get("check") in ("count", "values") and p.mode == "append" and not target.needs_key:
                p.before = target.count(p.ref.schema, p.ref.name)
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
                for rows in self._rows(source, schema, p):
                    state["read"] += len(rows)
                    if self.store.host:
                        self.store.host.spend(len(rows), weight(rows))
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
            if p.mark:
                changes.save(self.store, row["id"], p.source, *p.mark)
        self._save(rid, tables)

    def _rows(self, source: Connector, schema: str | None, p: Plan) -> Iterator[list[list]]:
        """The rows of one table as the target should hold them."""
        shaper, done = Shaper(p, source, schema, self.store.mask_key), 0
        for filters in p.passes:
            for part in source.read(schema, p.source, shaper.columns, filters=filters, batch=BATCH):
                yield [shaper.convert(raw, done + n) for n, raw in enumerate(part, 1)]
                done += len(part)

    def preview(self, source: Connector, target: Connector, spec: dict, table: str) -> dict:
        """The first rows of a table, before and after the changes to their values."""
        p = next((p for p in build_plans(source, target, {**spec, "tables": [t for t in spec["tables"] if t["source"] == table]})), None)
        if p is None or p.problems:
            raise ConnectorError(" ".join(p.problems) if p else "That table is not part of this migration.")
        schema = spec.get("source_schema") or source.default_schema()
        shaper = Shaper(p, source, schema, self.store.mask_key)
        raw = [r for part in source.read(schema, p.source, shaper.columns, filters=p.filters, limit=5) for r in part]

        def show(rows) -> list:
            return [[None if v is None else T.to_text(v)[:200] for v in r] for r in rows]
        at = [shaper.columns.index(c) for c in p.read_columns]
        return {"source": p.read_columns, "target": p.ref.names, "changed": [n in p.alter for n in p.ref.names],
                "before": show([r[i] for i in at] for r in raw), "after": show(shaper.convert(r, n) for n, r in enumerate(raw, 1))}

    def _structure(self, source: Connector, target: Connector, spec: dict, plans: list[Plan], tables: list[dict], secrets: list[str]) -> None:
        """Copy indexes and foreign keys. Problems here are reported and never fail the run."""
        done = [p for p in plans if tables[p.index]["status"] == "done"]
        if not spec.get("structure") or not done:
            return
        if not structure.supported(source) or not structure.supported(target):
            found = {p.index: {"made": [], "left": ["Indexes and foreign keys can only be copied between relational databases."]} for p in done}
        else:
            try:
                found = structure.copy(source, target, spec.get("source_schema") or source.default_schema(), done, secrets)
            except Exception as exc:
                log.warning("copying indexes failed", exc_info=True)
                found = {p.index: {"made": [], "left": [f"Indexes and foreign keys were not copied: {explain(exc, secrets)}"]} for p in done}
        for index, result in found.items():
            if result["made"] or result["left"]:
                tables[index]["structure"] = result

    def _check(self, rid: int, source: Connector, target: Connector, spec: dict, plans: list[Plan], tables: list[dict], secrets: list[str]) -> int:
        """Compare the tables that were loaded. Returns how many have a problem."""
        how = spec.get("check")
        if how not in ("count", "values"):
            return 0
        schema = spec.get("source_schema") or source.default_schema()
        odd = 0
        for p in plans:
            state = tables[p.index]
            if state["status"] != "done":
                continue
            state["status"] = "checking"
            self._save(rid, tables)
            self._check_cancel(rid)
            try:
                result = self._check_table(rid, source, target, schema, p, state, tables, how)
            except Cancelled:
                raise
            except Exception as exc:
                log.info("run %s: check failed", rid, exc_info=True)
                result = {"ok": False, "text": f"The check could not be done: {explain(exc, secrets)}"}
            state.update(status="done", check=result)
            odd += not result["ok"]
            self._save(rid, tables)
        return odd

    def _check_table(self, rid: int, source: Connector, target: Connector, schema: str | None, p: Plan, state: dict, tables: list[dict], how: str) -> dict:
        problems, examples = [], []
        now, there = sum(source.count(schema, p.source, f) for f in p.passes), target.count(p.ref.schema, p.ref.name)
        if now != state["read"]:
            problems.append(f"The source now has {now:,} matching rows, and {state['read']:,} were copied.")
        if p.mode == "upsert" or target.needs_key:  # rows with the same key end up as one
            if there == 0 < state["read"]:
                problems.append("The target is empty.")
        elif there != (expected := (p.before or 0) + state["read"]):
            problems.append(f"The target has {there:,} rows where {expected:,} were expected.")
        text = f"{state['read']:,} rows counted in the source, {there:,} in the target."
        if how == "values":
            names = p.ref.names
            own = [c.name for c in target.columns(p.ref.schema, p.ref.name, fresh=True) if c.pk]
            alone = p.creates or p.mode == "replace"  # every row in the target came from this source
            keys = own if own and all(k in names for k in own) else p.keys if p.mode == "upsert" else p.source_keys if alone else []
            if not keys:
                text += " Values were not compared, because the table has no key that is copied."
            else:
                saved = [time.monotonic()]

                def progress(n: int) -> None:
                    self._check_cancel(rid)
                    if time.monotonic() - saved[0] > 0.5:
                        state["checked"] = n
                        self._save(rid, tables)
                        saved[0] = time.monotonic()
                found = verify.compare(self._rows(source, schema, p), target, p.ref, keys, progress)
                more = "at least " if found["missing"] + found["different"] > verify.MOST else ""
                if found["missing"]:
                    problems.append(f"{more}{_rows(found['missing'])} missing from the target.".capitalize())
                if found["different"]:
                    problems.append(f"{more}{_rows(found['different'])} different.".capitalize())
                examples = found["examples"]
                text = f"All {found['checked']:,} copied rows match in every column."
        return {"ok": not problems, "text": " ".join(problems) or text, "examples": examples}
