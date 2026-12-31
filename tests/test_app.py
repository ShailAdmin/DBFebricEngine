"""The console API and user-defined endpoints, end to end on SQLite. Needs no server."""

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from dbfabric import security, serve
from dbfabric.app import create_app
from dbfabric.connectors import ConnectorError
from dbfabric.connectors.sql import check_select
from dbfabric.store import Store


@pytest.fixture
def shop(tmp_path):
    path = tmp_path / "shop.db"
    db = sqlite3.connect(path)
    db.executescript("""
      create table customers (id integer primary key, name text not null, email varchar(80), city text, joined date, balance numeric(10,2));
      insert into customers values (1,'Asha','asha@example.com','Pune','2024-01-05',10.50),(2,'Ben','ben@example.com','Leeds','2024-03-01',0),
        (3,'Chen',null,'Pune','2025-06-30',99.99);
      create table orders (id integer primary key, customer_id integer not null references customers(id), total numeric(10,2));
      insert into orders values (10,1,5),(11,1,7.25),(12,3,1);
    """)
    db.commit()
    db.close()
    return path


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path / "data"))
    store = Store()
    with TestClient(create_app(store), headers={"X-DBFabric": "1"}) as c:
        c.store = store
        code = security.setup_code(store)
        assert c.post("/internal/setup", json={"code": "nope", "username": "admin", "password": "correct horse"}).status_code == 400
        assert c.post("/internal/setup", json={"code": code, "username": "admin", "password": "correct horse"}).status_code == 200
        yield c


@pytest.fixture
def source(client, shop):
    r = client.post("/internal/connections", json={"name": "Shop", "engine": "sqlite", "config": {"path": str(shop)}})
    assert r.json()["ok"] == 1, r.text
    return r.json()["id"]


def spec(**kw):
    return {"mode": "table", "table": "customers", "fields": [{"column": "id"}, {"column": "name", "name": "profile.name"}, {"column": "city", "name": "profile.city"},
            {"column": "balance"}], "params": [], "filters": [], **kw}


def endpoint(client, cid, path, s, method="GET"):
    return client.post("/internal/endpoints", json={"name": path, "method": method, "path": path, "connection_id": cid, "enabled": True, "spec": s})


def key(client, endpoints=None):
    return {"X-API-Key": client.post("/internal/keys", json={"name": "k", "endpoints": endpoints}).json()["key"]}


def test_sign_in_is_required(client):
    anonymous = TestClient(client.app)
    for path in ("connections", "engines", "migrations", "endpoints", "keys"):
        assert anonymous.get(f"/internal/{path}").status_code == 401
    # A form on another site cannot set this header.
    assert client.post("/internal/logout", headers={"X-DBFabric": ""}).status_code == 403
    assert client.post("/internal/setup", json={"code": "x", "username": "b", "password": "0123456789"}).status_code == 409
    for _ in range(10):
        assert client.post("/internal/login", json={"username": "admin", "password": "wrong"}).status_code == 400
    assert client.post("/internal/login", json={"username": "admin", "password": "correct horse"}).status_code == 429


def test_passwords_never_leave_the_server(client):
    config = {"host": "127.0.0.1", "port": 1, "database": "d", "username": "u", "password": "hunter2-secret"}
    r = client.post("/internal/connections", json={"name": "PG", "engine": "postgresql", "config": config})
    assert r.status_code == 200 and r.json()["ok"] == 0
    assert "hunter2" not in r.text + client.get("/internal/connections").text
    assert b"hunter2" not in client.store.one("SELECT secrets FROM connections")["secrets"]
    cid = r.json()["id"]
    config["password"] = ""
    client.put(f"/internal/connections/{cid}", json={"name": "PG2", "engine": "postgresql", "config": config})
    assert client.store.connection(cid)["config"]["password"] == "hunter2-secret"  # an empty box keeps it
    client.put(f"/internal/connections/{cid}", json={"name": "PG2", "engine": "postgresql", "config": {**config, "host": "elsewhere.invalid"}})
    assert "password" not in client.store.connection(cid)["config"]  # but it is not sent to another host


def test_app_data_is_not_a_database(client, tmp_path):
    r = client.post("/internal/connections/test", json={"name": "x", "engine": "sqlite", "config": {"path": str(tmp_path / "data" / "dbfabric.sqlite3")}})
    assert r.json()["ok"] is False


