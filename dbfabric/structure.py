"""Copies indexes, unique rules and foreign keys between relational databases, after the rows are in."""

from __future__ import annotations

import hashlib
import re

import sqlalchemy as sa

from .connectors import Connector, explain
from .connectors.sql import SqlConnector

DRIVERS = {"postgresql", "cockroachdb", "mysql", "mariadb", "mssql", "oracle", "sqlite", "db2"}


def supported(c: Connector) -> bool:
    return isinstance(c, SqlConnector) and c.driver in DRIVERS


def _name(wanted: str | None, kind: str, table: str, columns: list[str]) -> str:
    """A name that is unique in the schema, because some engines share names between tables."""
    parts = "_".join([kind, table, *columns])
    clean = re.sub(r"\W+", "_", wanted if wanted and table.lower() in wanted.lower() else parts).lower()
    return clean if len(clean) <= 55 else clean[:46] + "_" + hashlib.sha256(clean.encode()).hexdigest()[:8]


def _indexes(insp: sa.Inspector, table: str, schema: str | None, skip=()) -> dict[tuple[str, ...], tuple[str | None, bool]]:
    """Columns to (name, unique). A unique rule and its index are the same thing here."""
    out: dict[tuple[str, ...], tuple[str | None, bool]] = {}
    for i in insp.get_indexes(table, schema=schema):
        cols = tuple(i.get("column_names") or ())
        if cols and i.get("name") not in skip:
            old = out.get(cols)
            out[cols] = (i.get("name"), bool(i.get("unique")) or bool(old and old[1]))
    try:
        rules = insp.get_unique_constraints(table, schema=schema)
    except NotImplementedError:  # SQL Server lists them with the indexes
        rules = []
    for u in rules:
        cols = tuple(u["column_names"])
        out[cols] = (u.get("name") or out.get(cols, (None,))[0], True)
    return out


def _special(insp: sa.Inspector, table: str, schema: str | None) -> list[str]:
    """Indexes that only their own engine understands: on expressions, or on some of the rows."""
    odd = []
    for i in insp.get_indexes(table, schema=schema):
        where = any(k.endswith("_where") and v is not None for k, v in (i.get("dialect_options") or {}).items())
        if where or i.get("expressions") or None in (i.get("column_names") or [None]):
            odd.append(i.get("name") or "without a name")
    return odd


