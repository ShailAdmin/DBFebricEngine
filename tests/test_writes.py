"""Endpoints that add, change and delete records, end to end on SQLite."""

import pytest

from test_app import client, endpoint, key, shop, source, spec  # noqa: F401

FIELDS = [{"name": "name", "type": "text", "required": True}, {"name": "email", "type": "text"}, {"name": "balance", "type": "number"}]


def writer(action, **kw):
    base = {"mode": "table", "table": "customers", "action": action, "params": [], "filters": [], "fields": [], "payload": {"count": "{{count}}", "data": "{{data}}"}}
    if action != "delete":
        base |= {"values": [{"column": p["name"], "param": p["name"]} for p in FIELDS] + [{"column": "joined", "now": True}, {"column": "city", "value": "Pune"}], "params": FIELDS}
    if action != "add":
        base |= {"filters": [{"column": "id", "op": "eq", "param": "id"}], "params": [{"name": "id", "type": "integer", "required": True}] + ([{**p, "required": False} for p in FIELDS] if action == "change" else [])}
        if action == "change":
            base["values"] = base["values"][:3]
    return base | kw


@pytest.fixture
def api(client, source):  # noqa: F811
    for path, method, s in (("/customers", "GET", spec()), ("/customers", "POST", writer("add", most=2)), ("/customers/{id}", "PATCH", writer("change")), ("/customers/{id}", "DELETE", writer("delete"))):
        r = endpoint(client, source, path, s, method)
        assert r.status_code == 200, r.text
    client.headers.update({"X-API-Key": client.post("/internal/keys", json={"name": "w", "writes": True}).json()["key"]})
    return client


def test_life_of_a_record(api):
    r = api.post("/api/customers", json={"name": "Dana", "balance": 7.5})
    assert r.status_code == 201, r.text
    new = r.json()["data"]
    assert new["id"] == 4 and new["name"] == "Dana" and new["city"] == "Pune"
    assert api.patch("/api/customers/4", json={"balance": 8, "email": None}).json() == {"count": 1, "data": {"balance": 8, "email": None}}
    row = next(c for c in api.get("/api/customers").json() if c["id"] == 4)
    assert row["balance"] == 8 and row["profile"] == {"name": "Dana", "city": "Pune"}
    assert api.delete("/api/customers/4").json() == {"count": 1, "data": None}
    assert api.delete("/api/customers/4").status_code == 404
    assert api.put("/api/customers/4", json={}).status_code == 405
    assert len(api.post("/api/customers", json=[{"name": "E"}, {"name": "F"}]).json()["data"]) == 2


@pytest.mark.parametrize("body,status", [({}, 400), ({"name": None}, 400), ({"name": "x", "nam": 1}, 400), ({"name": "x", "balance": "much"}, 400), ({"name": {"a": 1}}, 400), ([], 400),
                                         ([{"name": "x"}] * 3, 400), ([{"name": "x"}, {"balance": 1}], 400), ([{"name": "x"}, 5], 400), ({"name": "x", "email": "e" * 81}, 400), ("text", 400)])
def test_bad_bodies_change_nothing(api, body, status):
    r = api.post("/api/customers", json=body)
    assert r.status_code == status and r.json()["error"], r.text
    assert len(api.get("/api/customers").json()) == 3


def test_only_a_key_with_permission_writes(api, client):  # noqa: F811
    plain = key(client)
    assert client.get("/api/customers", headers=plain).status_code == 200
    assert client.delete("/api/customers/1", headers=plain).status_code == 403
    assert client.delete("/api/customers/1", headers={"X-API-Key": ""}).status_code == 401
    listed = client.get("/docs/openapi.json", headers=plain).json()["paths"]
    assert list(listed) == ["/customers"] and list(listed["/customers"]) == ["get"]
    ids = {(e["method"], e["path"]): e["id"] for e in client.get("/internal/endpoints").json()}
    one = key(client, [ids["DELETE", "/customers/{id}"]])
    assert client.delete("/api/customers/2", headers=one).status_code == 200
    assert client.delete("/api/customers/1", headers=one).status_code == 409  # orders still point at it
    assert client.get("/api/customers", headers=one).status_code == 403


@pytest.mark.parametrize("method,s", [
    ("POST", writer("add", public=True)), ("GET", writer("add")), ("DELETE", writer("delete", filters=[])), ("DELETE", writer("delete", filters=[{"column": "city", "op": "eq", "value": "Pune"}])),
    ("DELETE", writer("delete", most=0)), ("DELETE", writer("delete", most=5000)), ("PATCH", writer("change", values=[])), ("PATCH", writer("change", values=[{"column": "id", "param": "id"}])),
    ("PATCH", writer("change", payload={"t": "{{total}}"})), ("POST", writer("add", mode="sql", sql="delete from customers")), ("POST", writer("explode"))])
def test_unsafe_definitions_are_refused(client, source, method, s):  # noqa: F811
    path = "/x" if s["action"] in ("add", "explode") else "/x/{id}"
    assert endpoint(client, source, path, s, method).status_code == 400


def test_documentation(api):
    paths = api.get("/internal/docs").json()["paths"]
    add = paths["/customers"]["post"]
    body = add["requestBody"]["content"]["application/json"]["schema"]
    assert "201" in add["responses"] and body["required"] == ["name"] and "up to 2" in body["description"]
    assert add["responses"]["201"]["content"]["application/json"]["example"]["data"]["balance"] == 10.5
    edit = paths["/customers/{id}"]["patch"]
    assert [p["in"] for p in edit["parameters"]] == ["path"] and {"404", "409"} <= set(edit["responses"])
    assert "requestBody" not in paths["/customers/{id}"]["delete"]
