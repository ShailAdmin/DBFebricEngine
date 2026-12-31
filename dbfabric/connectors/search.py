"""Elasticsearch and OpenSearch, over their shared REST interface."""

from __future__ import annotations

import base64
import datetime as dt
import uuid
from contextlib import contextmanager
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import requests
import simplejson

from .. import types as T
from .base import Column, Connector, ConnectorError, Filter, TableRef, Writer, window
from .sql import _ca_file, _key

PAGE = 10000  # the most that from + size may reach
KINDS = {"long": {"kind": "integer", "bits": 64}, "integer": {"kind": "integer", "bits": 32}, "short": {"kind": "integer", "bits": 16}, "byte": {"kind": "integer", "bits": 16},
         "unsigned_long": {"kind": "decimal", "precision": 20, "scale": 0}, "double": {"kind": "float"}, "float": {"kind": "float"}, "half_float": {"kind": "float"},
         "scaled_float": {"kind": "decimal"}, "boolean": {"kind": "boolean"}, "date": {"kind": "datetimetz"}, "date_nanos": {"kind": "datetimetz"}, "binary": {"kind": "binary"},
         "object": {"kind": "json"}, "nested": {"kind": "json"}, "flattened": {"kind": "json"}, "flat_object": {"kind": "json"}}
LONG_TEXT = {"type": "text", "fields": {"keyword": {"type": "keyword", "ignore_above": 8000}}}


def _mapping(c: Column) -> dict:
    """A field for a column. The note in `meta` remembers a type the server does not have."""
    kind = c.type["kind"]
    if kind == "integer":
        return {"type": {16: "short", 32: "integer"}.get(c.type.get("bits"), "long")}
    if kind == "json":
        return {"type": "object", "enabled": False}
    if kind in ("float", "boolean", "binary"):
        return {"type": {"float": "double"}.get(kind, kind)}
    if kind == "text" or kind == "string" and (c.type.get("length") or 0) > 1000:
        return LONG_TEXT
    note = kind if kind != "decimal" or not c.type.get("precision") else f"decimal {c.type['precision']} {c.type.get('scale') or 0}"
    return {"type": {"decimal": "double", "date": "date", "datetime": "date", "datetimetz": "date"}.get(kind, "keyword"), "meta": {"dbfabric": note}}


def _type(field: dict) -> dict:
    note = (field.get("meta") or {}).get("dbfabric", "").split()
    if note and note[0] in T.KINDS and note[0] != "string":
        return {"kind": note[0], "precision": int(note[1]), "scale": int(note[2])} if len(note) == 3 else {"kind": note[0]}
    return dict(KINDS.get(field.get("type", "object"), {"kind": "text"}))


