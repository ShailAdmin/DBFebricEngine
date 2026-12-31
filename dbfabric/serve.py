"""Runs user-defined API endpoints: request in, database read or changed, shaped JSON out."""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import re
from typing import Any

import simplejson

from . import types as T
from .connectors import Connector, ConnectorError, Filter, Refused

PATH_RE = re.compile(r"^/[A-Za-z0-9_\-.~]+(?:/(?:[A-Za-z0-9_\-.~]+|\{[A-Za-z_][A-Za-z0-9_]*\}))*$")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")
PARAM_KINDS = {"text": "text", "integer": "integer", "number": "decimal", "boolean": "boolean", "date": "date", "datetime": "datetime", "json": "json"}
METHODS = {"read": ("GET", "POST"), "add": ("POST", "PUT"), "change": ("PATCH", "PUT", "POST"), "delete": ("DELETE", "POST")}
MOST = 1000  # records one call can add, change or delete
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
    action = action_of(spec)
    if action not in METHODS:
        raise ConnectorError("Choose what the endpoint does.")
    if method not in METHODS[action]:
        raise ConnectorError(f"The method has to be {' or '.join(METHODS[action])}.")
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
    if action != "read":
        _check_write(action, spec, names, in_path)
    elif spec.get("mode") == "sql":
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
        if action != "read" and root not in ("data", "count", "now", "params"):
            raise ConnectorError(f"{{{{{token}}}}} is only available when the endpoint reads records.")
    if action == "read" and spec.get("mode") == "sql" and any(t.split(".")[0] == "total" for t in _tokens(spec.get("payload"))):
        raise ConnectorError("{{total}} is only available when the endpoint reads a table. With SQL, use {{count}} or {{has_more}}.")


def action_of(spec: dict) -> str:
    return spec.get("action") or "read"


def _check_write(action: str, spec: dict, names: list[str], in_path: list[str]) -> None:
    if spec.get("public"):
        raise ConnectorError("An endpoint that changes data always needs an API key.")
    if spec.get("mode") == "sql":
        raise ConnectorError("An endpoint that changes data works on a table, not on a SQL query.")
    if not spec.get("table"):
        raise ConnectorError("Pick the table this endpoint changes.")
    most = spec.get("most", 1)
    if isinstance(most, bool) or not isinstance(most, int) or not 1 <= most <= MOST:
        raise ConnectorError(f"The most records in one call has to be a whole number from 1 to {MOST:,}.")
    values = spec.get("values") or []
    if action in ("add", "change"):
        if not values:
            raise ConnectorError("Pick at least one column to fill.")
        if len({v["column"] for v in values}) != len(values):
            raise ConnectorError("A column is filled twice.")
    conditions = spec.get("filters") or []
    if action in ("change", "delete"):
        if not conditions:
            raise ConnectorError("Add at least one condition, so that a call can never touch the whole table.")
        if not any(f.get("param") for f in conditions):
            raise ConnectorError("At least one condition has to use a value from the request.")
    used = [v.get("param") for v in (values if action != "delete" else [])] + [f.get("param") for f in (conditions if action != "add" else [])]
    for n in used:
        if n and n not in names:
            raise ConnectorError(f"“{n}” is used, but there is no value from the request with that name.")
    if action == "change" and {v.get("param") for v in values} & {f["param"] for f in conditions if f.get("param")}:
        raise ConnectorError("A value from the request cannot both find the record and change it. Give them different names.")
    for n in in_path:
        if n not in used:
            raise ConnectorError(f"The path uses {{{n}}}, but nothing uses that value.")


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
    if action_of(spec) != "read":
        return change(conn, spec, given)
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