def copy(source: SqlConnector, target: SqlConnector, schema: str | None, plans: list, secrets: list[str]) -> dict[int, dict[str, list[str]]]:
    """Create what is missing on the target. Returns what was made and what was left out, by table."""
    out: dict[int, dict[str, list[str]]] = {p.index: {"made": [], "left": []} for p in plans}
    here = source._schema(schema)
    by_source = {p.source: p for p in plans}
    names = {p.index: dict(zip(p.read_columns, p.ref.names)) for p in plans}
    todo = []
    with source.engine.connect() as conn:
        insp = sa.inspect(conn)
        for p in plans:
            odd = set(_special(insp, p.source, here))
            out[p.index]["left"] += [f"Index {n} was not copied, because it covers an expression or only some rows." for n in sorted(odd)]
            pk = tuple(insp.get_pk_constraint(p.source, schema=here).get("constrained_columns") or ())
            todo.append((p, {c: v for c, v in _indexes(insp, p.source, here, odd).items() if c != pk}, insp.get_foreign_keys(p.source, schema=here)))
    links = {p.source: {f["referred_table"] for f in fks if f.get("referred_schema") in (None, here)} for p, _, fks in todo}

    def leads(a: str, b: str) -> bool:
        seen, stack = set(), [a]
        while stack:
            n = stack.pop()
            if n == b:
                return True
            if n not in seen:
                seen.add(n)
                stack += links.get(n, ())
        return False

    def attempt(p, what: str, make) -> None:
        try:
            with target.engine.begin() as conn:
                make(conn)
            out[p.index]["made"].append(what)
        except Exception as exc:
            out[p.index]["left"].append(f"{what[0].upper()}{what[1:]} was not created: {explain(exc, secrets)}"[:400])

    def table_for(p) -> sa.Table:
        return sa.Table(p.ref.name, sa.MetaData(), *[sa.Column(c.name, c._sa) for c in p.ref.columns], schema=target._schema(p.ref.schema))
    for p, indexes, _ in todo:
        there = target._schema(p.ref.schema)
        with target.engine.connect() as conn:
            insp = sa.inspect(conn)
            have = {tuple(c.lower() for c in cols): v for cols, v in _indexes(insp, p.ref.name, there).items()}
            have[tuple(c.lower() for c in insp.get_pk_constraint(p.ref.name, schema=there).get("constrained_columns") or ())] = (None, True)
        for cols, (name, unique) in indexes.items():
            mapped = [names[p.index].get(c) for c in cols]
            if None in mapped:
                out[p.index]["left"].append(f"The index on {', '.join(cols)} was not copied, because not all of its columns are.")
                continue
            old = have.get(tuple(c.lower() for c in mapped))
            if old and (old[1] or not unique):
                continue

            def make(conn, mapped=mapped, name=name, unique=unique, p=p):
                t = table_for(p)
                options = {}
                if unique and target.driver == "mssql":  # everywhere else, several empty values are allowed in a unique index
                    options["mssql_where"] = sa.and_(*[t.c[c].is_not(None) for c in mapped]) if any(c.nullable for c in p.ref.columns if c.name in mapped) else None
                    options = {k: v for k, v in options.items() if v is not None}
                index = sa.Index(_name(name, "ux" if unique else "ix", p.ref.name, mapped), *[t.c[c] for c in mapped], unique=unique, **options)
                if unique and target.driver == "db2":  # the same as above, in its own words
                    conn.execute(sa.text(str(sa.schema.CreateIndex(index).compile(conn)) + " EXCLUDE NULL KEYS"))
                else:
                    index.create(conn)
            attempt(p, f"{'unique index' if unique else 'index'} on {', '.join(mapped)}", make)
    for p, _, fks in todo:
        there = target._schema(p.ref.schema)
        with target.engine.connect() as conn:
            have_fk = {tuple(c.lower() for c in f["constrained_columns"]) for f in sa.inspect(conn).get_foreign_keys(p.ref.name, schema=there)}
        for f in fks:
            cols, other = f["constrained_columns"], by_source.get(f["referred_table"]) if f.get("referred_schema") in (None, here) else None
            mapped = [names[p.index].get(c) for c in cols]
            say = f"foreign key on {', '.join(cols)} to {f['referred_table']}"
            theirs = [names[other.index].get(c) for c in f["referred_columns"]] if other else []
            if other is None or None in mapped or None in theirs:
                out[p.index]["left"].append(f"The {say} was not copied, because {'that table is' if other is None else 'not all of its columns are'} not part of this migration.")
            elif tuple(c.lower() for c in mapped) in have_fk:
                continue
            elif leads(f["referred_table"], p.source):
                out[p.index]["left"].append(f"The {say} was not copied. The tables point at each other in a circle, so later runs could not add rows in a safe order.")
            elif target.driver == "sqlite":
                out[p.index]["left"].append(f"The {say} was not copied, because SQLite cannot add one to an existing table.")
            else:
                def make(conn, mapped=mapped, theirs=theirs, other=other, f=f, p=p):
                    parent = table_for(other)
                    child = sa.Table(p.ref.name, parent.metadata, *[sa.Column(c.name, c._sa) for c in p.ref.columns], schema=target._schema(p.ref.schema))
                    rule = ((f.get("options") or {}).get("ondelete") or "").upper()
                    rule = rule if rule in ("CASCADE", "SET NULL") else None
                    conn.execute(sa.schema.AddConstraint(sa.ForeignKeyConstraint([child.c[c] for c in mapped], [parent.c[c] for c in theirs],
                                                                               name=_name(f.get("name"), "fk", p.ref.name, mapped), ondelete=rule)))
                attempt(p, say, make)
    return out
