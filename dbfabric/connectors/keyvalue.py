"""Redis and services that speak its protocol. Keys such as customers:17 form the table customers."""

from __future__ import annotations

import datetime as dt
import json
import re
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Iterator

import redis as driver

from .. import types as T
from .base import Column, Connector, ConnectorError, Filter, TableRef, Writer, matches, window
from .sql import _ca_file

SAMPLE = 200
KEY = "_key"
INTEGER, NUMBER = re.compile(r"-?(0|[1-9]\d{0,17})"), re.compile(r"-?(0|[1-9]\d*)\.\d+")


def _guess(text: Any) -> Any:
    """Redis only holds text, so tell the type from how the text looks."""
    if not isinstance(text, str):
        return text
    if INTEGER.fullmatch(text) and text != "-0":
        return int(text)
    if NUMBER.fullmatch(text):
        return Decimal(text)
    if text in ("true", "false"):
        return text == "true"
    if len(text) in range(10, 36) and text[4:5] == "-" and text[7:8] == "-":
        try:
            return dt.date.fromisoformat(text) if len(text) == 10 else dt.datetime.fromisoformat(text)
        except ValueError:
            pass
    return text


def _type(values: list[Any]) -> dict:
    seen = [_guess(v) for v in values if v is not None]
    stamps = [v for v in seen if isinstance(v, dt.datetime)]
    if stamps and len(stamps) == len(seen):
        return {"kind": "datetimetz" if all(v.tzinfo for v in stamps) else "datetime"}
    return T.infer(seen) if len({type(v) for v in seen}) == 1 or all(isinstance(v, (int, Decimal)) and not isinstance(v, bool) for v in seen) else {"kind": "text"}


def _text(v: bytes) -> Any:
    try:
        return v.decode()
    except UnicodeDecodeError:
        return v


def _store(v: Any) -> bytes:
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    return (T.json_default(v) if isinstance(v, (dt.datetime, dt.date, dt.time)) else T.to_text(v)).encode()


class RedisConnector(Connector):
    transactional = False
    can_sort = False
    open_ended = True
    needs_key = True

    def __init__(self, config: dict, purpose: str = "job"):
        super().__init__(config, purpose)
        tls = config.get("tls", "auto")
        args: dict[str, Any] = {"host": config["host"], "port": int(config["port"]), "username": config.get("username") or None, "password": config.get("password") or None,
                                "socket_connect_timeout": 10, "socket_timeout": 30 if purpose == "api" else 120}
        if tls in ("require", "verify"):
            args.update(ssl=True, ssl_cert_reqs="required" if tls == "verify" else "none", ssl_check_hostname=tls == "verify", ssl_ca_certs=_ca_file(config) if tls == "verify" else None)
        self.client = driver.RedisCluster(**args) if config.get("cluster") else driver.Redis(**args, db=int(config.get("database") or 0))

    def close(self) -> None:
        self.client.close()

    def version(self) -> str:
        self.client.ping()
        info = self.client.info("server")
        info = next(iter(info.values())) if self.config.get("cluster") else info
        return str(info.get("valkey_version") or info.get("redis_version") or "connected")

    def schemas(self) -> list[str]:
        return ["keys"]

    def default_schema(self) -> str:
        return "keys"

    def tables(self, schema) -> list[dict]:
        names = set()
        for i, key in enumerate(self.client.scan_iter(count=1000)):
            head, colon, _ = _text(key).partition(":") if isinstance(_text(key), str) else ("", "", "")
            if colon and head:
                names.add(head)
            if i >= 200000:
                break
        return [{"name": n, "kind": "table"} for n in sorted(names)]

    def _keys(self, table: str) -> Iterator[bytes]:
        safe = re.sub(r"([\\*?\[\]])", r"\\\1", table)
        last: set = set()
        for key in self.client.scan_iter(match=f"{safe}:*", count=1000):
            if key not in last:  # a scan may hand out a key twice
                last.add(key)
                yield key

    def _items(self, table: str, keys: Iterator[bytes] | None = None) -> Iterator[dict]:
        group: list[bytes] = []

        def load() -> Iterator[dict]:
            pipe = self.client.pipeline(transaction=False)
            for k in group:
                pipe.type(k)
            kinds = pipe.execute()
            pipe = self.client.pipeline(transaction=False)
            for k, kind in zip(group, kinds):
                pipe.hgetall(k) if kind == b"hash" else pipe.get(k) if kind == b"string" else pipe.exists(k)
            for k, kind, v in zip(group, kinds, pipe.execute()):
                name = {KEY: _text(k)}
                if kind == b"hash" and v:
                    yield name | {str(_text(f)): _text(x) for f, x in v.items()}
                elif kind == b"string" and v is not None:
                    text = _text(v)
                    try:
                        doc = json.loads(text) if isinstance(text, str) and text[:1] == "{" else None
                    except ValueError:
                        doc = None
                    yield name | (doc if doc is not None else {"value": text})
        for key in keys if keys is not None else self._keys(table):
            group.append(key)
            if len(group) >= 500:
                yield from load()
                group = []
        if group:
            yield from load()

    def _columns(self, schema, table) -> list[Column]:
        items = []
        for item in self._items(table, (k for k, _ in zip(self._keys(table), range(SAMPLE)))):
            items.append(item)
        if not items:
            raise ConnectorError(f"There are no keys that start with “{table}:”.")
        names = list(dict.fromkeys(n for i in items for n in i if n != KEY))
        # When the key repeats a field, as in customers:17 with id 17, that field is the row's own key.
        own: tuple = next((t for t in [(n,) for n in names] + [(a, b) for a in names for b in names if a != b][:200]
                           if all(all(i.get(n) not in (None, "") for n in t) and _store(i[KEY]) == self._name(table, [i[n] for n in t]) for i in items)), (KEY,))
        out = [Column(KEY, {"kind": "text"}, native="key", nullable=False, pk=own == (KEY,), auto=True)]
        return out + [Column(n, _type([i.get(n) for i in items]), native="field", pk=n in own, nullable=n not in own) for n in names]

    @staticmethod
    def _name(table: str, values: list) -> bytes:
        return b":".join([table.encode(), *(_store(v) for v in values)])

    @staticmethod
    def _shape(info: list[Column], names: list[str]):
        """Rows come back as text. Give the values the type of their column where they fit it."""
        kinds = {c.name: c.type["kind"] for c in info}

        def one(name: str, v: Any) -> Any:
            if isinstance(v, (str, bytes)) and kinds.get(name, "text") not in ("text", "string"):
                try:
                    return T.coerce(v, kinds[name])
                except T.ConversionError:
                    pass
            return v
        return lambda item: tuple(one(n, item.get(n)) for n in names)

    def _own(self, schema, table) -> list[str]:
        return [c.name for c in self.columns(schema, table) if c.pk]

    def read(self, schema, table, columns, *, filters=(), order=(), limit=None, offset=0, batch=1000):
        if order:
            raise ConnectorError("Redis cannot sort results. Remove the sort order.")
        known = {c.name for c in self.columns(schema, table)}
        filters = self.typed_filters(schema, table, [f for f in filters if f.column in known]) + [f for f in filters if f.column not in known]
        own = self._own(schema, table)
        one = next((f for f in filters if f.op == "eq" and f.column in (KEY, *(own if len(own) == 1 else ()))), None)
        name = None if one is None else _store(one.value) if one.column == KEY else self._name(table, [one.value])
        items = self._items(table, iter([name]) if name and name.startswith(table.encode() + b":") else None)
        shape = self._shape(self.columns(schema, table), columns)
        tested = self._shape(self.columns(schema, table), [f.column for f in filters])
        return window((shape(i) for i in items if all(matches(v, f) for v, f in zip(tested(i), filters))), limit, offset, batch)

    def count(self, schema, table, filters=()) -> int:
        if not filters:
            return sum(1 for _ in self._keys(table))
        return sum(len(p) for p in self.read(schema, table, [KEY], filters=filters))

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]):
        shape = self._shape(table.columns, table.names)

        def find(wanted: list[list]) -> list[tuple]:
            if keys == [KEY] or keys == self._own(table.schema, table.name):
                names = [_store(w[0]) if keys == [KEY] else self._name(table.name, w) for w in wanted]
                return [shape(i) for i in self._items(table.name, iter(dict.fromkeys(names)))]
            want = {tuple(_store(v) for v in w) for w in wanted}
            return [shape(i) for i in self._items(table.name) if tuple(_store(i.get(k)) if i.get(k) is not None else None for k in keys) in want]
        yield find

    def create_table(self, table: TableRef) -> None:
        if not any(c.pk for c in table.columns):
            raise ConnectorError(f"Mark the key column of {table.name} in the mapping. It becomes part of each Redis key.")
        self._column_cache[(table.schema, table.name)] = (float("inf"), [Column(KEY, {"kind": "text"}, native="key", nullable=False, auto=True), *table.columns])

    def columns(self, schema, table, fresh=False):
        try:
            return super().columns(schema, table, fresh)
        except ConnectorError:
            made = self._column_cache.get((schema, table))
            if made and made[0] == float("inf"):  # a new table has no keys until its first row
                return made[1]
            raise

    @contextmanager
    def writer(self):
        yield RedisWriter(self)


