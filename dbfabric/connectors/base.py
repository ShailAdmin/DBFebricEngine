from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Iterator

from .. import types as T


class ConnectorError(Exception):
    """A problem worth showing to the person using the app, in plain words."""


@dataclass
class Column:
    name: str
    type: dict
    native: str = ""
    nullable: bool = True
    pk: bool = False
    auto: bool = False

    def as_dict(self) -> dict:
        d = asdict(self)
        d["label"] = T.describe(self.type)
        return d


@dataclass
class Filter:
    column: str
    op: str
    value: Any = None


OPS = {
    "eq", "ne", "gt", "gte", "lt", "lte", "in", "contains", "starts_with", "is_null", "not_null",
}
NO_VALUE_OPS = {"is_null", "not_null"}


@dataclass
class TableRef:
    """A target table with the columns a load will write."""

    schema: str | None
    name: str
    columns: list[Column] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.columns]


class Writer:
    """Writes to tables. Used as a unit of work: commit or roll back at the end."""

    def clear(self, table: TableRef) -> None:
        raise NotImplementedError

    def insert(self, table: TableRef, rows: list[list]) -> None:
        raise NotImplementedError

    def upsert(self, table: TableRef, rows: list[list], keys: list[str]) -> None:
        raise NotImplementedError

    def finish(self, table: TableRef) -> None:
        """Called once a table has been fully loaded, before the commit."""


class Connector:
    """What every kind of database has to be able to do."""

    transactional = True   # a failed load leaves the target as it was
    supports_sql = False   # free-form SELECT statements can back an endpoint
    can_sort = True
    needs_key = False      # new tables cannot be created without a key
    open_ended = False     # takes any field, whether or not a sample of the rows shows it

    def __init__(self, config: dict, purpose: str = "job"):
        self.config = config
        self.purpose = purpose
        self._column_cache: dict = {}

    def version(self) -> str:
        raise NotImplementedError

    def schemas(self) -> list[str]:
        raise NotImplementedError

    def default_schema(self) -> str | None:
        return None

    def tables(self, schema: str | None) -> list[dict]:
        raise NotImplementedError

    def _columns(self, schema: str | None, table: str) -> list[Column]:
        raise NotImplementedError

    def columns(self, schema: str | None, table: str, fresh: bool = False) -> list[Column]:
        key = (schema, table)
        hit = self._column_cache.get(key)
        if hit and not fresh and time.monotonic() - hit[0] < 60:
            return hit[1]
        cols = self._columns(schema, table)
        self._column_cache[key] = (time.monotonic(), cols)
        return cols

    def references(self, schema: str | None, table: str) -> set[str]:
        """Names of tables in the same schema that this table points to."""
        return set()

    def read(self, schema: str | None, table: str, columns: list[str], *,
             filters: list[Filter] = (), order: list[tuple[str, bool]] = (),
             limit: int | None = None, offset: int = 0, batch: int = 1000) -> Iterator[list[tuple]]:
        raise NotImplementedError

    def count(self, schema: str | None, table: str, filters: list[Filter] = ()) -> int:
        raise NotImplementedError

    def highest(self, schema: str | None, table: str, column: str, filters: list[Filter] = ()) -> Any:
        """The largest value in a column. Stores that cannot look it up read the column."""
        values = (r[0] for part in self.read(schema, table, [column], filters=filters) for r in part if r[0] is not None)
        return max(values, default=None)

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]) -> Iterator[Callable[[list[list]], list[tuple]]]:
        """Gives a function that finds rows by their keys, with the columns of `table`."""
        raise NotImplementedError
        yield

    def query(self, sql: str, params: dict[str, tuple[str, Any]], limit: int, offset: int) -> tuple[list[str], list[tuple]]:
        raise ConnectorError("This database does not accept SQL here.")

    def create_table(self, table: TableRef) -> None:
        raise NotImplementedError

    @contextmanager
    def writer(self) -> Iterator[Writer]:
        raise NotImplementedError
        yield

    def close(self) -> None:
        pass

    # ---- shared helpers -------------------------------------------------
    def typed_filters(self, schema: str | None, table: str, filters: list[Filter]) -> list[Filter]:
        """Check the filter columns exist and convert values to their types."""
        if not filters:
            return []
        by_name = {c.name: c for c in self.columns(schema, table)}
        out = []
        for f in filters:
            col = by_name.get(f.column)
            if col is None:
                raise ConnectorError(f"Column “{f.column}” does not exist in {table}.")
            if f.op not in OPS:
                raise ConnectorError(f"Unknown comparison “{f.op}”.")
            out.append(Filter(f.column, f.op, self._filter_value(col, f)))
        return out

    def _filter_value(self, col: Column, f: Filter) -> Any:
        if f.op in NO_VALUE_OPS:
            return None
        if f.op in ("contains", "starts_with"):
            return str(f.value)
        kind = col.type["kind"]
        kind = "text" if kind in ("string", "json") else kind
        try:
            if f.op == "in":
                items = f.value if isinstance(f.value, list) else [p.strip() for p in str(f.value).split(",")]
                return [T.coerce(i, kind) for i in items if i != ""]
            if kind in ("integer", "decimal") and str(f.value).lower() in ("true", "false"):
                return int(str(f.value).lower() == "true")  # engines without a boolean type use 0 and 1
            return T.coerce(f.value, kind)
        except T.ConversionError as exc:
            raise ConnectorError(f"The value for “{f.column}” does not fit: {exc}.") from None


def matches(value: Any, f: Filter) -> bool:
    """Evaluate one filter in Python, for stores that cannot do it themselves."""
    if f.op == "is_null":
        return value is None
    if f.op == "not_null":
        return value is not None
    if value is None:
        return False
    if f.op in ("contains", "starts_with"):
        text, needle = T.to_text(value).lower(), f.value.lower()
        return needle in text if f.op == "contains" else text.startswith(needle)
    if f.op == "in":
        return any(matches(value, Filter(f.column, "eq", item)) for item in f.value)
    left, right = value, f.value
    if type(left) is not type(right):
        if isinstance(right, str):
            left = T.to_text(left)
        else:
            try:
                left = T.coerce(left, T.infer([right])["kind"])
            except T.ConversionError:
                return f.op == "ne"
    try:
        return {
            "eq": lambda: left == right, "ne": lambda: left != right,
            "gt": lambda: left > right, "gte": lambda: left >= right,
            "lt": lambda: left < right, "lte": lambda: left <= right,
        }[f.op]()
    except TypeError:
        return False


def window(rows: Iterator[tuple], limit: int | None, offset: int, batch: int) -> Iterator[list[tuple]]:
    """Apply offset and limit to a row stream and hand it out in batches."""
    out: list[tuple] = []
    sent = 0
    for i, row in enumerate(rows):
        if i < offset:
            continue
        if limit is not None and sent >= limit:
            break
        out.append(row)
        sent += 1
        if len(out) >= batch:
            yield out
            out = []
    if out:
        yield out