def _store(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray)):
        return base64.b64encode(v).decode()
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return T.json_default(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {str(k): _store(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_store(x) for x in v]
    return v


def _dumps(v: Any) -> str:
    return simplejson.dumps(v, use_decimal=True, default=str)


class SearchConnector(Connector):
    transactional = False
    open_ended = True

    def __init__(self, config: dict, purpose: str = "job"):
        super().__init__(config, purpose)
        tls = config.get("tls", "auto")
        self.base = f"{'https' if tls in ('require', 'verify') else 'http'}://{config['host']}:{int(config['port'])}"
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.verify = (_ca_file(config) or True) if tls == "verify" else False
        if config.get("api_key"):
            self.http.headers["Authorization"] = f"ApiKey {config['api_key']}"
        elif config.get("username"):
            self.http.auth = (config["username"], config.get("password") or "")
        self.timeout = 30 if purpose == "api" else 300

    def close(self) -> None:
        self.http.close()

    def _call(self, method: str, path: str, body: Any = None, raw: str | None = None, missing: bool = False, **query) -> Any:
        import urllib3
        kind = "application/x-ndjson" if raw is not None else "application/json"
        with __import__("warnings").catch_warnings():
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            r = self.http.request(method, self.base + path, params=query, timeout=(10, self.timeout), headers={"Content-Type": kind},
                                  data=(raw if raw is not None else _dumps(body) if body is not None else "").encode())
        if missing and r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise ConnectorError(self._problem(r))
        return simplejson.loads(r.content, use_decimal=True)

    @staticmethod
    def _problem(r: requests.Response) -> str:
        if r.status_code == 401:
            return "The server refused the user name and password, or the API key."
        try:
            e = r.json()["error"]
            why = (e.get("root_cause") or [e])[0].get("reason") if isinstance(e, dict) else str(e)
        except (ValueError, KeyError, TypeError):
            why = r.text[:200]
        return f"The server answered with an error ({r.status_code}): {why}"

    def version(self) -> str:
        info = self._call("GET", "/")["version"]
        return f"{'OpenSearch' if info.get('distribution') == 'opensearch' else 'Elasticsearch'} {info['number']}"

    def schemas(self) -> list[str]:
        return ["indexes"]

    def default_schema(self) -> str:
        return "indexes"

    def tables(self, schema) -> list[dict]:
        rows = self._call("GET", "/_cat/indices", format="json", h="index", expand_wildcards="open")
        return [{"name": n, "kind": "table"} for n in sorted(r["index"] for r in rows) if not n.startswith(".")]

    def _fields(self, table: str) -> dict:
        got = self._call("GET", f"/{quote(table, safe='')}/_mapping", missing=True)
        if not got:
            raise ConnectorError(f"There is no index called “{table}”.")
        out: dict = {}
        for one in got.values():
            out.update(one["mappings"].get("properties") or {})
        return out

    def _columns(self, schema, table) -> list[Column]:
        out = [Column("_id", {"kind": "string", "length": 512}, native="document id", nullable=False, pk=True, auto=True)]
        for name, field in self._fields(table).items():
            c = Column(name, _type(field), native=field.get("type", "object"))
            sub = next((k for k, f in (field.get("fields") or {}).items() if f.get("type") == "keyword"), None)
            c.exact = f"{name}.{sub}" if field.get("type") == "text" and sub else name
            c.search = field.get("enabled", True) is not False and field.get("type") != "binary"
            c.words = field.get("type") == "text" and not sub
            out.append(c)
        return out

    def _query(self, schema, table, filters: list[Filter]) -> dict:
        info = {c.name: c for c in self.columns(schema, table)}
        yes, no = [], []
        for f in self.typed_filters(schema, table, list(filters)):
            c, v = info[f.column], _store(f.value)
            if f.column == "_id":
                if f.op in ("eq", "in", "ne"):
                    (no if f.op == "ne" else yes).append({"ids": {"values": v if f.op == "in" else [v]}})
                elif f.op == "is_null":
                    no.append({"match_all": {}})
                elif f.op != "not_null":
                    raise ConnectorError("The document id can only be compared with “is” and “is one of”.")
                continue
            if not c.search:
                raise ConnectorError(f"The server cannot search by {f.column}. Remove that filter.")
            here = {"exists": {"field": f.column}}
            if f.op == "is_null":
                no.append(here)
            elif f.op == "not_null":
                yes.append(here)
            elif f.op in ("contains", "starts_with"):
                safe = v.replace("\\", "\\\\").replace("*", "\\*").replace("?", "\\?")
                if c.type["kind"] not in ("text", "string") and c.native != "keyword":
                    raise ConnectorError(f"The server can only search for part of a text, and {f.column} is not text.")
                yes.append({"wildcard": {c.exact: {"value": f"{'*' if f.op == 'contains' else ''}{safe}*", "case_insensitive": True}}})
            elif f.op == "in":
                yes.append({"terms": {c.exact: v}})
            elif f.op in ("eq", "ne"):
                one = {"match_phrase": {f.column: v}} if c.words else {"term": {c.exact: v}}
                (yes if f.op == "eq" else no).append(one)
                if f.op == "ne":
                    yes.append(here)
            else:
                yes.append({"range": {c.exact: {f.op: v}}})
        return {"bool": {"filter": yes, "must_not": no}}

    def _row(self, info: dict[str, Column], columns: list[str]):
        def make(hit: dict) -> tuple:
            doc = hit.get("_source") or {}
            out = []
            for n in columns:
                v = hit["_id"] if n == "_id" else doc.get(n)
                kind = info[n].type["kind"]
                if v is not None and kind == "binary":
                    v = base64.b64decode(v)
                elif isinstance(v, str) and kind in ("date", "datetime", "datetimetz", "time") or isinstance(v, int) and kind == "datetimetz":
                    try:
                        v = dt.datetime.fromtimestamp(v / 1000, dt.UTC) if isinstance(v, int) else T.coerce(v, kind)
                    except T.ConversionError:
                        pass  # an index can have its own date format
                elif isinstance(v, Decimal) and kind == "float":
                    v = float(v)
                elif isinstance(v, (dict, list)):
                    v = simplejson.loads(_dumps(v))
                out.append(v)
            return tuple(out)
        return make

    def _hits(self, table: str, body: dict):
        """Every matching document, however many there are."""
        path = f"/{quote(table, safe='')}/_search"
        page = self._call("POST", path, {**body, "size": 1000, "sort": body.get("sort") or ["_doc"]}, scroll="5m")
        try:
            while page["hits"]["hits"]:
                yield from page["hits"]["hits"]
                page = self._call("POST", "/_search/scroll", {"scroll": "5m", "scroll_id": page["_scroll_id"]})
        finally:
            self._call("DELETE", "/_search/scroll", {"scroll_id": page["_scroll_id"]}, missing=True)

    def read(self, schema, table, columns, *, filters=(), order=(), limit=None, offset=0, batch=1000):
        info = {c.name: c for c in self.columns(schema, table)}
        for n in columns:
            if n not in info:
                raise ConnectorError(f"There is no field “{n}” in {table}.")
        body: dict = {"query": self._query(schema, table, list(filters)), "_source": [c for c in columns if c != "_id"] or False}
        if order:
            for n, _ in order:
                if n == "_id" or n not in info or info[n].words or not info[n].search:
                    raise ConnectorError(f"The server cannot sort by {n}. Choose another column.")
            body["sort"] = [{info[n].exact: {"order": "desc" if desc else "asc"}} for n, desc in order]
        make = self._row(info, columns)
        if limit is not None and limit + offset <= PAGE:
            hits = self._call("POST", f"/{quote(table, safe='')}/_search", {**body, "from": offset, "size": limit, "sort": body.get("sort") or ["_doc"]})["hits"]["hits"]
            return window((make(h) for h in hits), None, 0, batch)
        return window((make(h) for h in self._hits(table, body)), limit, offset, batch)

    def count(self, schema, table, filters=()) -> int:
        return int(self._call("POST", f"/{quote(table, safe='')}/_count", {"query": self._query(schema, table, list(filters))})["count"])

    def highest(self, schema, table, column, filters=()):
        for part in self.read(schema, table, [column], filters=[*filters, Filter(column, "not_null")], order=[(column, True)], limit=1):
            return part[0][0]
        return None

    def _find(self, table: TableRef, keys: list[str], wanted: list[list], source: Any) -> list[dict]:
        info = {c.name: c for c in self.columns(table.schema, table.name)}

        def one(k: str, values: list) -> dict:
            values = [_store(v) for v in values]
            return {"ids": {"values": [str(v) for v in values]}} if k == "_id" else {"terms": {info[k].exact: values}}
        for k in keys:
            if k != "_id" and (info[k].words or not info[k].search):
                raise ConnectorError(f"The server cannot look up rows by {k}. Choose another key column.")
        if len(keys) == 1:
            query = one(keys[0], [w[0] for w in wanted])
        else:
            query = {"bool": {"should": [{"bool": {"filter": [one(k, [v]) for k, v in zip(keys, w)]}} for w in wanted], "minimum_should_match": 1}}
        return list(self._hits(table.name, {"query": query, "_source": source}))

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]):
        make = self._row({c.name: c for c in self.columns(table.schema, table.name)}, table.names)

        def find(wanted: list[list]) -> list[tuple]:
            return [make(h) for i in range(0, len(wanted), 200) for h in self._find(table, keys, wanted[i:i + 200], table.names)]
        yield find

    def create_table(self, table: TableRef) -> None:
        if table.name != table.name.lower():
            raise ConnectorError(f"Index names have to be in lower case. Name the target {table.name.lower()}.")
        self._call("PUT", f"/{quote(table.name, safe='')}", {"mappings": {"properties": {c.name: _mapping(c) for c in table.columns if c.name != "_id"}}})
        self._column_cache.pop((table.schema, table.name), None)

    @contextmanager
    def writer(self):
        yield SearchWriter(self)


