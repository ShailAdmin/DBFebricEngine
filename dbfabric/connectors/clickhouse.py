"""ClickHouse, over its HTTP interface."""

from __future__ import annotations

import datetime as dt
import json
import re
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import clickhouse_connect

from .. import types as T
from .base import Column, Connector, ConnectorError, Filter, TableRef, Writer
from .sql import API_TIMEOUT, _ca_file, _key, check_select

HIDDEN = {"system", "information_schema", "INFORMATION_SCHEMA"}
BINDS = {"integer": "Int64", "number": "Decimal(38, 10)", "boolean": "Bool", "date": "Date32", "datetime": "DateTime64(6)"}
RAW = {"String": "bytes", "FixedString": "bytes"}


def _q(name: str) -> str:
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def _bare(t: str) -> str:
    """The type without the wrappers that only say how it is stored."""
    while m := re.fullmatch(r"(?:Nullable|LowCardinality)\((.*)\)", t, re.S):
        t = m[1]
    return t


def _neutral(native: str) -> dict:
    t = _bare(native)
    name, _, rest = t.partition("(")
    if m := re.fullmatch(r"U?Int(\d+)", name):
        bits = int(m[1])
        if bits > 64 or name == "UInt64":
            return {"kind": "decimal", "precision": 20 if bits == 64 else 78, "scale": 0}
        return {"kind": "integer", "bits": 16 if bits == 8 or name == "Int16" else 32 if name in ("Int32", "UInt16") else 64}
    if name == "Decimal":
        p, _, s = rest.rstrip(")").partition(",")
        return {"kind": "decimal", "precision": int(p), "scale": int(s or 0)}
    if name.startswith("Float") or name == "BFloat16":
        return {"kind": "float"}
    if name == "DateTime":
        return {"kind": "datetimetz"}
    if name == "DateTime64":
        return {"kind": "datetimetz" if "'" in rest else "datetime"}
    if name in ("Array", "Map", "Tuple", "Nested", "JSON", "Object", "Variant", "Dynamic"):
        return {"kind": "json"}
    return {"kind": {"Bool": "boolean", "Date": "date", "Date32": "date", "UUID": "uuid"}.get(name, "text")}


def _native(t: dict, key: bool) -> str:
    kind = t["kind"]
    if kind == "integer":
        return f"Int{t.get('bits', 64)}"
    if kind == "decimal":
        p = min(t.get("precision") or 38, 76)
        return f"Decimal({p}, {min(t.get('scale') or 0, p) if t.get('precision') else 10})"
    return {"float": "Float64", "boolean": "Bool", "date": "Date32", "datetime": "DateTime64(6)",
            "datetimetz": "DateTime64(6, 'UTC')", "uuid": "UUID"}.get(kind, "String")


def _text(v: Any) -> str:
    if isinstance(v, dt.datetime):
        v = v.astimezone(dt.UTC).replace(tzinfo=None) if v.tzinfo else v
        return v.isoformat(" ")
    return T.to_text(v)


