"""Runs user-defined API endpoints: request in, database read, shaped JSON out."""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

import simplejson

from . import types as T
from .connectors import Connector, ConnectorError, Filter

PATH_RE = re.compile(r"^/[A-Za-z0-9_\-.~]+(?:/(?:[A-Za-z0-9_\-.~]+|\{[A-Za-z_][A-Za-z0-9_]*\}))*$")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")
PARAM_KINDS = {"text": "text", "integer": "integer", "number": "decimal", "boolean": "boolean", "date": "date", "datetime": "datetime"}
VARIABLES = {"data", "count", "total", "limit", "offset", "has_more", "now", "params"}


class RequestError(Exception):
    """The caller sent something wrong."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def dumps(value: Any) -> bytes:
    """JSON with exact decimals and no NaN."""
    return simplejson.dumps(value, default=T.json_default, use_decimal=True, ignore_nan=True, ensure_ascii=False).encode()


def path_params(path: str) -> list[str]:
    return re.findall(r"\{(\w+)\}", path)


def shape(path: str) -> str:
    """Paths that only differ in parameter names clash."""
    return re.sub(r"\{\w+\}", "{}", path)


def check(method: str, path: str, spec: dict) -> None:
    """Refuse an endpoint definition that could never work."""
    if method not in ("GET", "POST"):
        raise ConnectorError("The method has to be GET or POST.")
    if not PATH_RE.match(path):
        raise ConnectorError("The path has to look like /customers or /customers/{id}, using letters, digits, dashes and underscores.")
    names = [p["name"] for p in spec.get("params") or []]
    for n in names:
        if not NAME_RE.match(n):
            raise ConnectorError(f"Parameter name “{n}” can only use letters, digits and underscores.")
        if n in ("limit", "offset"):
            raise ConnectorError(f"“{n}” is already used for paging. Pick another parameter name.")
    if len(set(names)) != len(names):
        raise ConnectorError("Two parameters have the same name.")
    in_path = path_params(path)
    if len(set(in_path)) != len(in_path):
        raise ConnectorError("The path uses the same parameter twice.")
    for n in in_path:
        if n not in names:
            raise ConnectorError(f"The path uses {{{n}}}, but there is no parameter with that name.")
    if spec.get("mode") == "sql":
        if not (spec.get("sql") or "").strip():
            raise ConnectorError("Write the SQL query for this endpoint.")
    else:
        if not spec.get("table"):
            raise ConnectorError("Pick the table this endpoint reads from.")
        if not spec.get("fields"):
            raise ConnectorError("Pick at least one column to return.")
        for f in spec.get("filters") or []:
            if f.get("param") and f["param"] not in names:
                raise ConnectorError(f"A filter uses parameter “{f['param']}”, which is not defined.")
    build_item([None] * len(spec.get("fields") or []), spec.get("fields") or [])
    for token in _tokens(spec.get("payload")):
        root = token.split(".")[0]
        if root not in VARIABLES:
            raise ConnectorError(f"The payload uses {{{{{token}}}}}, which does not exist. Use one of: {', '.join(sorted(VARIABLES))}.")
        if root == "params" and token.count(".") and token.split(".")[1] not in names:
            raise ConnectorError(f"The payload uses {{{{{token}}}}}, but there is no parameter with that name.")
    if spec.get("mode") == "sql" and any(t.split(".")[0] == "total" for t in _tokens(spec.get("payload"))):
        raise ConnectorError("{{total}} is only available when the endpoint reads a table. With SQL, use {{count}} or {{has_more}}.")


def _tokens(value: Any) -> list[str]:
    if isinstance(value, str):
        return TOKEN_RE.findall(value)
    if isinstance(value, dict):
        return [t for k, v in value.items() for t in TOKEN_RE.findall(k) + _tokens(v)]
    if isinstance(value, list):
        return [t for v in value for t in _tokens(v)]
    return []


def build_item(row: list | tuple, fields: list[dict]) -> dict:
    """Place column values under their payload names. Dots make nested objects."""
    out: dict = {}
    for f, value in zip(fields, row):
        parts = (f.get("name") or f["column"]).split(".") if f.get("name") else [f["column"]]
        if any(not p for p in parts):
            raise ConnectorError(f"“{f['name']}” is not a usable field name. Check the dots.")
        spot = out
        for p in parts[:-1]:
            spot = spot.setdefault(p, {})
            if not isinstance(spot, dict):
                raise ConnectorError(f"“{p}” is used both as a value and as a group of fields.")
        if parts[-1] in spot:
            raise ConnectorError(f"Two columns are returned as “{'.'.join(parts)}”.")
        spot[parts[-1]] = value
    return out


def render(template: Any, scope: dict) -> Any:
    if isinstance(template, str):
        whole = TOKEN_RE.fullmatch(template.strip())
        if whole:
            return _lookup(whole.group(1), scope)
        return TOKEN_RE.sub(lambda m: T.to_text(v) if (v := _lookup(m.group(1), scope)) is not None else "", template)
    if isinstance(template, dict):
        return {k: render(v, scope) for k, v in template.items()}
    if isinstance(template, list):
        return [render(v, scope) for v in template]
    return template


def _lookup(token: str, scope: dict) -> Any:
    value: Any = scope
    for part in token.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def read_params(spec: dict, given: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for p in spec.get("params") or []:
        raw = given.get(p["name"])
        if raw is None or raw == "":
            raw = p.get("default")
        if raw is None or raw == "":
            if p.get("required"):
                raise RequestError(f"Parameter '{p['name']}' is required.")
            out[p["name"]] = None
            continue
        kind = p.get("type") or "text"
        if isinstance(raw, list) and kind == "text":
            out[p["name"]] = raw
            continue
        try:
            out[p["name"]] = T.coerce(raw, PARAM_KINDS[kind])
        except T.ConversionError:
            raise RequestError(f"Parameter '{p['name']}' has to be a valid {kind}.") from None
    return out


def _page(spec: dict, given: dict[str, Any]) -> tuple[int, int]:
    top = max(1, min(int(spec.get("max_limit") or 1000), 10000))
    default = max(1, min(int(spec.get("limit") or 100), top))

    def number(name: str, fallback: int, low: int) -> int:
        raw = given.get(name)
        if raw is None or raw == "":
            return fallback
        try:
            value = int(str(raw))
        except ValueError:
            value = low - 1
        if value < low:
            raise RequestError(f"Parameter '{name}' has to be a whole number of at least {low}.")
        return value
    return min(number("limit", default, 1), top), number("offset", 0, 0)


def execute(conn: Connector, spec: dict, given: dict[str, Any]) -> tuple[Any, int]:
    """Run an endpoint. Returns the response body and the number of records in it."""
    params = read_params(spec, given)
    single = spec.get("result") == "one"
    limit, offset = (1, 0) if single else _page(spec, given)
    fetch = limit if single else limit + 1  # one extra row tells whether there are more
    total = None
    payload = spec.get("payload")
    if spec.get("mode") == "sql":
        if not conn.supports_sql:
            raise ConnectorError("This database does not support SQL queries. Read from a table instead.")
        kinds = {p["name"]: p.get("type") or "text" for p in spec.get("params") or []}
        names, rows = conn.query(spec["sql"], {n: (kinds[n], v) for n, v in params.items()}, fetch, offset)
        fields = spec.get("fields") or [{"column": n} for n in names]
        lookup = {n.lower(): i for i, n in enumerate(names)}
        missing = [f["column"] for f in fields if f["column"].lower() not in lookup]
        if missing:
            raise ConnectorError(f"The query does not return a column called “{missing[0]}”.")
        rows = [tuple(r[lookup[f["column"].lower()]] for f in fields) for r in rows]
    else:
        fields = spec["fields"]
        filters = []
        for f in spec.get("filters") or []:
            value = f.get("value")
            if f.get("param"):
                value = params.get(f["param"])
                if value is None:
                    continue  # optional and not sent, so the filter does not apply
            filters.append(Filter(f["column"], f["op"], value))
        order = [(o["column"], bool(o.get("desc"))) for o in spec.get("order") or []]
        schema = spec.get("schema") or None
        try:
            conn.typed_filters(schema, spec["table"], filters)
        except ConnectorError as exc:
            if any(f.get("param") for f in spec.get("filters") or []) and "does not fit" in str(exc):
                raise RequestError(str(exc)) from None
            raise
        rows = [r for part in conn.read(schema, spec["table"], [f["column"] for f in fields], filters=filters,
                                        order=order, limit=fetch, offset=offset, batch=fetch) for r in part]
        if any(t.split(".")[0] == "total" for t in _tokens(payload)):
            total = conn.count(schema, spec["table"], filters)
    items = [build_item(r, fields) for r in rows[:limit]]
    if single and not items:
        raise RequestError(spec.get("not_found") or "No matching record was found.", 404)
    data = items[0] if single else items
    scope = {"data": data, "count": len(items), "total": total, "limit": limit, "offset": offset, "has_more": len(rows) > limit,
             "now": dt.datetime.now(dt.timezone.utc).replace(microsecond=0), "params": params}
    return (data if payload in (None, "") else render(payload, scope)), len(items)


class Router:
    """Finds the endpoint for a request. Fixed paths win over ones with parameters."""

    def __init__(self, endpoints: list[dict]):
        self.routes = []
        for e in endpoints:
            parts = e["path"].strip("/").split("/")
            self.routes.append(([p.startswith("{") for p in parts], parts, e))
        self.routes.sort(key=lambda r: r[0])

    def find(self, method: str, path: str) -> tuple[dict | None, dict[str, str], bool]:
        given = path.strip("/").split("/")
        path_known = False
        for flags, parts, e in self.routes:
            if len(parts) == len(given) and all(f or p == g for f, p, g in zip(flags, parts, given)):
                if e["method"] == method:
                    return e, {p[1:-1]: g for f, p, g in zip(flags, parts, given) if f}, True
                path_known = True
        return None, {}, path_known
