"""One neutral type system that every engine is translated to and from.

A column type is a small dict: {"kind": "decimal", "precision": 10, "scale": 2}.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

KINDS = [
    "integer", "decimal", "float", "boolean", "string", "text", "date", "time",
    "datetime", "datetimetz", "binary", "json", "uuid",
]

UTC = dt.timezone.utc


class ConversionError(ValueError):
    pass


def describe(t: dict) -> str:
    kind = {"datetime": "timestamp", "datetimetz": "timestamp + zone"}.get(t["kind"], t["kind"])
    if kind == "string" and t.get("length"):
        return f"string({t['length']})"
    if kind == "decimal" and t.get("precision"):
        return f"decimal({t['precision']},{t.get('scale') or 0})"
    return kind


def json_default(value: Any) -> Any:
    """Turn database values into something JSON can hold."""
    if isinstance(value, dt.datetime):
        text = value.isoformat()
        return text[:-6] + "Z" if text.endswith("+00:00") else text
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode()
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if isinstance(value, Decimal):  # only reached by the standard json module
        return int(value) if value == value.to_integral_value() else float(value)
    return str(value)


def _to_int(v: Any) -> int:
    if isinstance(v, (bytes, bytearray)):
        return int.from_bytes(v, "big")
    if isinstance(v, str):
        v = Decimal(v.strip())
    number = int(v)
    if number != v:
        raise ConversionError("it has a fractional part")
    return number


def _to_bool(v: Any) -> bool:
    if isinstance(v, (bytes, bytearray)):
        return any(v)
    if isinstance(v, str):
        low = v.strip().lower()
        if low in ("1", "t", "true", "y", "yes", "on"):
            return True
        if low in ("0", "f", "false", "n", "no", "off"):
            return False
        raise ConversionError("it is not a yes/no value")
    if v in (0, 1):
        return bool(v)
    raise ConversionError("it is not a yes/no value")


def _to_datetime(v: Any) -> dt.datetime:
    if isinstance(v, dt.datetime):
        # Some drivers return subclasses (pandas, Cassandra); normalise them.
        return v
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    if isinstance(v, str):
        return dt.datetime.fromisoformat(v.strip())
    if hasattr(v, "date") and callable(v.date):
        return _to_datetime(v.date())
    raise ConversionError("it is not a date and time")


def _to_time(v: Any) -> dt.time:
    if isinstance(v, dt.datetime):
        return v.time()
    if isinstance(v, dt.time):
        return v
    if isinstance(v, dt.timedelta):
        if not dt.timedelta(0) <= v < dt.timedelta(days=1):
            raise ConversionError("it is outside a single day")
        return (dt.datetime.min + v).time()
    if isinstance(v, str):
        return dt.time.fromisoformat(v.strip())
    if hasattr(v, "time") and callable(v.time):
        return v.time()
    raise ConversionError("it is not a time")


def to_text(v: Any) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, (dict, list, tuple, set)):
        return json.dumps(v, default=json_default, ensure_ascii=False)
    if isinstance(v, (bytes, bytearray, memoryview)):
        raw = bytes(v)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.hex()
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    return str(v)


def coerce(value: Any, kind: str, max_length: int | None = None, from_json: bool = False) -> Any:
    """Convert a value read from one engine into what `kind` expects.

    `from_json` says the value is already-decoded JSON, so the string "5" is
    the text 5 and not a number, and it needs its quotes when stored as text.
    """
    if value is None:
        return None
    if from_json and kind == "json":
        return json.loads(json.dumps(value, default=json_default))
    if from_json and kind in ("string", "text"):
        value = json.dumps(value, default=json_default, ensure_ascii=False)
    if isinstance(value, memoryview):
        value = bytes(value)
    try:
        if kind == "integer":
            return _to_int(value)
        if kind == "decimal":
            if isinstance(value, Decimal):
                return value
            if isinstance(value, float):
                return Decimal(repr(value))
            if isinstance(value, (bytes, bytearray)):
                return Decimal(int.from_bytes(value, "big"))
            return Decimal(str(value).strip()) if not isinstance(value, bool) else Decimal(int(value))
        if kind == "float":
            return float(value)
        if kind == "boolean":
            return _to_bool(value)
        if kind in ("string", "text"):
            text = to_text(value)
            if max_length and len(text) > max_length:
                raise ConversionError(f"it has {len(text)} characters and the column holds {max_length}")
            return text
        if kind == "date":
            if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
                return value
            return _to_datetime(value).date()
        if kind == "time":
            return _to_time(value)
        if kind == "datetime":
            stamp = _to_datetime(value)
            return stamp.astimezone(UTC).replace(tzinfo=None) if stamp.tzinfo else stamp
        if kind == "datetimetz":
            stamp = _to_datetime(value)
            return stamp.astimezone(UTC) if stamp.tzinfo else stamp.replace(tzinfo=UTC)
        if kind == "binary":
            return value.encode() if isinstance(value, str) else bytes(value)
        if kind == "json":
            if isinstance(value, (str, bytes, bytearray)):
                try:
                    return json.loads(value)
                except ValueError:
                    return to_text(value)
            return json.loads(json.dumps(value, default=json_default))
        if kind == "uuid":
            if isinstance(value, uuid.UUID):
                return value
            if isinstance(value, (bytes, bytearray)):
                return uuid.UUID(bytes=bytes(value))
            return uuid.UUID(str(value))
    except ConversionError as exc:
        raise ConversionError(f"cannot store {_sample(value)} as {kind}: {exc}") from None
    except (ValueError, TypeError, InvalidOperation, OverflowError):
        raise ConversionError(f"cannot store {_sample(value)} as {kind}") from None
    return value


def _sample(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def infer(values: list[Any]) -> dict:
    """Work out a column type from sampled values (document and key-value stores)."""
    kinds = set()
    longest = 0
    for v in values:
        if v is None:
            continue
        if isinstance(v, bool):
            kinds.add("boolean")
        elif isinstance(v, int):
            kinds.add("integer")
        elif isinstance(v, Decimal):
            kinds.add("integer" if v == v.to_integral_value() and abs(v) < 2**63 else "decimal")
        elif isinstance(v, float):
            kinds.add("float")
        elif isinstance(v, dt.datetime):
            kinds.add("datetimetz")
        elif isinstance(v, dt.date):
            kinds.add("date")
        elif isinstance(v, uuid.UUID):
            kinds.add("uuid")
        elif isinstance(v, (bytes, bytearray, memoryview)):
            kinds.add("binary")
        elif isinstance(v, (dict, list, set, tuple)):
            kinds.add("json")
        else:
            kinds.add("text")
            longest = max(longest, len(str(v)))
    if not kinds:
        return {"kind": "text"}
    if len(kinds) == 1:
        kind = kinds.pop()
        return {"kind": "integer", "bits": 64} if kind == "integer" else {"kind": kind}
    if kinds == {"integer", "decimal"}:
        return {"kind": "decimal"}
    if kinds <= {"integer", "decimal", "float"}:
        return {"kind": "float"}
    return {"kind": "text"}