class ClickHouseConnector(Connector):
    transactional = False
    supports_sql = True

    def __init__(self, config: dict, purpose: str = "job"):
        super().__init__(config, purpose)
        tls = config.get("tls", "auto")
        settings: dict[str, Any] = {"session_timezone": "UTC"}
        if purpose == "api":
            settings["max_execution_time"] = API_TIMEOUT
        self.client = clickhouse_connect.get_client(
            host=config["host"], port=int(config["port"]), username=config.get("username") or "default", password=config.get("password") or "",
            database=config.get("database") or "default", secure=tls in ("require", "verify"), verify=tls == "verify", ca_cert=_ca_file(config) if tls == "verify" else None,
            connect_timeout=10, send_receive_timeout=API_TIMEOUT + 5 if purpose == "api" else 600,
            settings=settings, autogenerate_session_id=False, client_name="dbfabric")

    def close(self) -> None:
        self.client.close()

    def version(self) -> str:
        self.client.query("select 1")
        return self.client.server_version

    def default_schema(self) -> str:
        return self.config.get("database") or "default"

    def schemas(self) -> list[str]:
        return [r[0] for r in self.client.query("select name from system.databases order by name").result_rows if r[0] not in HIDDEN]

    def tables(self, schema) -> list[dict]:
        rows = self.client.query("select name, engine from system.tables where database = {d:String} and not is_temporary and not startsWith(name, '.inner') order by lower(name)",
                                 {"d": schema or self.default_schema()}).result_rows
        out = [{"name": n, "kind": "view" if "View" in e else "table"} for n, e in rows]
        return sorted(out, key=lambda t: t["kind"] == "view")

    def _columns(self, schema, table) -> list[Column]:
        rows = self.client.query("select name, type, is_in_primary_key, default_kind, comment from system.columns where database = {d:String} and table = {t:String} order by position",
                                 {"d": schema or self.default_schema(), "t": table}).result_rows
        if not rows:
            raise ConnectorError(f"There is no table called “{table}”.")
        out = []
        for name, native, key, default, comment in rows:
            kind = {"kind": comment[10:]} if comment in ("dbfabric: binary", "dbfabric: json") else _neutral(native)
            c = Column(name, kind, native=native, nullable=native.startswith(("Nullable", "LowCardinality(Nullable")), pk=bool(key))
            c.computed = default in ("MATERIALIZED", "ALIAS")
            out.append(c)
        return out

    def _full(self, schema, table) -> str:
        return f"{_q(schema or self.default_schema())}.{_q(table)}"

    def _where(self, schema, table, filters, params: dict) -> str:
        info = {c.name: _bare(c.native) for c in self.columns(schema, table)}

        def bind(name: str, value: Any) -> str:
            key = f"p{len(params)}"
            params[key] = _text(value)
            return f"CAST({{{key}:String}} AS {info[name]})"
        parts = []
        for f in self.typed_filters(schema, table, list(filters)):
            col = _q(f.column)
            if f.op in ("is_null", "not_null"):
                parts.append(f"{col} is {'not ' if f.op == 'not_null' else ''}null")
            elif f.op == "in":
                parts.append(f"{col} in ({', '.join(bind(f.column, v) for v in f.value)})" if f.value else "0")
            elif f.op in ("contains", "starts_with"):
                key = f"p{len(params)}"
                params[key] = f.value.lower()
                fn = "position" if f.op == "contains" else "startsWith"
                parts.append(f"ifNull({fn}(lowerUTF8(toString({col})), {{{key}:String}}), 0) > 0")
            else:
                sign = {"eq": "=", "ne": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[f.op]
                parts.append(f"{col} {sign} {bind(f.column, f.value)}")
        return " where " + " and ".join(parts) if parts else ""

    def _shape(self, info: dict[str, Column], names: list[str]):
        """Text comes back as bytes, because the server lets a text column hold anything."""
        at = []
        for i, n in enumerate(names):
            base = _bare(info[n].native).partition("(")[0]
            at.append((i, (info[n].type["kind"] if info[n].type["kind"] in ("binary", "json") else "text") if base in ("String", "FixedString") else "zone" if info[n].type["kind"] == "datetimetz" else None))
        at = [(i, how) for i, how in at if how]

        def fix(row) -> tuple:
            row = list(row)
            for i, how in at:
                v = row[i]
                if v is None:
                    continue
                if how == "zone":
                    row[i] = v.replace(tzinfo=dt.UTC) if v.tzinfo is None else v.astimezone(dt.UTC)
                elif how == "json":
                    row[i] = T.coerce(v, "json")
                elif how == "text" and isinstance(v, bytes):
                    try:
                        row[i] = v.decode()
                    except UnicodeDecodeError:
                        pass
            return tuple(row)
        return fix

    def _rows(self, sql: str, params: dict, info: dict[str, Column], names: list[str], batch: int):
        fix, out = self._shape(info, names), []
        with self.client.query_rows_stream(sql, params, query_formats=RAW, settings={"max_block_size": max(batch, 1000)}) as rows:
            for r in rows:
                out.append(fix(r))
                if len(out) >= batch:
                    yield out
                    out = []
        if out:
            yield out

    def _pick(self, schema, table, columns: list[str]) -> tuple[str, dict[str, Column]]:
        info = {c.name: c for c in self.columns(schema, table)}
        for n in columns:
            if n not in info:
                raise ConnectorError(f"Column “{n}” does not exist in {table}.")
        return f"select {', '.join(_q(c) for c in columns)} from {self._full(schema, table)}", info

    def read(self, schema, table, columns, *, filters=(), order=(), limit=None, offset=0, batch=1000):
        sql, info = self._pick(schema, table, columns)
        params: dict = {}
        sql += self._where(schema, table, filters, params)
        if order:
            sql += " order by " + ", ".join(_q(n) + (" desc" if desc else "") for n, desc in order)
        elif limit is not None:
            keys = [_q(c.name) for c in info.values() if c.pk]
            sql += f" order by {', '.join(keys)}" if keys else " order by tuple(*)" if offset else ""
        if limit is not None:
            sql += f" limit {int(limit)}"
        if offset:
            sql += f" offset {int(offset)}"
        return self._rows(sql, params, info, columns, batch)

    def count(self, schema, table, filters=()) -> int:
        params: dict = {}
        where = self._where(schema, table, filters, params)
        return int(self.client.query(f"select count() from {self._full(schema, table)}{where}", params).result_rows[0][0])

    def highest(self, schema, table, column, filters=()):
        for part in self.read(schema, table, [column], filters=[*filters, Filter(column, "not_null")], order=[(column, True)], limit=1):
            return part[0][0]
        return None

    def _matching(self, table: TableRef, keys: list[str], rows: list[list], params: dict) -> str:
        info = {c.name: _bare(c.native) for c in self.columns(table.schema, table.name)}
        items = []
        for r in rows:
            cell = []
            for k, v in zip(keys, r):
                name = f"p{len(params)}"
                params[name] = _text(v)
                cell.append(f"CAST({{{name}:String}} AS {info[k]})")
            items.append(cell[0] if len(cell) == 1 else f"({', '.join(cell)})")
        left = _q(keys[0]) if len(keys) == 1 else f"({', '.join(_q(k) for k in keys)})"
        return f"{left} in ({', '.join(items)})"

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]):
        def find(wanted: list[list]) -> list[tuple]:
            out = []
            sql, info = self._pick(table.schema, table.name, table.names)
            for i in range(0, len(wanted), 100):
                params: dict = {}
                clause = self._matching(table, keys, wanted[i:i + 100], params)
                for part in self._rows(f"{sql} where {clause}", params, info, table.names, 1000):
                    out += part
            return out
        yield find

    def query(self, sql, params, limit, offset):
        stmt = check_select(sql)
        given: dict = {}

        def swap(m: re.Match) -> str:
            name = m[1]
            if name not in params:
                raise ConnectorError(f"The query uses :{name}, which is not in the parameter list.")
            kind, value = params[name]
            given[name] = None if value is None else _text(value)
            to = BINDS.get(kind, "String")
            return f"CAST({{{name}:Nullable(String)}} AS Nullable({to}))"
        # Leave quoted text and the :: cast alone.
        parts = re.split(r"('(?:[^'\\]|\\.|'')*'|\"[^\"]*\"|`[^`]*`)", stmt)
        stmt = "".join(p if i % 2 else re.sub(r"(?<![:\w]):([A-Za-z_]\w*)", swap, p) for i, p in enumerate(parts))

        result = self.client.query(f"select * from (\n{stmt}\n) limit {int(limit)} offset {int(offset)}", given, query_formats=RAW, settings={"readonly": "1"})
        cols = {n: Column(n, _neutral(t.name), native=t.name) for n, t in zip(result.column_names, result.column_types)}
        fix = self._shape(cols, list(result.column_names))
        return list(result.column_names), [fix(r) for r in result.result_rows]

    def create_table(self, table: TableRef) -> None:
        cols = []
        for c in table.columns:
            native = _native(c.type, c.pk)
            cols.append(f"{_q(c.name)} " + (native if c.pk or not c.nullable else f"Nullable({native})")
                        + (f" comment 'dbfabric: {c.type['kind']}'" if c.type["kind"] in ("binary", "json") else ""))  # both are kept as text
        keys = ", ".join(_q(c.name) for c in table.columns if c.pk)
        self.client.command(f"create table {self._full(table.schema, table.name)} ({', '.join(cols)}) engine = MergeTree order by ({keys})")
        self._column_cache.pop((table.schema, table.name), None)

    @contextmanager
    def writer(self):
        yield ClickHouseWriter(self)


