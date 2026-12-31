"""Changing values on their way from one database to another."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
from typing import Any

from . import types as T
from .connectors import Column, ConnectorError

BRACES = re.compile(r"\{([^{}]+)\}")
TEXT = ("string", "text")
# What each change needs, and whether different values stay different.
DOES = {"mask": False, "email": False, "hash": True, "empty": False, "fixed": False, "fill": True, "replace": True, "template": True, "trim": True, "upper": True, "lower": True, "year": False}


def check(change: dict, column: Column, known: dict[str, Column]) -> None:
    """Refuse a change that could not work, in words."""
    do, name = change.get("do"), column.name
    if do not in DOES:
        raise ConnectorError(f"{name}: unknown change “{do}”.")
    if do == "mask":
        keep = change.get("keep", 0)
        if isinstance(keep, bool) or not isinstance(keep, int) or not 0 <= keep <= 20:
            raise ConnectorError(f"{name}: the number of characters to keep has to be from 0 to 20.")
    if do in ("fixed", "fill") and not isinstance(change.get("value"), str):
        raise ConnectorError(f"{name}: enter the value to write.")
    if do == "replace":
        pairs = change.get("pairs")
        if not isinstance(pairs, list) or not pairs or any(not isinstance(p, dict) or not isinstance(p.get("from"), str) or not isinstance(p.get("to"), str) for p in pairs):
            raise ConnectorError(f"{name}: enter at least one value to replace.")
    if do == "template":
        if not isinstance(change.get("text"), str) or not reads(change):
            raise ConnectorError(f"{name}: write column names in braces, such as {{first_name}} {{last_name}}.")
        for n in reads(change):
            if n not in known:
                raise ConnectorError(f"{name}: there is no column called {n} to combine.")
    if do in ("trim", "upper", "lower") and column.type["kind"] not in TEXT:
        raise ConnectorError(f"{name} is not text, so its letters cannot be changed.")
    if do == "year" and column.type["kind"] not in ("date", "datetime", "datetimetz"):
        raise ConnectorError(f"{name} is not a date.")


def reads(change: dict | None) -> list[str]:
    return BRACES.findall(change.get("text") or "") if change and change.get("do") == "template" else []


def result_type(change: dict, before: dict) -> dict:
    """The type of the changed value, which a new column in the target gets."""
    do = change["do"]
    if do == "hash":
        return {"kind": "string", "length": 64}
    if do in ("mask", "email"):
        return before if before["kind"] in TEXT else {"kind": "text"}
    if do == "template":
        return {"kind": "text"}
    if before["kind"] == "string" and before.get("length"):
        return before | {"length": max([before["length"], *map(len, writes(change))])}
    return before


def writes(change: dict) -> list[str]:
    """The fixed values a change can put in the target."""
    return [p["to"] for p in change["pairs"]] if change["do"] == "replace" else [change["value"]] if change["do"] in ("fixed", "fill") else []


def apply(change: dict, value: Any, row: dict[str, Any], secret: bytes) -> Any:
    do = change["do"]
    if do == "empty":
        return None
    if do == "fixed":
        return change["value"]
    if do == "template":
        return BRACES.sub(lambda m: "" if row[m.group(1)] is None else T.to_text(row[m.group(1)]), change["text"]).strip()
    if value is None:
        return change["value"] if do == "fill" else None
    if do == "fill":
        return value
    if do == "year":
        if isinstance(value, str):
            value = dt.datetime.fromisoformat(value)
        value = value.replace(month=1, day=1)
        return value.replace(hour=0, minute=0, second=0, microsecond=0) if isinstance(value, dt.datetime) else value
    text = T.to_text(value)
    if do == "replace":
        return next((p["to"] for p in change["pairs"] if p["from"] == text), value)
    if do == "mask":
        keep = change.get("keep", 0)
        return "*" * len(text) if len(text) <= keep or not keep else "*" * (len(text) - keep) + text[-keep:]
    if do == "email":
        who, at, where = text.rpartition("@")
        return (who[0] + "*" * (len(who) - 1) if len(who) > 1 else "*" * len(who)) + at + where if at else "*" * len(text)
    if do == "hash":  # keyed, so that nobody can find a phone number by hashing all of them
        return hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()
    return {"trim": text.strip, "upper": text.upper, "lower": text.lower}[do]()
