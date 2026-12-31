"""Apache Cassandra and compatible services."""

from __future__ import annotations

import datetime as dt
import ssl
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Iterator

from cassandra.auth import PlainTextAuthProvider
from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile
from cassandra.concurrent import execute_concurrent_with_args
from cassandra.policies import DCAwareRoundRobinPolicy, TokenAwarePolicy
from cassandra.util import Date, OrderedMapSerializedKey, SortedSet, Time

from .. import types as T
from .base import Column, Connector, ConnectorError, Filter, TableRef, Writer, matches, window
from .sql import _ca_file

SYSTEM = {"system", "system_auth", "system_distributed", "system_schema", "system_traces", "system_views",
          "system_virtual_schema", "system_schema_mcs", "system_multiregion_info"}
READ = {
    "int": {"kind": "integer", "bits": 32}, "smallint": {"kind": "integer", "bits": 16}, "tinyint": {"kind": "integer", "bits": 16},
    "bigint": {"kind": "integer", "bits": 64}, "counter": {"kind": "integer", "bits": 64}, "varint": {"kind": "decimal"},
    "decimal": {"kind": "decimal"}, "float": {"kind": "float"}, "double": {"kind": "float"}, "boolean": {"kind": "boolean"},
    "date": {"kind": "date"}, "time": {"kind": "time"}, "timestamp": {"kind": "datetimetz"}, "uuid": {"kind": "uuid"},
    "timeuuid": {"kind": "uuid"}, "blob": {"kind": "binary"},
}
CREATE = {
    "integer": "bigint", "decimal": "decimal", "float": "double", "boolean": "boolean", "string": "text", "text": "text",
    "date": "date", "time": "time", "datetime": "timestamp", "datetimetz": "timestamp", "binary": "blob", "json": "text", "uuid": "uuid",
}


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _plain(v: Any) -> Any:
    if isinstance(v, Date):
        return v.date()
    if isinstance(v, dt.datetime):
        return v.replace(tzinfo=dt.timezone.utc)  # stored in UTC, returned without saying so
    if isinstance(v, Time):
        return v.time()
    if isinstance(v, (SortedSet, set, frozenset, list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, (dict, OrderedMapSerializedKey)):
        return {T.to_text(k): _plain(x) for k, x in v.items()}
    return v


class CassandraConnector(Connector):
    transactional = False
    can_sort = False
    needs_key = True

    def __init__(self, config: dict, purpose: str = "job"):
        super().__init__(config, purpose)
        options: dict[str, Any] = {}
        if config.get("username"):
            options["auth_provider"] = PlainTextAuthProvider(config["username"], config.get("password") or "")
        tls = config.get("tls", "auto")
        if tls in ("require", "verify"):
            ctx = ssl.create_default_context(cafile=_ca_file(config))
            if tls == "require":
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            options["ssl_context"] = ctx
        profile = ExecutionProfile(
            load_balancing_policy=TokenAwarePolicy(DCAwareRoundRobinPolicy(local_dc=config["datacenter"])), request_timeout=30)
        self.cluster = Cluster([h.strip() for h in config["host"].split(",") if h.strip()], port=int(config.get("port") or 9042),
                               execution_profiles={EXEC_PROFILE_DEFAULT: profile}, connect_timeout=10, **options)
        self._session = None

    @property
    def session(self):
        if self._session is None:
            self._session = self.cluster.connect()
        return self._session

    def close(self) -> None:
        self.cluster.shutdown()

    def version(self) -> str:
        return self.session.execute("select release_version from system.local").one()[0]

    def schemas(self) -> list[str]:
        self.session
        return sorted(k for k in self.cluster.metadata.keyspaces if k not in SYSTEM)

    def default_schema(self) -> str | None:
        return (self.schemas() or [None])[0]

    def tables(self, schema) -> list[dict]:
        self.session
        self.cluster.refresh_schema_metadata()
        space = self.cluster.metadata.keyspaces.get(schema or self.default_schema())
        if space is None:
            raise ConnectorError(f"There is no keyspace called “{schema}”.")
        return [{"name": n, "kind": "table"} for n in sorted(space.tables)] + [{"name": n, "kind": "view"} for n in sorted(space.views)]

    def _meta(self, schema, table):
        self.session
        space = self.cluster.metadata.keyspaces.get(schema or self.default_schema())
        meta = space and (space.tables.get(table) or space.views.get(table))
        if not meta:
            self.cluster.refresh_schema_metadata()
            space = self.cluster.metadata.keyspaces.get(schema or self.default_schema())
            meta = space and (space.tables.get(table) or space.views.get(table))
        if not meta:
            raise ConnectorError(f"There is no table called “{table}”.")
        return meta

    def _columns(self, schema, table) -> list[Column]:
        meta = self._meta(schema, table)
        keys = [c.name for c in meta.primary_key]
        cols = []
        for name, c in meta.columns.items():
            t = str(c.cql_type)
            base = t.removeprefix("frozen<")
            kind = {"kind": "json"} if base.startswith(("list", "set", "map", "tuple", "vector")) else READ.get(t, {"kind": "text"})
            cols.append(Column(name, dict(kind), native=t, nullable=name not in keys, pk=name in keys))
        return sorted(cols, key=lambda c: keys.index(c.name) if c.pk else len(keys))

    def _rows(self, schema, table, columns: list[str], filters: list[Filter], batch: int) -> Iterator[tuple]:
        """Look up by partition key when possible; check everything else here."""
        meta = self._meta(schema, table)
        space = schema or self.default_schema()
        typed = self.typed_filters(schema, table, filters)
        names = list(dict.fromkeys([*columns, *(f.column for f in typed)]))
        cql = f"SELECT {', '.join(map(_q, names))} FROM {_q(space)}.{_q(table)}"
        by_key = {f.column: f for f in typed if f.op == "eq"}
        values = []
        parts = [c.name for c in meta.partition_key]
        if all(p in by_key for p in parts):
            cql += " WHERE " + " AND ".join(f"{_q(p)} = ?" for p in parts)
            values = [by_key[p].value for p in parts]
        stmt = self.session.prepare(cql)
        stmt.fetch_size = batch
        for row in self.session.execute(stmt, values):
            plain = [_plain(v) for v in row]
            if all(matches(plain[names.index(f.column)], f) for f in typed):
                yield tuple(plain[:len(columns)])

    def read(self, schema, table, columns, *, filters=(), order=(), limit=None, offset=0, batch=1000):
        if order:
            raise ConnectorError("Cassandra cannot sort results freely. Remove the sort order.")
        return window(self._rows(schema, table, columns, list(filters), batch), limit, offset, batch)

    def count(self, schema, table, filters=()) -> int:
        key = self._meta(schema, table).primary_key[0].name
        return sum(1 for _ in self._rows(schema, table, [key], list(filters), 5000))

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]):
        stmt = self.session.prepare(f"SELECT {', '.join(map(_q, table.names))} FROM {_q(table.schema or self.default_schema())}.{_q(table.name)} "
                                    f"WHERE {' AND '.join(f'{_q(k)} = ?' for k in keys)}")
        only = TableRef(table.schema, table.name, [next(c for c in table.columns if c.name == k) for k in keys])
        shape = CassandraWriter(self)._shape

        def find(wanted: list[list]) -> list[tuple]:
            found = execute_concurrent_with_args(self.session, stmt, [shape(only, w) for w in wanted], concurrency=64)
            return [tuple(_plain(v) for v in row) for _, result in found for row in result]
        yield find

    def create_table(self, table: TableRef) -> None:
        keys = [c.name for c in table.columns if c.pk]
        if not keys:
            raise ConnectorError(f"Cassandra tables need a key, and {table.name} has none. Mark the key columns in the mapping.")
        cols = ", ".join(f"{_q(c.name)} {CREATE[c.type['kind']]}" for c in table.columns)
        space = table.schema or self.default_schema()
        self.session.execute(f"CREATE TABLE {_q(space)}.{_q(table.name)} ({cols}, PRIMARY KEY ({', '.join(map(_q, keys))}))", timeout=60)
        self._column_cache.pop((table.schema, table.name), None)

    @contextmanager
    def writer(self):
        yield CassandraWriter(self)


