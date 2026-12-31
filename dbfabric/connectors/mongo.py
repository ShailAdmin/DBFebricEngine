"""MongoDB and services that speak its protocol."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from bson import ObjectId
from bson.binary import Binary, UuidRepresentation
from bson.codec_options import CodecOptions
from bson.decimal128 import Decimal128, create_decimal128_context
import decimal
from pymongo import MongoClient, UpdateOne
from pymongo.errors import BulkWriteError, DuplicateKeyError

from .. import types as T
from .base import Column, Connector, ConnectorError, Filter, Refused, TableRef, Writer, too_many, window
from .sql import _ca_file

SAMPLE = 200
OPTIONS = CodecOptions(tz_aware=True, uuid_representation=UuidRepresentation.STANDARD)
_D128 = create_decimal128_context()


def _plain(v: Any) -> Any:
    if isinstance(v, Decimal128):
        return v.to_decimal()
    if isinstance(v, ObjectId):
        return str(v)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, Binary):
        return bytes(v)
    if v is None or isinstance(v, (str, int, float, bool, dt.datetime, uuid.UUID, bytes)):
        return v
    return str(v)


def _store(v: Any) -> Any:
    if isinstance(v, Decimal):
        with decimal.localcontext(_D128) as ctx:
            return Decimal128(ctx.create_decimal(v))
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    if isinstance(v, dt.time):
        return v.isoformat()
    if isinstance(v, int) and not isinstance(v, bool) and abs(v) >= 2**63:
        return _store(Decimal(v))
    if isinstance(v, dict):
        return {str(k): _store(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_store(x) for x in v]
    return v


class MongoConnector(Connector):
    transactional = False
    open_ended = True

    def __init__(self, config: dict, purpose: str = "job"):
        super().__init__(config, purpose)
        options: dict[str, Any] = {"serverSelectionTimeoutMS": 10000, "appname": "dbfabric", "retryWrites": False}
        if purpose == "api":
            options["timeoutMS"] = 30000
        if config.get("username"):
            options.update(username=config["username"], password=config.get("password") or "",
                           authSource=config.get("auth_source") or "admin")
        tls = config.get("tls", "auto")
        if tls in ("require", "verify"):
            options["tls"] = True
            if tls == "require":
                options["tlsAllowInvalidCertificates"] = True
            elif _ca_file(config):
                options["tlsCAFile"] = _ca_file(config)
        if config.get("srv"):
            self.client = MongoClient(f"mongodb+srv://{config['host']}/", **options)
        else:
            self.client = MongoClient(config["host"], int(config.get("port") or 27017), **options)
        self.db = self.client.get_database(config["database"], codec_options=OPTIONS)

    def close(self) -> None:
        self.client.close()

    def version(self) -> str:
        self.db.list_collection_names(maxTimeMS=10000)
        return self.client.server_info()["version"]

    def schemas(self) -> list[str]:
        return [self.config["database"]]

    def default_schema(self) -> str:
        return self.config["database"]

    def tables(self, schema) -> list[dict]:
        rows = self.db.list_collections()
        out = [{"name": r["name"], "kind": "view" if r.get("type") == "view" else "table"}
               for r in rows if not r["name"].startswith("system.")]
        return sorted(out, key=lambda t: t["name"].lower())

    def _columns(self, schema, table) -> list[Column]:
        if table not in self.db.list_collection_names():
            raise ConnectorError(f"There is no collection called “{table}”.")
        docs = [_plain(d) for d in self.db[table].find().limit(SAMPLE)]
        cols = []
        for name in dict.fromkeys(["_id", *(n for d in docs for n in d)]):
            t = T.infer([d.get(name) for d in docs])
            if name == "_id" and t["kind"] == "text":
                t = {"kind": "string", "length": 255}
            cols.append(Column(name, t, native="field", nullable=name != "_id", pk=name == "_id"))
        return cols

    def _query(self, schema, table, filters: list[Filter]) -> dict:
        known = {c.name for c in self.columns(schema, table)}
        typed = self.typed_filters(schema, table, [f for f in filters if f.column in known])
        parts = []
        for f in typed + [f for f in filters if f.column not in known]:
            v = _store(f.value)
            if f.op == "is_null":
                cond: Any = None
            elif f.op == "not_null":
                cond = {"$ne": None}
            elif f.op in ("contains", "starts_with"):
                cond = {"$regex": ("^" if f.op == "starts_with" else "") + re.escape(f.value), "$options": "i"}
            elif f.op == "in":
                cond = {"$in": [x for i in v for x in _ids(f.column, i)]}
            elif f.op == "eq":
                cond = {"$in": _ids(f.column, v)}
            elif f.op == "ne":
                cond = {"$nin": [*_ids(f.column, v), None]}
            else:
                cond = {"$" + f.op: v}
            parts.append({f.column: cond})
        return {"$and": parts} if parts else {}

    def read(self, schema, table, columns, *, filters=(), order=(), limit=None, offset=0, batch=1000):
        fields = {c: 1 for c in columns} | ({} if "_id" in columns else {"_id": 0})
        cur = self.db[table].find(self._query(schema, table, list(filters)), fields).batch_size(batch)
        if order:
            cur = cur.sort([(n, -1 if desc else 1) for n, desc in order])
        elif limit is not None:
            cur = cur.sort("_id", 1)
        if offset:
            cur = cur.skip(offset)
        if limit is not None:
            cur = cur.limit(limit)
        return window((tuple(_plain(d.get(c)) for c in columns) for d in cur), None, 0, batch)

    def count(self, schema, table, filters=()) -> int:
        return self.db[table].count_documents(self._query(schema, table, list(filters)))

    def highest(self, schema, table, column, filters=()):
        for part in self.read(schema, table, [column], filters=filters, order=[(column, True)], limit=1):
            return part[0][0]
        return None

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]):
        def find(wanted: list[list]) -> list[tuple]:
            if len(keys) == 1:
                query: dict = {keys[0]: {"$in": [_store(w[0]) for w in wanted]}}
            else:
                query = {"$or": [{k: _store(v) for k, v in zip(keys, w)} for w in wanted]}
            fields = {c: 1 for c in table.names} | ({} if "_id" in table.names else {"_id": 0})
            return [tuple(_plain(d.get(c)) for c in table.names) for d in self.db[table.name].find(query, fields)]
        yield find

    def add(self, schema, table, rows: list[dict]) -> list[dict]:
        self.columns(schema, table)
        docs = [{n: _store(v) for n, v in r.items()} for r in rows]
        try:
            ids = self.db[table].insert_many(docs).inserted_ids
        except DuplicateKeyError:
            raise Refused("A record with this key already exists.") from None
        except BulkWriteError as exc:
            if any(e.get("code") == 11000 for e in exc.details.get("writeErrors", [])):
                self.db[table].delete_many({"_id": {"$in": [d["_id"] for d in docs[:exc.details.get("nInserted", 0)]]}})
                raise Refused("A record with this key already exists.") from None
            raise
        return [{"_id": _plain(i), **r} for i, r in zip(ids, rows)]

    def _which(self, schema, table, filters, most: int) -> tuple[dict, int]:
        query = self._query(schema, table, list(filters))
        if not query:
            raise ConnectorError("A change needs at least one condition.")
        n = self.db[table].count_documents(query, limit=most + 1)
        if n > most:
            raise Refused(too_many(most))
        return query, n

    def change(self, schema, table, values: dict, filters, most: int) -> int:
        if "_id" in values:
            raise ConnectorError("The key of a record cannot be changed in this database. Add a new record and delete the old one.")
        query, n = self._which(schema, table, filters, most)
        return self.db[table].update_many(query, {"$set": {k: _store(v) for k, v in values.items()}}).matched_count if n else 0

    def remove(self, schema, table, filters, most: int) -> int:
        query, n = self._which(schema, table, filters, most)
        return self.db[table].delete_many(query).deleted_count if n else 0

    def create_table(self, table: TableRef) -> None:
        self.db.create_collection(table.name)
        self._column_cache.pop((table.schema, table.name), None)

    @contextmanager
    def writer(self):
        yield MongoWriter(self)


def _ids(column: str, v: Any) -> list:
    if column == "_id" and isinstance(v, str) and ObjectId.is_valid(v):
        return [v, ObjectId(v)]
    return [v]


class MongoWriter(Writer):
    def __init__(self, owner: MongoConnector):
        self.owner = owner

    def _docs(self, ref: TableRef, rows):
        return [{n: _store(v) for n, v in zip(ref.names, r) if not (n == "_id" and v is None)} for r in rows]

    def clear(self, ref: TableRef) -> None:
        self.owner.db[ref.name].delete_many({})

    def insert(self, ref: TableRef, rows) -> None:
        self.owner.db[ref.name].insert_many(self._docs(ref, rows))

    def upsert(self, ref: TableRef, rows, keys) -> None:
        ops = []
        for d in self._docs(ref, rows):
            if any(d.get(k) is None for k in keys):
                raise ConnectorError(f"A row for {ref.name} has an empty key ({', '.join(keys)}), so it cannot be matched.")
            ops.append(UpdateOne({k: d[k] for k in keys}, {"$set": d}, upsert=True))
        self.owner.db[ref.name].bulk_write(ops, ordered=True)

    def delete(self, ref: TableRef, rows, keys) -> None:
        query = {keys[0]: {"$in": [x for r in rows for x in _ids(keys[0], _store(r[0]))]}} if len(keys) == 1 else {"$or": [{k: _store(v) for k, v in zip(keys, r)} for r in rows]}
        self.owner.db[ref.name].delete_many(query)
