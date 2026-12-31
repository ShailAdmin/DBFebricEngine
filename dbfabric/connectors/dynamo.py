"""Amazon DynamoDB."""

from __future__ import annotations

import datetime as dt
import uuid
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Iterator

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import Binary, TypeDeserializer
from botocore.config import Config
from botocore.exceptions import ClientError

from .. import types as T
from .base import Column, Connector, ConnectorError, Filter, TableRef, Writer, matches, window

SAMPLE = 200
KEY_KINDS = {"S": {"kind": "text"}, "N": {"kind": "decimal"}, "B": {"kind": "binary"}}


# boto3 refuses to read numbers written with more than 38 digits, such as 1e100,
# even though DynamoDB returns them and only 38 of the digits are significant.
TypeDeserializer._deserialize_n = lambda self, value: Decimal(value)


def _number(v: Decimal) -> Decimal:
    v = v.normalize()
    if not v.is_finite() or len(v.as_tuple().digits) > 38 or v and not -130 <= v.adjusted() <= 125:
        raise ConnectorError(f"DynamoDB cannot hold the number {v}. It keeps 38 digits.")
    return v


def _plain(v: Any) -> Any:
    if isinstance(v, Binary):
        return bytes(v.value)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, set)):
        return [_plain(x) for x in v]
    return v


