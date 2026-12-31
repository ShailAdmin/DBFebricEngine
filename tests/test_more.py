"""Limits on API keys, documentation, changing values, and copying indexes and foreign keys."""

import sqlite3
import time

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from test_automation import run, world  # noqa: F401

from dbfabric import security, transform


def endpoint(c, path="/items", **spec):
    body = {"name": "Items", "method": spec.pop("method", "GET"), "path": path, "connection_id": c.ids[0], "spec": {
        "mode": "table", "table": "items", "fields": [{"column": "id"}, {"column": "name", "name": "who.name"}, {"column": "changed"}], "result": "list", **spec}}
    r = c.post("/internal/endpoints", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def make_key(c, **more):
    r = c.post("/internal/keys", json={"name": "App", **more})
    assert r.status_code == 200, r.text
    return r.json()["id"], {"X-API-Key": r.json()["key"]}


# ---- limits -----------------------------------------------------------------
def test_expiry_and_limit(world, monkeypatch):  # noqa: F811
    c = world
    eid = endpoint(c)
    kid, key = make_key(c, expires=time.time() + 60, per_minute=3)
    clock = [time.time() // 60 * 60 + 5]
    monkeypatch.setattr(security.time, "time", lambda: clock[0])
    c.store.run("UPDATE api_keys SET expires=?", clock[0] + 600)
    answers = [c.get("/api/items", headers=key) for _ in range(6)]
    assert [r.status_code for r in answers] == [200, 200, 200, 429, 429, 429]
    assert [r.headers["x-ratelimit-remaining"] for r in answers[:4]] == ["2", "1", "0", "0"] and answers[3].headers["retry-after"] == "55"
    assert len(c.get(f"/internal/endpoints/{eid}/calls").json()) == 4  # the flood is one line
    clock[0] += 60
    assert c.get("/api/items", headers=key).status_code == 200
    c.put(f"/internal/keys/{kid}", json={"name": "App", "expires": clock[0] - 1})
    r = c.get("/api/items", headers=key)
    assert r.status_code == 401 and "expired" in r.json()["error"]
    c.put(f"/internal/keys/{kid}", json={"name": "Renamed"})
    assert [c.get("/api/items", headers=key).status_code for _ in range(5)] == [200] * 5
    assert c.get("/internal/keys").json()[0]["name"] == "Renamed"


@pytest.mark.parametrize("bad", [{"per_minute": 0}, {"expires": -1}, {"endpoints": []}])
def test_bad_limits(world, bad):  # noqa: F811
    kid, _ = make_key(world)
    assert world.put(f"/internal/keys/{kid}", json={"name": "x", **bad}).status_code in (400, 422)


# ---- documentation ----------------------------------------------------------
def test_documentation(world):  # noqa: F811
    c = world
    a = endpoint(c, "/items", payload={"ok": True, "n": "{{count}}", "rows": "{{data}}"}, params=[{"name": "city", "type": "text", "about": "Where"}], about="Everything we sell")
    b = endpoint(c, "/items/{id}", result="one", params=[{"name": "id", "type": "integer", "required": True}])
    endpoint(c, "/open", public=True, method="POST", params=[{"name": "q", "type": "integer", "required": True}])
    out = TestClient(c.app)
    assert list(out.get("/docs/openapi.json").json()["paths"]) == ["/open"]
    _, one = make_key(c, endpoints=[b])
    assert sorted(out.get("/docs/openapi.json", headers=one).json()["paths"]) == ["/items/{id}", "/open"]
    _, every = make_key(c)
    doc = out.get("/docs/openapi.json", headers=every).json()
    assert doc == c.get("/internal/docs").json() and a
    op = doc["paths"]["/items"]["get"]
    assert op["description"] == "Everything we sell" and [p["name"] for p in op["parameters"]] == ["city", "limit", "offset"] and op["parameters"][0]["description"] == "Where"
    row = op["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["rows"]["items"]["properties"]
    assert row["who"]["properties"]["name"]["type"] == ["string", "null"] and row["changed"]["format"] == "date-time" and row["id"]["type"] == "integer"
    assert op["responses"]["200"]["content"]["application/json"]["example"] == {"ok": True, "n": 1, "rows": [{"id": 1, "who": {"name": "text"}, "changed": "2026-01-31T10:30:00Z"}]}
    assert doc["paths"]["/items/{id}"]["get"]["parameters"][0] | {} == {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}
    post = doc["paths"]["/open"]["post"]
    assert post["security"] == [] and post["requestBody"]["content"]["application/json"]["schema"]["required"] == ["q"]
    assert out.get("/docs/openapi.json", headers={"X-API-Key": "wrong"}).status_code == 401
    assert out.get("/docs").status_code == 200 and "text/html" in out.get("/docs").headers["content-type"]


def test_documentation_is_valid_openapi(world):  # noqa: F811
    validator = pytest.importorskip("openapi_spec_validator")
    endpoint(world, "/items/{id}", result="one", params=[{"name": "id", "type": "integer", "required": True}], payload=["x {{now}}", None, 1.5, "{{params.id}}"])
    endpoint(world, "/p", method="POST", params=[{"name": "d", "type": "date", "default": "2024-01-01"}])
    validator.validate(world.get("/internal/docs").json())


# ---- changing values --------------------------------------------------------
@pytest.mark.parametrize("change,value,want", [
    ({"do": "mask", "keep": 4}, "9876543210", "******3210"), ({"do": "mask", "keep": 4}, "321", "***"), ({"do": "mask"}, "abc", "***"), ({"do": "mask", "keep": 2}, 12345, "***45"),
    ({"do": "email"}, "asha@example.com", "a***@example.com"), ({"do": "email"}, "a@b.c", "*@b.c"), ({"do": "email"}, "nothing", "*******"),
    ({"do": "empty"}, "x", None), ({"do": "fixed", "value": "v"}, None, "v"), ({"do": "fill", "value": "v"}, None, "v"), ({"do": "fill", "value": "v"}, "x", "x"),
    ({"do": "replace", "pairs": [{"from": "M", "to": "Male"}]}, "M", "Male"), ({"do": "replace", "pairs": [{"from": "M", "to": "Male"}]}, "F", "F"), ({"do": "replace", "pairs": [{"from": "1", "to": "9"}]}, 1, "9"),
    ({"do": "trim"}, " a ", "a"), ({"do": "upper"}, "a", "A"), ({"do": "mask"}, None, None), ({"do": "template", "text": "{a} {b}"}, "x", "1")])
def test_changes(change, value, want):
    assert transform.apply(change, value, {"a": 1, "b": None}, b"k") == want


def test_scramble_needs_the_secret():
    a, b, other = (transform.apply({"do": "hash"}, "asha", {}, k) for k in (b"1", b"1", b"2"))
    assert a == b != other and len(a) == 64


def test_new_columns_fit_the_changed_value():
    short = {"kind": "string", "length": 1}
    assert transform.result_type({"do": "replace", "pairs": [{"from": "F", "to": "Female"}]}, short)["length"] == 6
    assert transform.result_type({"do": "fill", "value": "None"}, short)["length"] == 4 and transform.result_type({"do": "upper"}, short) == short


def mapped(c, columns, **more):
    return {"name": "M", "source_id": c.ids[0], "target_id": c.ids[1], "spec": {"check": "values", "tables": [{"source": "items", "columns": columns, **more}]}}


def test_values_change_on_the_way(world):  # noqa: F811
    c = world
    body = mapped(c, [{"source": "id", "target": "id"}, {"source": "name", "target": "name", "change": {"do": "template", "text": "{name}-{id}"}}, {"source": "changed", "target": "year", "change": {"do": "year"}}])
    p = c.post("/internal/migrations/preview", json=body | {"table": "items"})
    assert p.status_code == 200, p.text
    assert p.json()["before"][0] == ["1", "a", "2024-01-01T10:00:00"] and p.json()["after"][0] == ["1", "a-1", "2024-01-01T00:00:00"] and p.json()["changed"] == [False, True, True]
    mid = c.post("/internal/migrations", json=body).json()["id"]
    r = run(c, mid)
    assert r["status"] == "done" and "All 3" in r["tables"][0]["check"]["text"], r
    assert c.dst.execute("select id, name from items").fetchall() == [(1, "a-1"), (2, "b-2"), (3, "c-3")]


@pytest.mark.parametrize("column,change,word", [
    ("id", {"do": "mask", "keep": 1}, "same key"), ("name", {"do": "year"}, "not a date"), ("id", {"do": "upper"}, "not text"), ("name", {"do": "template", "text": "{gone}"}, "no column called gone"),
    ("name", {"do": "template", "text": "x"}, "braces"), ("name", {"do": "boom"}, "unknown change"), ("name", {"do": "mask", "keep": -1}, "0 to 20"), ("changed", {"do": "fixed", "value": "soon"}, "cannot store"),
    ("id", {"do": "replace", "pairs": [{"from": "1", "to": "x"}]}, "cannot store")])
def test_bad_changes_are_explained(world, column, change, word):  # noqa: F811
    cols = [{"source": n, "target": n, **({"change": change} if n == column else {})} for n in ("id", "name", "changed")]
    plan = world.post("/internal/migrations/check", json=mapped(world, cols)).json()[0]
    assert word in " ".join(plan["problems"]), plan


# ---- indexes and foreign keys -----------------------------------------------
def test_structure_into_sqlite(world):  # noqa: F811
    c = world
    c.src.executescript("create unique index items_name on items(name); create index items_two on items(changed, name); create index items_some on items(name) where id > 1;"
                        "create table parts (id integer primary key, item integer references items(id));")
    body = {"name": "S", "source_id": c.ids[0], "target_id": c.ids[1], "spec": {"structure": True, "tables": [{"source": "items", "mode": "upsert", "keys": ["id"]}, {"source": "parts", "mode": "replace"}]}}
    mid = c.post("/internal/migrations", json=body).json()["id"]
    r = run(c, mid)
    items, parts = (t["structure"] for t in r["tables"])
    assert sorted(items["made"]) == ["index on changed, name", "unique index on name"], items
    assert r["status"] == "done" and "items_some" in items["left"][0]
    assert "SQLite cannot" in parts["left"][0]
    r = run(c, mid, 2)
    assert "made" not in str(r["tables"][0]["structure"]["made"]) and r["tables"][0]["structure"]["made"] == []  # nothing twice
    with pytest.raises(sqlite3.IntegrityError):
        c.dst.execute("insert into items(id, name) values (50, 'a')")


STRUCTURE = """
drop table if exists st_{e}_line; drop table if exists st_{e}_order; drop table if exists st_{e}_person;
create table st_{e}_person (id bigint primary key, email varchar(80) unique, boss bigint references st_{e}_person(id), note text);
create table st_{e}_order (id bigint primary key, person bigint not null references st_{e}_person(id) on delete cascade, code varchar(20), day date);
create index st_{e}_order_day on st_{e}_order(day, code); create index st_{e}_order_low on st_{e}_order(lower(code));
create table st_{e}_line (order_id bigint references st_{e}_order(id), line int, what varchar(20), primary key (order_id, line));
insert into st_{e}_person values (1,'a@x',null,'n'),(2,null,1,'n'),(3,null,1,'n'); insert into st_{e}_order values (10,1,'A','2024-01-01'),(11,2,'B','2024-01-02'); insert into st_{e}_line values (10,1,'x'),(11,1,'y');
"""


@pytest.mark.parametrize("engine", ["cockroachdb", "mysql", "mariadb", "mssql", "oracle", "postgresql", "db2"])
def test_structure_on_real_servers(lab, live, engine):
    lab.add("pg", "postgresql", live["postgresql"])
    config = dict(live[engine])
    if engine == "postgresql":  # the same server, in another schema
        with lab.pool.get(lab.ids["pg"]).engine.begin() as c:
            c.execute(sa.text("create schema if not exists other"))
    lab.add("to", engine, config)
    pg, to = lab.pool.get(lab.ids["pg"]), lab.pool.get(lab.ids["to"])
    space = "other" if engine == "postgresql" else to.default_schema()
    e = engine[:2]
    names = [f"st_{e}_{n}" for n in ("person", "order", "line")]
    with to.engine.begin() as c:
        for n in reversed(names):
            if sa.inspect(c).has_table(n, schema=space):
                sa.Table(n, sa.MetaData(), schema=space).drop(c)
    with pg.engine.begin() as c:
        for part in STRUCTURE.format(e=e).split(";"):
            if part.strip():
                c.execute(sa.text(part))
    tables = [{"source": n, "mode": "replace"} for n in names]
    r = lab.migrate("pg", "to", tables, target_schema=space, structure=True, check="values")
    person, order, line = (t.get("structure") for t in r["tables"])
    assert r["status"] == "done", r
    assert person["made"] == ["unique index on email"] and "circle" in person["left"][0], person
    assert order["made"] == ["index on day, code", f"foreign key on person to {names[0]}"] and "expression" in order["left"][0], order
    assert line["made"] == [f"foreign key on order_id to {names[1]}"], line
    with to.engine.connect() as c:
        insp = sa.inspect(c)
        assert insp.get_foreign_keys(names[1], schema=space)[0]["options"].get("ondelete") == "CASCADE"
        assert any(i["unique"] and i["column_names"] == ["email"] for i in insp.get_indexes(names[0], schema=space))
    r = lab.wait(lab.runner.start(r["migration_id"]))  # a second run loads in the right order and adds nothing twice
    assert r["status"] == "done" and not any(t["structure"]["made"] for t in r["tables"] if t.get("structure")), r


@pytest.mark.parametrize("engine", ["mysql", "mssql", "oracle", "mongodb", "cassandra", "dynamodb"])
def test_masking_on_real_servers(lab, live, engine):
    from test_engines import drop
    lab.add("pg", "postgresql", live["postgresql"])
    lab.add("to", engine, live[engine])
    pg, to, name = lab.pool.get(lab.ids["pg"]), lab.pool.get(lab.ids["to"]), f"mask_{engine}"
    drop(to, None, name)
    drop(pg, None, name)
    with pg.engine.begin() as c:
        c.execute(sa.text(f"create table {name} (id int primary key, phone bigint, email varchar(60), born date, doc jsonb)"))
        c.execute(sa.text(f"insert into {name} values (1, 9876543210, 'asha@example.com', '1990-05-06', '{{\"a\": 1}}'), (2, null, null, null, null)"))
    r = lab.migrate("pg", "to", [{"source": name, "columns": [{"source": "id", "target": "id"}, {"source": "phone", "target": "phone", "change": {"do": "mask", "keep": 3}},
                                                               {"source": "email", "target": "email", "change": {"do": "hash"}}, {"source": "born", "target": "born", "change": {"do": "year"}},
                                                               {"source": "doc", "target": "doc", "change": {"do": "fill", "value": "{}"}}]}], check="values")
    assert r["status"] == "done", r
    rows = {int(x[0]): x for part in to.read(None, name, ["id", "phone", "email", "born"]) for x in part}
    assert rows[1][1] == "*******210" and len(rows[1][2]) == 64 and str(rows[1][3]).startswith("1990-01-01") and rows[2][1] is None
