"""Describes the endpoints in the OpenAPI format, for the documentation page and for other tools."""

from __future__ import annotations

import re
import time
from typing import Any

from . import COMPANY, serve
from .pool import Pool

KINDS: dict[str, dict] = {
    "integer": {"type": "integer"}, "decimal": {"type": "number"}, "float": {"type": "number"}, "number": {"type": "number"}, "boolean": {"type": "boolean"},
    "date": {"type": "string", "format": "date"}, "time": {"type": "string", "format": "time"}, "datetime": {"type": "string", "format": "date-time"},
    "datetimetz": {"type": "string", "format": "date-time"}, "uuid": {"type": "string", "format": "uuid"}, "binary": {"type": "string", "contentEncoding": "base64"}, "json": {}, "any": {}}
SAMPLES = {"integer": 1, "number": 10.5, "boolean": True, "date": "2026-01-31", "time": "10:30:00", "date-time": "2026-01-31T10:30:00Z", "uuid": "3fa85f64-5717-4562-b3fc-2c963f66afa6"}


class Types:
    """Column types of the tables behind endpoints, remembered so that the page does not wait for databases."""

    def __init__(self, pool: Pool):
        self.pool = pool
        self.known: dict[tuple, tuple[float, dict]] = {}
        self.down: dict[int, float] = {}

    def of(self, e: dict) -> dict[str, tuple[str, bool]]:
        spec = e["spec"]
        if spec.get("mode") == "sql" or time.monotonic() < self.down.get(e["connection_id"], 0):
            return {}
        key = (e["connection_id"], spec.get("schema"), spec["table"])
        hit = self.known.get(key)
        if hit and time.monotonic() < hit[0]:
            return hit[1]
        try:
            found = {c.name: (c.type["kind"], c.nullable and not c.pk) for c in self.pool.get(e["connection_id"]).columns(spec.get("schema") or None, spec["table"])}
        except Exception:  # the page is still useful without types
            self.down[e["connection_id"]] = time.monotonic() + 300
            return {}
        self.known[key] = (time.monotonic() + 600, found)
        return found


def _schema(kind: str | None, nullable: bool = False) -> dict:
    s = dict(KINDS.get(kind or "", {"type": "string"})) if kind else {}
    if nullable and "type" in s:
        s["type"] = [s["type"], "null"]
    return s


def _sample(s: dict) -> Any:
    if "example" in s:
        return s["example"]
    kind = s.get("type")
    kind = kind[0] if isinstance(kind, list) else kind
    if kind == "null":
        return None
    if kind == "object":
        return {k: _sample(v) for k, v in s.get("properties", {}).items()}
    if kind == "array":
        return [_sample(s["items"])]
    return SAMPLES.get(s.get("format") or kind, "text" if kind else None)


def _item(e: dict, types: dict) -> dict:
    fields = e["spec"].get("fields") or []
    if not fields:
        return {"type": "object"}

    def wrap(v: Any) -> dict:
        return {"type": "object", "properties": {k: wrap(x) for k, x in v.items()}} if isinstance(v, dict) else v[0]
    return wrap(serve.build_item([(_schema(*types[f["column"]]) if f["column"] in types else {},) for f in fields], fields))


def _body(template: Any, data: dict, params: dict[str, dict]) -> dict:
    """The schema of the payload a template produces."""
    if template in (None, ""):
        return data
    if isinstance(template, dict):
        return {"type": "object", "properties": {k: _body(v, data, params) for k, v in template.items()}}
    if isinstance(template, list):
        return {"type": "array", "items": _body(template[0], data, params) if template else {}}
    if isinstance(template, str):
        whole = serve.TOKEN_RE.fullmatch(template.strip())
        if not whole:
            return {"type": "string", "example": template}
        root, _, rest = whole.group(1).partition(".")
        if root == "data":
            return data if not rest else {}
        if root == "params":
            return params.get(rest, {"type": "object"})
        return {"now": KINDS["datetime"], "has_more": {"type": "boolean"}}.get(root, {"type": "integer"})
    return {"type": "boolean" if isinstance(template, bool) else "integer" if isinstance(template, int) else "number" if isinstance(template, float) else "null", "example": template}


