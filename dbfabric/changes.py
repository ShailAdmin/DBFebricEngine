"""Copying only the rows that are new or changed since the last run.

Each table remembers a mark: the highest value of one column that has been copied.
A run reads the rows above the mark, up to the highest value at the moment it starts,
so rows that arrive while it runs are left for the next run and none is skipped.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from decimal import Decimal
from typing import Any

from . import types as T
from .connectors import Column, Connector, Filter
from .store import Store

KINDS = ("integer", "decimal", "date", "datetime", "datetimetz")
OVERLAP = dt.timedelta(minutes=5)  # rows saved late by a slow transaction are still picked up
TICK = dt.timedelta(milliseconds=10)  # drivers round fractions of a second, so aim just past the highest value


def signature(row: dict, spec: dict, table: dict, column: str) -> str:
    """Changes when the mark no longer describes what is in the target."""
    parts = [row["source_id"], spec.get("source_schema"), table["source"], column, row["target_id"], spec.get("target_schema"), table.get("target") or table["source"], table.get("filters") or []]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def load(store: Store, mid: int, source: str, sign: str) -> dict | None:
    row = store.one("SELECT value, updated FROM marks WHERE migration_id=? AND source=? AND signature=?", mid, source, sign)
    return {"value": row["value"], "updated": row["updated"]} if row else None


def save(store: Store, mid: int, source: str, sign: str, value: str | None) -> None:
    store.run("INSERT INTO marks(migration_id, source, signature, value, updated) VALUES (?,?,?,?,?) "
              "ON CONFLICT(migration_id, source) DO UPDATE SET signature=excluded.signature, value=excluded.value, updated=excluded.updated", mid, source, sign, value, time.time())


def passes(source: Connector, schema: str | None, table: str, column: Column, filters: list[Filter], mode: str, mark: dict | None, ahead: bool = True) -> tuple[list[list[Filter]], str | None, str | None]:
    """The reads that make up this run, the new mark, and a note for the person."""
    kind, name = column.type["kind"], column.name
    note, limit = None, []
    if kind in ("date", "datetime", "datetimetz"):
        # One row dated 2099 would otherwise hide everything saved until then.
        edge = dt.datetime.now(dt.UTC) + dt.timedelta(days=1)
        edge = edge.date() if kind == "date" else edge.replace(microsecond=0, tzinfo=edge.tzinfo if kind == "datetimetz" else None)
        limit = [Filter(name, "lte", edge.isoformat())]
        late = source.count(schema, table, [*filters, Filter(name, "gt", edge.isoformat())]) if ahead else 0
        if late:
            note = f"{late:,} rows were left out because their {name} is in the future."
    high = source.highest(schema, table, name, [*filters, *limit])
    last = mark["value"] if mark else None
    if high is None:
        bound = last
    else:
        high = T.coerce(high, kind)
        if kind in ("datetime", "datetimetz"):
            high = high + TICK
            high = high.replace(microsecond=high.microsecond // 1000 * 1000)
        if last is not None:
            high = max(high, T.coerce(last, kind))
        bound = format(high, "f") if isinstance(high, Decimal) else high.isoformat() if hasattr(high, "isoformat") else str(high)
    out: list[list[Filter]] = []
    if bound is not None:
        step = [*filters]
        if last is not None:
            low: Any = T.coerce(last, kind)
            if mode == "append":
                step.append(Filter(name, "gt", last))
            else:
                low = low - OVERLAP if kind in ("datetime", "datetimetz") else low
                step.append(Filter(name, "gte", low.isoformat() if hasattr(low, "isoformat") else str(low)))
        out.append([*step, Filter(name, "lte", bound)])
    if mark is None and column.nullable:
        out.append([*filters, Filter(name, "is_null")])  # rows without a value can only be copied once
    return out, bound, note