class SearchWriter(Writer):
    def __init__(self, owner: SearchConnector):
        self.owner = owner

    def _send(self, ref: TableRef, lines: list[Any]) -> None:
        if not lines:
            return
        got = self.owner._call("POST", f"/{quote(ref.name, safe='')}/_bulk", raw="\n".join(_dumps(x) for x in lines) + "\n")
        if got["errors"]:
            bad = next(r for i in got["items"] for r in i.values() if r.get("error"))
            why = bad["error"]
            raise ConnectorError(f"The server refused a document: {why.get('reason')} {(why.get('caused_by') or {}).get('reason', '')}".strip())

    def _docs(self, ref: TableRef, rows: list[list]) -> list[tuple[str | None, dict]]:
        out = []
        for r in rows:
            doc = {n: _store(v) for n, v in zip(ref.names, r)}
            own = doc.pop("_id", None)
            out.append((None if own is None else str(own), doc))
        return out

    def clear(self, ref: TableRef) -> None:
        self.finish(ref)
        self.owner._call("POST", f"/{quote(ref.name, safe='')}/_delete_by_query", {"query": {"match_all": {}}}, refresh="true", conflicts="proceed")

    def insert(self, ref: TableRef, rows: list[list]) -> None:
        self._send(ref, [x for own, doc in self._docs(ref, rows) for x in ({"index": {"_id": own} if own else {}}, doc)])

    def upsert(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        pos = [ref.names.index(k) for k in keys]
        latest = {}
        for r in rows:
            if any(r[p] is None for p in pos):
                raise ConnectorError(f"A row for {ref.name} has an empty key ({', '.join(keys)}), so it cannot be matched.")
            latest[_key(r[p] for p in pos)] = r
        if keys == ["_id"]:
            self._send(ref, [x for own, doc in self._docs(ref, list(latest.values())) for x in ({"update": {"_id": own}}, {"doc": doc, "doc_as_upsert": True})])
            return
        self.finish(ref)  # rows written a moment ago have to be findable
        info = {c.name: c for c in self.owner.columns(ref.schema, ref.name)}
        make = self.owner._row(info, keys)
        kinds = [ref.columns[p].type["kind"] for p in pos]
        known: dict = {}
        wanted = [[r[p] for p in pos] for r in latest.values()]
        for i in range(0, len(wanted), 200):
            for h in self.owner._find(ref, keys, wanted[i:i + 200], keys):
                known.setdefault(_key(T.coerce(v, k) for v, k in zip(make(h), kinds)), []).append(h["_id"])
        lines: list[Any] = []
        for key, r in latest.items():
            own, doc = self._docs(ref, [r])[0]
            if key in known:
                lines += [x for i in known[key] for x in ({"update": {"_id": i}}, {"doc": doc})]
            else:
                lines += [{"index": {"_id": own} if own else {}}, doc]
        self._send(ref, lines)

    def delete(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        self.finish(ref)
        ids = [str(r[0]) for r in rows] if keys == ["_id"] else [h["_id"] for i in range(0, len(rows), 200) for h in self.owner._find(ref, keys, rows[i:i + 200], False)]
        for i in range(0, len(ids), 1000):
            got = self.owner._call("POST", f"/{quote(ref.name, safe='')}/_bulk", raw="".join(_dumps({"delete": {"_id": d}}) + "\n" for d in ids[i:i + 1000]))
            if any(r["delete"]["status"] not in (200, 404) for r in got["items"]):
                raise ConnectorError("The server did not delete some of the documents.")

    def finish(self, ref: TableRef) -> None:
        self.owner._call("POST", f"/{quote(ref.name, safe='')}/_refresh")