def _written(spec: dict, columns: dict, params: dict[str, dict]) -> dict:
    """What a call that changes data gives back: the values it wrote."""
    if spec.get("action") == "delete":
        return {"type": "null"}
    names = {v.get("param") or v["column"]: v for v in spec.get("values") or []}
    return {"type": "object", "properties": {n: _schema(*columns[v["column"]]) if v["column"] in columns else params.get(n, {}) for n, v in names.items()}}


def build(endpoints: list[dict], types: Types, server: str, version: str) -> dict:
    def problem(what: str) -> dict:
        return {"description": what, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    paths: dict[str, dict] = {}
    for e in endpoints:
        spec, in_path = e["spec"], serve.path_params(e["path"])
        known = {p["name"]: _schema({"text": "string"}.get(k := p.get("type") or "text", k)) for p in spec.get("params") or []}
        item = _item(e, types.of(e))
        single = spec.get("result") == "one"
        parameters, body = [], {}
        action = serve.action_of(spec)
        given = [(p["name"], known[p["name"]] | ({"default": p["default"]} if p.get("default") else {}), bool(p.get("required")), p.get("about") or "") for p in spec.get("params") or []]
        if action != "read":
            columns = types.of(e)
            item = _written(spec, columns, known)
            single = action != "add"
        elif not single:
            top = int(spec.get("max_limit") or 1000)
            given += [("limit", {"type": "integer", "minimum": 1, "maximum": top, "default": min(int(spec.get("limit") or 100), top)}, False, "How many records to return."),
                      ("offset", {"type": "integer", "minimum": 0, "default": 0}, False, "How many records to skip, for reading the next page.")]
        for name, schema, required, about in given:
            if e["method"] in ("POST", "PUT", "PATCH") and name not in in_path:
                body[name] = (schema | ({"description": about} if about else {}), required)
            else:
                parameters.append({"name": name, "in": "path" if name in in_path else "query", "required": required or name in in_path, "schema": schema} | ({"description": about} if about else {}))
        data = item if single or action != "read" else {"type": "array", "items": item}
        answer = _body(spec.get("payload"), data, known)
        op: dict[str, Any] = {
            "operationId": re.sub(r"\W+", "_", f"{e['method'].lower()}{e['path']}").strip("_"), "summary": e["name"], "parameters": parameters,
            "responses": {"201" if action == "add" else "200": {"description": "The answer", "content": {"application/json": {"schema": answer, "example": _sample(answer)}}},
                          "400": problem("A value in the request is missing or not valid."), "502": problem("The database behind this endpoint could not answer.")},
            "security": [] if spec.get("public") else [{"ApiKey": []}]}
        if spec.get("about"):
            op["description"] = spec["about"]
        if body:
            needed = [n for n, (_, r) in body.items() if r]
            op["requestBody"] = {"required": bool(needed), "content": {"application/json": {"schema": {"type": "object", "properties": {n: s for n, (s, _) in body.items()}} | ({"required": needed} if needed else {})}}}
        if action == "add" and int(spec.get("most") or 1) > 1 and "requestBody" in op:
            one = op["requestBody"]["content"]["application/json"]["schema"]
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": one | {"description": f"To add several records in one call, send a list of up to {spec['most']:,} of these objects."}}}}
        if action != "read":
            op["responses"]["409"] = problem("The table did not accept the change, or more records match than one call may change. Nothing was changed.")
        if single:
            op["responses"]["404"] = problem(spec.get("not_found") or "No matching record was found.")
        if not spec.get("public"):
            op["responses"] |= {"401": problem("The API key is missing, wrong or expired."), "403": problem("The API key is not allowed to call this endpoint."),
                                "429": problem("The API key has made too many requests. The Retry-After header says how many seconds to wait.")}
        op["responses"] = dict(sorted(op["responses"].items()))
        paths.setdefault(e["path"], {})[e["method"].lower()] = op
    return {"openapi": "3.1.0", "info": {"title": "DB Fabric API", "version": version, "contact": {"name": COMPANY}}, "servers": [{"url": server}], "paths": paths,
            "components": {"securitySchemes": {"ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}},
                           "schemas": {"Error": {"type": "object", "properties": {"error": {"type": "string"}}}}}}