class CassandraWriter(Writer):
    def __init__(self, owner: CassandraConnector):
        self.owner = owner
        self._prepared: dict = {}

    def clear(self, ref: TableRef) -> None:
        self.owner.session.execute(f"TRUNCATE {_q(ref.schema or self.owner.default_schema())}.{_q(ref.name)}", timeout=60)

    def insert(self, ref: TableRef, rows) -> None:
        if ref.name not in self._prepared:
            for c in ref.columns:
                if c.type["kind"] == "json" and c.native != "text":
                    raise ConnectorError(f"Writing into the {c.native} column “{c.name}” is not supported. Leave it out or use a text column.")
            self._prepared[ref.name] = self.owner.session.prepare(
                f"INSERT INTO {_q(ref.schema or self.owner.default_schema())}.{_q(ref.name)} "
                f"({', '.join(map(_q, ref.names))}) VALUES ({', '.join('?' * len(ref.columns))})")
        execute_concurrent_with_args(self.owner.session, self._prepared[ref.name], [self._shape(ref, r) for r in rows], concurrency=64)

    def _shape(self, ref: TableRef, row: list) -> list:
        out = []
        for c, v in zip(ref.columns, row):
            if v is None and c.pk:
                raise ConnectorError(f"A row for {ref.name} has an empty “{c.name}”, which is part of its key.")
            if isinstance(v, dt.time):
                v = Time(v)
            elif c.native == "varint" and isinstance(v, Decimal):
                v = int(v)
            out.append(v)
        return out

    def upsert(self, ref: TableRef, rows, keys) -> None:
        actual = [c.name for c in self.owner._meta(ref.schema, ref.name).primary_key]
        if set(keys) != set(actual):
            raise ConnectorError(f"Cassandra matches rows by the table's own key: {', '.join(actual)}.")
        self.insert(ref, rows)

    def delete(self, ref: TableRef, rows, keys) -> None:
        only = TableRef(ref.schema, ref.name, [next(c for c in ref.columns if c.name == k) for k in keys])
        stmt = self.owner.session.prepare(f"DELETE FROM {_q(ref.schema or self.owner.default_schema())}.{_q(ref.name)} WHERE {' AND '.join(f'{_q(k)} = ?' for k in keys)}")
        execute_concurrent_with_args(self.owner.session, stmt, [self._shape(only, r) for r in rows], concurrency=64)