def _sent(spec: dict, given: dict[str, Any], must: set[str]) -> dict[str, Any]:
    """The values in a request that changes data. One that was not sent stays out, and null means empty."""
    known = {p["name"]: p for p in spec.get("params") or []}
    odd = next((n for n in given if n not in known), None)
    if odd is not None:
        raise RequestError(f"This endpoint has no value called '{odd}'.")
    out = {}
    for n, p in known.items():
        if n not in given and p.get("default") not in (None, ""):
            given = {**given, n: p["default"]}
        if n not in given:
            if p.get("required") or n in must:
                raise RequestError(f"Parameter '{n}' is required.")
            continue
        raw, kind = given[n], p.get("type") or "text"
        if raw is None or raw == "" and n in must:
            if p.get("required") or n in must:
                raise RequestError(f"Parameter '{n}' cannot be empty.")
            out[n] = None
            continue
        if kind == "json" or n in must and isinstance(raw, list):
            out[n] = raw
            continue
        try:
            if isinstance(raw, (dict, list)):
                raise T.ConversionError("a single value was expected")
            out[n] = T.coerce(raw, PARAM_KINDS[kind])
        except T.ConversionError:
            raise RequestError(f"Parameter '{n}' has to be a valid {kind}.") from None
    return out


def _fit(value: Any, column: Any, name: str) -> Any:
    """Turn a value from a request into what the column holds."""
    kind = column.type["kind"]
    if value is None:
        return None
    try:
        if kind == "binary" and isinstance(value, str):
            return base64.b64decode(value, validate=True)
        if kind == "json" and not isinstance(value, str):
            return value
        return T.coerce(value, kind, column.type.get("length"))
    except binascii.Error:
        raise RequestError(f"'{name}' has to be base64 text.") from None
    except T.ConversionError as exc:
        raise RequestError(f"'{name}' does not fit the column: {exc}.") from None


def change(conn: Connector, spec: dict, given: dict[str, Any], records: list | None = None) -> tuple[Any, int]:
    """Run an endpoint that adds, changes or deletes records. Returns the response body and how many it touched."""
    action, table, schema = action_of(spec), spec["table"], spec.get("schema") or None
    most, single = int(spec.get("most") or 1), records is None
    if records is not None:
        if action != "add" or most < 2:
            raise RequestError("The request body has to be a JSON object.")
        if not records or len(records) > most:
            raise RequestError(f"Send between 1 and {most:,} records.")
        if any(not isinstance(r, dict) for r in records):
            raise RequestError("Every record has to be a JSON object.")
    conditions = (spec.get("filters") or []) if action != "add" else []
    must = {f["param"] for f in conditions if f.get("param")}
    info = {c.name: c for c in conn.columns(schema, table)}
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    def fill(params: dict) -> dict:
        row = {}
        for v in spec.get("values") or []:
            c = info.get(v["column"])
            if c is None:
                raise ConnectorError(f"The table no longer has a column called “{v['column']}”.")
            if v.get("param"):
                if v["param"] in params:
                    row[c.name] = _fit(params[v["param"]], c, v["param"])
            else:
                row[c.name] = _fit(now if v.get("now") else v.get("value"), c, c.name)
        return row
    names = {v["column"]: v.get("param") or v["column"] for v in spec.get("values") or []}

    def shown(row: dict) -> dict:
        return {names.get(c, c): v for c, v in row.items()}
    try:
        if action == "add":
            sent = [_sent(spec, {**r, **given}, must) for r in (records if records is not None else [{}])]
            rows = [fill(p) for p in sent]
            if any(not r for r in rows):
                raise RequestError("Send at least one value.")
            done = [shown(r) for r in conn.add(schema, table, rows)]
            data, count, params = done[0] if single else done, len(done), sent[0] if single else {}
        else:
            params = _sent(spec, given, must)
            filters = [Filter(f["column"], f["op"], params[f["param"]] if f.get("param") else f.get("value")) for f in conditions]
            try:
                conn.typed_filters(schema, table, filters)
            except ConnectorError as exc:
                raise (RequestError(str(exc)) if "does not fit" in str(exc) else exc) from None
            if action == "change":
                if not any(v.get("param") in params for v in spec["values"] if v.get("param")) and any(v.get("param") for v in spec["values"]):
                    raise RequestError("Send at least one value to change.")
                row = fill(params)
                count, data = conn.change(schema, table, row, filters, most), shown(row)
            else:
                count, data = conn.remove(schema, table, filters, most), None
            if not count:
                raise RequestError(spec.get("not_found") or "No matching record was found.", 404)
    except Refused as exc:
        raise RequestError(str(exc), 409) from None
    payload = spec.get("payload")
    if payload in (None, ""):
        return data, count
    return render(payload, {"data": data, "count": count, "now": now, "params": params}), count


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