def test_endpoint_payload(client, source):
    s = spec(params=[{"name": "city", "type": "text"}, {"name": "min", "type": "number"}],
             filters=[{"column": "city", "op": "eq", "param": "city"}, {"column": "balance", "op": "gte", "param": "min"}],
             order=[{"column": "id", "desc": True}], limit=2,
             payload={"status": "ok", "meta": {"found": "{{total}}", "more": "{{has_more}}", "note": "{{count}} in {{params.city}}"}, "items": "{{data}}"})
    assert endpoint(client, source, "/customers", s).status_code == 200
    assert client.get("/api/customers").status_code == 401
    k = key(client)
    r = client.get("/api/customers", headers=k)
    assert r.json() == {"status": "ok", "meta": {"found": 3, "more": True, "note": "2 in "}, "items": [
        {"id": 3, "profile": {"name": "Chen", "city": "Pune"}, "balance": 99.99}, {"id": 2, "profile": {"name": "Ben", "city": "Leeds"}, "balance": 0}]}
    r = client.get("/api/customers?city=Pune&min=50", headers=k).json()
    assert [i["id"] for i in r["items"]] == [3] and r["meta"]["note"] == "1 in Pune"
    assert client.get("/api/customers?limit=1&offset=2", headers=k).json()["items"][0]["id"] == 1
    assert client.get("/api/customers?min=abc", headers=k).status_code == 400
    assert client.get("/api/customers?city=' or 1=1 --", headers=k).json()["meta"]["found"] == 0
    assert client.post("/api/customers", headers=k).status_code == 405
    assert client.get("/api/nothing", headers=k).status_code == 404


def test_single_record_and_post(client, source):
    one = spec(result="one", params=[{"name": "id", "type": "integer", "required": True}], filters=[{"column": "id", "op": "eq", "param": "id"}])
    assert endpoint(client, source, "/customers/{id}", one).status_code == 200
    assert endpoint(client, source, "/customers/{other}", one | {"params": [{"name": "other"}], "filters": []}).status_code == 409
    assert endpoint(client, source, "/lookup", one, "POST").status_code == 200
    k = key(client)
    assert client.get("/api/customers/2", headers=k).json()["profile"]["name"] == "Ben"
    assert client.get("/api/customers/99", headers=k).status_code == 404
    assert client.get("/api/customers/abc", headers=k).status_code == 400
    assert client.post("/api/lookup", json={"id": 1}, headers=k).json()["profile"]["name"] == "Asha"
    assert client.post("/api/lookup", json={}, headers=k).status_code == 400
    assert client.post("/api/lookup", content=b"[1", headers=k).status_code == 400


def test_sql_endpoint_and_key_scope(client, source):
    s = {"mode": "sql", "sql": "select c.name, sum(o.total) as spent from customers c join orders o on o.customer_id = c.id "
         "where (:name is null or c.name = :name) group by c.name order by c.name", "params": [{"name": "name", "type": "text"}],
         "fields": [{"column": "name", "name": "customer"}, {"column": "spent"}]}
    eid = endpoint(client, source, "/spend", s).json()["id"]
    other = endpoint(client, source, "/open", spec(public=True)).json()["id"]
    k = key(client, [eid])
    assert client.get("/api/spend", headers=k).json() == [{"customer": "Asha", "spent": 12.25}, {"customer": "Chen", "spent": 1}]
    assert client.get("/api/spend?name=Chen", headers=k).json() == [{"customer": "Chen", "spent": 1}]
    assert client.get("/api/open").status_code == 200
    bearer = {"Authorization": "Bearer " + key(client, [other])["X-API-Key"]}
    assert client.get("/api/spend", headers=bearer).status_code == 403
    log = client.get(f"/internal/endpoints/{eid}/calls").json()
    assert [c["status"] for c in log] == [403, 200, 200]


def test_database_errors_stay_private(client, source, shop):
    endpoint(client, source, "/customers", spec(public=True))
    db = sqlite3.connect(shop)
    db.execute("alter table customers rename to gone")
    db.commit()
    r = client.get("/api/customers")
    assert r.status_code == 502 and "customers" not in r.text


@pytest.mark.parametrize("sql", ["delete from t", "select 1; drop table t", "with x as (delete from t returning *) select * from x",
                                 "select * into new from t", "", "select 1 /* */ ; select 2"])
def test_sql_must_only_read(sql):
    with pytest.raises(ConnectorError):
        check_select(sql)


def test_sql_allows_words_in_strings():
    assert check_select("select 'drop; delete' as \"update\" from t;")


@pytest.mark.parametrize("path,extra", [("customers", {}), ("/a b", {}), ("/x/{id}", {}), ("/ok", {"payload": {"a": "{{nope}}"}}),
                                        ("/ok", {"fields": [{"column": "a", "name": "x"}, {"column": "b", "name": "x.y"}]})])
def test_bad_endpoints_are_refused(path, extra):
    with pytest.raises(ConnectorError):
        serve.check("GET", path, spec(**extra))