class ClickHouseWriter(Writer):
    def __init__(self, owner: ClickHouseConnector):
        self.owner = owner

    def clear(self, ref: TableRef) -> None:
        self.owner.client.command(f"truncate table {self.owner._full(ref.schema, ref.name)}")

    def insert(self, ref: TableRef, rows: list[list]) -> None:
        info = {c.name: _bare(c.native).partition("(")[0] for c in self.owner.columns(ref.schema, ref.name)}
        text = [i for i, n in enumerate(ref.names) if info[n] in ("String", "FixedString")]
        naive = [i for i, n in enumerate(ref.names) if info[n].startswith("DateTime")]
        data = []
        for r in rows:
            r = list(r)
            for i in text:
                if r[i] is not None and not isinstance(r[i], bytes):
                    r[i] = (json.dumps(r[i], default=T.json_default, ensure_ascii=False) if ref.columns[i].type["kind"] == "json" else T.to_text(r[i])).encode()
            for i in naive:  # without a zone the client would use the clock of this server
                if r[i] is not None and r[i].tzinfo is None:
                    r[i] = r[i].replace(tzinfo=dt.UTC)
            data.append(r)
        self.owner.client.insert(ref.name, data, column_names=ref.names, database=ref.schema or self.owner.default_schema())

    def upsert(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        """ClickHouse has no cheap update, so take the old copy of a row out and put the new one in."""
        pos = [ref.names.index(k) for k in keys]
        latest = {}
        for r in rows:
            if any(r[p] is None for p in pos):
                raise ConnectorError(f"A row for {ref.name} has an empty key ({', '.join(keys)}), so it cannot be matched.")
            latest[_key(r[p] for p in pos)] = r
        rows = list(latest.values())
        whole = [c for c in self.owner.columns(ref.schema, ref.name) if not c.computed]
        extra = [c for c in whole if c.name not in ref.names]
        full = TableRef(ref.schema, ref.name, [*ref.columns, *extra])
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            wanted = [[r[p] for p in pos] for r in chunk]
            with self.owner.lookup(TableRef(ref.schema, ref.name, [*(ref.columns[p] for p in pos), *extra]), keys) as find:
                old = {_key(r[:len(keys)]): r[len(keys):] for r in find(wanted)}
            if old:
                params: dict = {}
                clause = self.owner._matching(ref, keys, [w for w in wanted if _key(w) in old], params)
                self.owner.client.command(f"delete from {self.owner._full(ref.schema, ref.name)} where {clause}", params)
            same = [r for r in chunk if _key(r[p] for p in pos) in old]
            new = [r for r in chunk if _key(r[p] for p in pos) not in old]
            if same:  # columns that are not part of the mapping keep their values
                self.insert(full, [[*r, *old[_key(r[p] for p in pos)]] for r in same])
            if new:
                self.insert(ref, new)

    def delete(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        for i in range(0, len(rows), 100):
            params: dict = {}
            clause = self.owner._matching(ref, keys, rows[i:i + 100], params)
            self.owner.client.command(f"delete from {self.owner._full(ref.schema, ref.name)} where {clause}", params)