def _store(v: Any) -> Any:
    """Shape a value the way DynamoDB accepts it."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, float):
        return _number(Decimal(repr(v)))
    if isinstance(v, Decimal):
        return _number(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return T.json_default(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {str(k): _store(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_store(x) for x in v]
    return v


class DynamoConnector(Connector):
    transactional = False
    open_ended = True
    can_sort = False
    needs_key = True

    def __init__(self, config: dict, purpose: str = "job"):
        super().__init__(config, purpose)
        creds = {}
        if config.get("access_key"):
            creds = {"aws_access_key_id": config["access_key"], "aws_secret_access_key": config.get("secret_key"),
                     "aws_session_token": config.get("session_token") or None}
        session = boto3.Session(region_name=config["region"], **creds)
        self.db = session.resource("dynamodb", endpoint_url=config.get("endpoint_url") or None, config=Config(
            connect_timeout=10, read_timeout=30, retries={"max_attempts": 8, "mode": "adaptive"}))
        self.client = self.db.meta.client

    def version(self) -> str:
        self.client.list_tables(Limit=1)
        return f"region {self.config['region']}"

    def schemas(self) -> list[str]:
        return ["tables"]

    def default_schema(self) -> str:
        return "tables"

    def tables(self, schema) -> list[dict]:
        names = []
        for page in self.client.get_paginator("list_tables").paginate():
            names += page["TableNames"]
        return [{"name": n, "kind": "table"} for n in sorted(names)]

    def _describe(self, table: str) -> dict:
        try:
            return self.client.describe_table(TableName=table)["Table"]
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ResourceNotFoundException":
                raise ConnectorError(f"There is no table called “{table}”.") from None
            raise

    def _keys(self, table: str) -> list[tuple[str, str]]:
        d = self._describe(table)
        kinds = {a["AttributeName"]: a["AttributeType"] for a in d["AttributeDefinitions"]}
        schema = sorted(d["KeySchema"], key=lambda k: k["KeyType"] != "HASH")
        return [(k["AttributeName"], kinds[k["AttributeName"]]) for k in schema]

    def _columns(self, schema, table) -> list[Column]:
        keys = self._keys(table)
        items = [_plain(i) for i in self.client.scan(TableName=table, Limit=SAMPLE)["Items"]]
        cols = []
        for name, letter in keys:
            seen = T.infer([i.get(name) for i in items]) if items and letter == "N" else KEY_KINDS[letter]
            cols.append(Column(name, seen, native=letter, nullable=False, pk=True))
        names = dict.fromkeys(n for i in items for n in i)
        for name in names:
            if name not in dict(keys):
                t = T.infer([i.get(name) for i in items])
                cols.append(Column(name, t, native="attribute"))
        return cols

    def columns(self, schema, table, fresh=False):
        return super().columns(schema, table, fresh)

    def _filters(self, schema, table, filters: list[Filter]) -> list[Filter]:
        # Attributes are not fixed, so a filter may name one the sample missed.
        known = {c.name for c in self.columns(schema, table)}
        typed = self.typed_filters(schema, table, [f for f in filters if f.column in known])
        return typed + [Filter(f.column, f.op, f.value if not isinstance(f.value, list) else f.value)
                        for f in filters if f.column not in known]

    def _items(self, table: str, filters: list[Filter]) -> Iterator[dict]:
        name, _ = self._keys(table)[0]
        lookup = next((f for f in filters if f.column == name and f.op == "eq"), None)
        t = self.db.Table(table)
        args: dict = {}
        call = t.scan
        if lookup:
            call = t.query
            args["KeyConditionExpression"] = Key(name).eq(_store(lookup.value))
        while True:
            page = call(**args)
            for item in page["Items"]:
                item = _plain(item)
                if all(matches(item.get(f.column), f) for f in filters):
                    yield item
            if "LastEvaluatedKey" not in page:
                return
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def read(self, schema, table, columns, *, filters=(), order=(), limit=None, offset=0, batch=1000):
        if order:
            raise ConnectorError("DynamoDB cannot sort results. Remove the sort order.")
        filters = self._filters(schema, table, list(filters))
        rows = (tuple(i.get(c) for c in columns) for i in self._items(table, filters))
        return window(rows, limit, offset, batch)

    def count(self, schema, table, filters=()) -> int:
        return sum(1 for _ in self._items(table, self._filters(schema, table, list(filters))))

    @contextmanager
    def lookup(self, table: TableRef, keys: list[str]):
        actual = dict(self._keys(table.name))

        def find(wanted: list[list]) -> list[tuple]:
            out = []
            shaped = [{k: T.to_text(_store(v)) if actual[k] == "S" else _store(v) for k, v in zip(keys, w)} for w in wanted]
            shaped = list({tuple(sorted((k, str(v)) for k, v in s.items())): s for s in shaped}.values())  # a repeated key is refused
            for i in range(0, len(shaped), 100):
                ask = {table.name: {"Keys": shaped[i:i + 100], "ConsistentRead": True}}
                while ask:
                    r = self.db.batch_get_item(RequestItems=ask)
                    out += [tuple(_plain(item).get(c) for c in table.names) for item in r["Responses"].get(table.name, [])]
                    ask = r.get("UnprocessedKeys")
            return out
        yield find

    def create_table(self, table: TableRef) -> None:
        keys = [c for c in table.columns if c.pk]
        if not 1 <= len(keys) <= 2:
            raise ConnectorError(f"DynamoDB tables need one or two key columns, and {table.name} has {len(keys)}. Mark the key columns in the mapping.")

        def letter(c: Column) -> str:
            kind = c.type["kind"]
            return "N" if kind in ("integer", "decimal", "float") else "B" if kind == "binary" else "S"

        self.client.create_table(
            TableName=table.name, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": c.name, "AttributeType": letter(c)} for c in keys],
            KeySchema=[{"AttributeName": c.name, "KeyType": kt} for c, kt in zip(keys, ("HASH", "RANGE"))])
        self.client.get_waiter("table_exists").wait(TableName=table.name, WaiterConfig={"Delay": 2, "MaxAttempts": 60})
        self._column_cache.pop((table.schema, table.name), None)

    @contextmanager
    def writer(self):
        yield DynamoWriter(self)


class DynamoWriter(Writer):
    def __init__(self, owner: DynamoConnector):
        self.owner = owner

    def clear(self, ref: TableRef) -> None:
        keys = [k for k, _ in self.owner._keys(ref.name)]
        t = self.owner.db.Table(ref.name)
        with t.batch_writer() as batch:
            for item in self.owner._items(ref.name, []):
                batch.delete_item(Key={k: item[k] for k in keys})

    def insert(self, ref: TableRef, rows: list[list]) -> None:
        keys = self.owner._keys(ref.name)
        t = self.owner.db.Table(ref.name)
        with t.batch_writer(overwrite_by_pkeys=[k for k, _ in keys]) as batch:
            for row in rows:
                item = {n: _store(v) for n, v in zip(ref.names, row) if v is not None}
                for k, letter in keys:
                    if item.get(k) in (None, ""):
                        raise ConnectorError(f"A row for {ref.name} has an empty “{k}”, which DynamoDB needs as its key.")
                    if letter == "S":
                        item[k] = T.to_text(item[k])
                batch.put_item(Item=item)

    def upsert(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        actual = [k for k, _ in self.owner._keys(ref.name)]
        if set(keys) != set(actual):
            raise ConnectorError(f"DynamoDB matches rows by the table's own key: {', '.join(actual)}.")
        # Writing an item replaces all of it, so carry over the attributes that are not part of the mapping.
        letters = dict(self.owner._keys(ref.name))
        names, extra = ref.names, []
        latest = {tuple(self._key(letters[k], r[names.index(k)]) for k in actual): r for r in rows}
        keys_ = [dict(zip(actual, k)) for k in latest]
        for i in range(0, len(keys_), 100):
            ask: dict | None = {ref.name: {"Keys": keys_[i:i + 100], "ConsistentRead": True}}
            while ask:
                got = self.owner.db.batch_get_item(RequestItems=ask)
                extra += got["Responses"].get(ref.name, [])
                ask = got.get("UnprocessedKeys")
        old = {tuple(item[k] for k in actual): item for item in extra}
        with self.owner.db.Table(ref.name).batch_writer() as batch:
            for key, r in latest.items():
                item = {k: v for k, v in old.get(key, {}).items() if k not in names}
                item |= {n: _store(v) for n, v in zip(names, r) if v is not None} | dict(zip(actual, key))
                batch.put_item(Item=item)

    @staticmethod
    def _key(letter: str, value: Any) -> Any:
        if value in (None, ""):
            raise ConnectorError("A row has an empty key, which DynamoDB does not allow.")
        value = _store(value)
        return T.to_text(value) if letter == "S" else value

    def delete(self, ref: TableRef, rows: list[list], keys: list[str]) -> None:
        letters = dict(self.owner._keys(ref.name))
        if set(keys) != set(letters):
            raise ConnectorError(f"DynamoDB matches rows by the table's own key: {', '.join(letters)}.")
        with self.owner.db.Table(ref.name).batch_writer(overwrite_by_pkeys=list(keys)) as batch:
            for r in rows:
                batch.delete_item(Key={k: self._key(letters[k], v) for k, v in zip(keys, r)})