def finish(client, mid):
    for _ in range(200):
        run = client.get(f"/internal/migrations/{mid}/runs").json()[0]
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_migration_picks_tables_and_columns(client, source, tmp_path):
    out = tmp_path / "out.db"
    target = client.post("/internal/connections", json={"name": "Out", "engine": "sqlite", "config": {"path": str(out), "create": True}}).json()["id"]
    body = {"name": "Move", "source_id": source, "target_id": target, "spec": {"tables": [
        {"source": "orders", "mode": "replace"},
        {"source": "customers", "target": "people", "mode": "replace", "filters": [{"column": "city", "op": "eq", "value": "Pune"}],
         "columns": [{"source": "id", "target": "person_id"}, {"source": "name", "target": "full_name", "type": {"kind": "string", "length": 50}}]}]}}
    plan = client.post("/internal/migrations/check", json=body).json()
    assert [p["creates"] for p in plan] == [True, True] and not any(p["problems"] for p in plan)
    mid = client.post("/internal/migrations", json=body).json()["id"]
    for _ in range(2):  # replacing twice gives the same result
        client.post(f"/internal/migrations/{mid}/run")
        assert finish(client, mid)["status"] == "done"
    db = sqlite3.connect(out)
    assert db.execute("select * from people").fetchall() == [(1, "Asha"), (3, "Chen")]
    assert db.execute("select count(*) from orders").fetchone() == (3,)


def test_failed_table_is_left_as_it_was(client, source, tmp_path):
    out = tmp_path / "out.db"
    db = sqlite3.connect(out)
    db.executescript("create table customers (id integer primary key, joined integer); insert into customers values (77, 5);"
                     "create table orders (id integer primary key, total numeric);")
    target = client.post("/internal/connections", json={"name": "Out", "engine": "sqlite", "config": {"path": str(out)}}).json()["id"]
    body = {"name": "Move", "source_id": source, "target_id": target, "spec": {"tables": [
        {"source": "customers", "mode": "replace", "columns": [{"source": "id", "target": "id"}, {"source": "joined", "target": "joined"}]}, {"source": "orders"}]}}
    mid = client.post("/internal/migrations", json=body).json()["id"]
    client.post(f"/internal/migrations/{mid}/run")
    run = finish(client, mid)
    assert run["status"] == "partial" and "joined" in run["tables"][0]["error"] and run["tables"][1]["status"] == "done"
    assert db.execute("select * from customers").fetchall() == [(77, 5)]


def test_linked_tables_load_parents_first(client, shop, tmp_path):
    """Replacing works on a target with foreign keys, whatever order the tables are listed in."""
    out = tmp_path / "out.db"
    db = sqlite3.connect(out)
    db.executescript("create table customers (id integer primary key, name text); create table orders (id integer primary key, "
                     "customer_id integer references customers(id), total numeric); insert into customers values (9,'old'); insert into orders values (1,9,1);")
    ids = [client.post("/internal/connections", json={"name": n, "engine": "sqlite", "config": {"path": str(p)}}).json()["id"] for n, p in (("a", shop), ("b", out))]
    body = {"name": "Linked", "source_id": ids[0], "target_id": ids[1], "spec": {"tables": [{"source": "orders", "mode": "replace"}, {"source": "customers", "mode": "replace"}]}}
    mid = client.post("/internal/migrations", json=body).json()["id"]
    client.post(f"/internal/migrations/{mid}/run")
    run = finish(client, mid)
    assert run["status"] == "done", run
    assert db.execute("select count(*) from orders o join customers c on c.id = o.customer_id").fetchone() == (3,)


def test_stopping_a_run_saves_nothing(client, tmp_path):
    big, out = tmp_path / "big.db", tmp_path / "out.db"
    db = sqlite3.connect(big)
    db.execute("create table n (id integer primary key, v text)")
    db.executemany("insert into n values (?, 'x')", ((i,) for i in range(400000)))
    db.commit()
    ids = [client.post("/internal/connections", json={"name": p.name, "engine": "sqlite", "config": {"path": str(p), "create": True}}).json()["id"] for p in (big, out)]
    mid = client.post("/internal/migrations", json={"name": "Big", "source_id": ids[0], "target_id": ids[1], "spec": {"tables": [{"source": "n"}]}}).json()["id"]
    rid = client.post(f"/internal/migrations/{mid}/run").json()["id"]
    assert client.post(f"/internal/migrations/{mid}/run").status_code == 400  # one run at a time
    time.sleep(0.5)
    client.post(f"/internal/runs/{rid}/stop")
    run = finish(client, mid)
    assert run["status"] == "cancelled" and run["tables"][0]["written"] == 0
    assert sqlite3.connect(out).execute("select count(*) from n").fetchone() == (0,)


def test_company_name_is_shown(client):
    from dbfabric import COMPANY, notify
    assert COMPANY == "Info Solution Pvt Ltd" and client.get("/internal/session").json()["company"] == COMPANY
    assert client.get("/docs/openapi.json").json()["info"]["contact"]["name"] == COMPANY
    assert all(COMPANY in part for part in notify.compose("Title", []))
