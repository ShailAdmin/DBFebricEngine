"""Compares source and target after a migration."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

from . import types as T
from .connectors import Column, Connector, TableRef
from .connectors.sql import _key

MODES = {"none", "count", "values"}
EXAMPLES = 5
MOST = 10000  # stop collecting after this many differences


def same(a: Any, b: Any, column: Column, loose: bool) -> bool:
    """Whether a source value, converted for the target, is what the target holds.

    Only differences that the target's column type cannot store are let through.
    """
    kind = column.type["kind"]
    if a is None or b is None:
        return a is b or a == "" or b == ""  # Oracle and DynamoDB keys have no empty text
    try:
        b = T.coerce(b, kind, from_json=kind == "json")
    except T.ConversionError:
        return False
    if kind == "decimal":
        scale = column.type.get("scale")
        if scale is not None and abs(a - b) <= Decimal(5).scaleb(-scale - 1):
            return True
        return a == b or loose and abs(a - b) <= abs(a) * Decimal("1e-14")
    if kind == "float":
        return a == b or a != a and b != b or abs(a - b) <= 1e-6 * max(abs(a), abs(b))
    if kind in ("datetime", "datetimetz"):
        return abs(a - b) < dt.timedelta(seconds=1)
    if kind == "time":
        day = dt.date(2000, 1, 1)
        return abs(dt.datetime.combine(day, a) - dt.datetime.combine(day, b)) < dt.timedelta(seconds=1)
    if kind in ("string", "text") and "CHAR(" in column.native.upper() and "VAR" not in column.native.upper():
        return a.rstrip() == b.rstrip()  # fixed-length columns are padded with spaces
    return a == b


def compare(rows: Iterator[list[list]], target: Connector, ref: TableRef, keys: list[str], progress: Callable[[int], None]) -> dict:
    """Look every source row up in the target by its key."""
    at = [ref.names.index(k) for k in keys]
    loose = getattr(target, "driver", "") in ("sqlite", "") or any(c.type["kind"] == "decimal" and c.type.get("scale") is None for c in ref.columns)
    missing: dict[tuple, Any] = {}
    differs: dict[tuple, tuple] = {}
    checked = 0
    with target.lookup(ref, keys) as find:
        for part in rows:
            held = {_key(r[i] for i in at): r for r in find([[r[i] for i in at] for r in part])}
            for r in part:
                key = _key(r[i] for i in at)
                missing.pop(key, None)  # when a key repeats in the source, its last row is the one that counts
                differs.pop(key, None)
                other = held.get(key)
                if other is None:
                    missing[key] = [r[i] for i in at]
                else:
                    wrong = [c.name for c, a, b in zip(ref.columns, r, other) if not same(a, b, c, loose)]
                    if wrong:
                        differs[key] = ([r[i] for i in at], wrong)
            checked += len(part)
            progress(checked)
            if len(missing) + len(differs) > MOST:
                break
    label = lambda values: ", ".join(f"{k} {T.to_text(v)[:60]}" for k, v in zip(keys, values))  # noqa: E731
    examples = [f"{label(v)} is missing" for v in list(missing.values())[:EXAMPLES]]
    examples += [f"{label(v)} differs in {', '.join(cols[:5])}" for v, cols in list(differs.values())[:EXAMPLES - len(examples)]]
    return {"checked": checked, "missing": len(missing), "different": len(differs), "examples": examples}