class RedisWriter(Writer):
    def __init__(self, owner: RedisConnector):
        self.owner = owner

    def clear(self, ref: TableRef) -> None:
        group = []
        for key in self.owner._keys(ref.name):
            group.append(key)
            if len(group) >= 500:
                self._drop(group)
                group = []
        self._drop(group)

    def _drop(self, keys: list[bytes]) -> None:
        pipe = self.owner.client.pipeline(transaction=False)
        for k in keys:
            pipe.unlink(k)
        pipe.execute()

    def insert(self, ref: TableRef, rows: list[list]) -> None:
        self.upsert(ref, rows, [KEY] if KEY in ref.names else [c.name for c in ref.columns if c.pk])

    def upsert(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        if not keys:
            raise ConnectorError(f"Mark the key column of {ref.name} in the mapping. It becomes part of each Redis key.")
        pos = [ref.names.index(k) for k in keys]
        pipe = self.owner.client.pipeline(transaction=False)
        for r in rows:
            if any(r[p] is None or r[p] == "" for p in pos):
                raise ConnectorError(f"A row for {ref.name} has an empty key ({', '.join(keys)}), which Redis needs for its name.")
            name = _store(r[pos[0]]) if keys == [KEY] else self.owner._name(ref.name, [r[p] for p in pos])
            if keys == [KEY] and not name.startswith(ref.name.encode() + b":"):
                raise ConnectorError(f"The key {name.decode(errors='replace')} does not start with “{ref.name}:”.")
            fields = {n: _store(v) for n, v in zip(ref.names, r) if v is not None and n != KEY}
            gone = [n for n, v in zip(ref.names, r) if v is None and n != KEY]
            if gone:
                pipe.hdel(name, *gone)
            if fields:
                pipe.hset(name, mapping=fields)
        pipe.execute()

    def delete(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        if keys != [KEY] and keys != self.owner._own(ref.schema, ref.name):
            raise ConnectorError("Redis finds rows by their key only.")
        self._drop([_store(r[0]) if keys == [KEY] else self.owner._name(ref.name, r) for r in rows])
