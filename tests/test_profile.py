"""Details about people, and what each of them has done."""

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from test_automation import run, world  # noqa: F401
from test_users import HEAD, client, member  # noqa: F401

from dbfabric import security, sso, store
from dbfabric.app import create_app

ASHA = {"full_name": "Asha  Rao ", "email": "asha@example.com", "phone": "+91 98765-43210", "job_title": "Data engineer", "department": "IT", "employee_id": "E-17"}


def test_everyone_edits_their_own_details(client):  # noqa: F811
    rita = member(client, "rita", "reader")
    r = rita.put("/internal/profile", json=ASHA)
    assert r.status_code == 200 and r.json()["person"]["full_name"] == "Asha Rao" and r.json()["person"]["phone"] == "+91 98765-43210"
    assert rita.get("/internal/session").json()["name"] == "Asha Rao"
    line = client.store.one("SELECT * FROM audit WHERE action='Profile changed'")
    assert line["actor"] == line["target"] == "rita" and "Phone number" in line["detail"] and "98765" not in str(line)
    rita.put("/internal/profile", json={"phone": ""})
    p = rita.get("/internal/profile").json()["person"]
    assert p["phone"] == "" and p["email"] == "asha@example.com" and "password" not in p
    rita.put("/internal/profile", json={"role": "admin", "username": "x"})
    assert rita.get("/internal/session").json()["role"] == "reader"


@pytest.mark.parametrize("bad", [{"email": "nope"}, {"phone": "call me"}, {"phone": "()-- "}, {"full_name": "x" * 121}])
def test_bad_details(client, bad):  # noqa: F811
    assert client.put("/internal/profile", json=bad).status_code == 400
    assert client.post("/internal/users", json={"username": "new", "role": "reader", **bad}).status_code == 400
    assert len(client.get("/internal/users").json()) == 1


def test_admin_sees_and_edits_others(client):  # noqa: F811
    uid = client.post("/internal/users", json={"username": "asha", "role": "maintainer", **ASHA}).json()["id"]
    assert client.get(f"/internal/users/{uid}/profile").json()["person"]["department"] == "IT"
    assert next(u for u in client.get("/internal/users").json() if u["id"] == uid)["email"] == "asha@example.com"
    client.put(f"/internal/users/{uid}/profile", json={"department": "Finance"})
    assert client.get(f"/internal/users/{uid}/profile").json()["person"]["department"] == "Finance"
    assert member(client, "mia", "maintainer").get(f"/internal/users/{uid}/profile").status_code == 403


def test_profile_lists_the_work(world):  # noqa: F811
    c = world
    mid = c.post("/internal/migrations", json={"name": "M", "source_id": c.ids[0], "target_id": c.ids[1], "spec": {"tables": [{"source": "items", "mode": "replace"}]}}).json()["id"]
    c.post("/internal/endpoints", json={"name": "Items", "method": "GET", "path": "/items", "connection_id": c.ids[0], "spec": {"mode": "table", "table": "items", "fields": [{"column": "id"}], "result": "list"}})
    c.post("/internal/keys", json={"name": "App"})
    run(c, mid)
    run(c, mid, 2)
    p = c.get("/internal/profile").json()
    assert [(m["name"], m["made"], m["runs"], m["rows"], m["status"]) for m in p["migrations"]] == [("M", 1, 2, 6, "done")]
    assert len(p["connections"]) == 2 and p["endpoints"][0]["path"] == "/items" and p["keys"][0]["name"] == "App" and p["activity"][0]["action"]
    assert "hash" not in p["keys"][0] and "config" not in p["connections"][0]
    # Someone else who only runs it sees the migration as run, not made.
    other = member(c, "ola", "maintainer")
    assert other.get("/internal/profile").json()["migrations"] == []
    rid = other.post(f"/internal/migrations/{mid}/run").json()["id"]
    while c.app.state.store.one("SELECT finished FROM runs WHERE id=?", rid)["finished"] is None:
        time.sleep(0.05)
    assert [(m["made"], m["runs"], m["rows"]) for m in other.get("/internal/profile").json()["migrations"]] == [(0, 1, 3)]
    # Deleting the person keeps the work, and a new account does not inherit it.
    assert c.delete(f"/internal/users/{other.uid}").status_code == 200
    time.sleep(1.1)
    again = member(c, "ola", "maintainer").get("/internal/profile").json()
    assert again["migrations"] == [] and not any(a["action"] == "Migration started" for a in again["activity"])


def test_update_finds_who_made_what(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path))
    new = store.UPGRADES
    monkeypatch.setattr(store, "UPGRADES", new[:4])
    s = store.Store()
    a, b = (security.create_user(s, n, "long password", "admin") for n in ("ann", "bob"))
    now = time.time()
    for i, who in ((1, "ann"), (2, "bob"), (3, None)):
        s.run("INSERT INTO connections(id, name, engine, config, secrets, created, updated) VALUES (?,?,'sqlite','{}',?,?,?)", i, f"c{i}", s.seal({}), now + i * 60, now)
        if who:
            s.run("INSERT INTO audit(at, actor, action, target, detail, client) VALUES (?,?,'Database connection added','','','')", now + i * 60 + 0.1, who)
    s.db.close()
    monkeypatch.setattr(store, "UPGRADES", new)
    s = store.Store()
    assert [r["created_by"] for r in s.all("SELECT created_by FROM connections ORDER BY id")] == [a, b, None]


def test_update_with_one_account(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path))
    db = sqlite3.connect(tmp_path / "dbfabric.sqlite3")
    db.executescript(store.SCHEMA)
    db.execute("INSERT INTO users(username, password, created) VALUES ('owner', ?, 1)", (security.hash_password("old password"),))
    db.execute("INSERT INTO connections(name, engine, config, secrets, created, updated) VALUES ('c','sqlite','{}','',5,5)")
    db.execute("INSERT INTO migrations(name, source_id, target_id, spec, created, updated) VALUES ('m',1,1,'{\"tables\":[]}',5,5)")
    db.execute("INSERT INTO runs(migration_id, status, created, tables) VALUES (1,'done',6,'[{\"written\": 4}]')")
    db.commit()
    db.close()
    with TestClient(create_app(), headers=HEAD) as c:
        c.post("/internal/login", json={"username": "owner", "password": "old password"})
        m = c.get("/internal/profile").json()["migrations"]
        assert [(x["made"], x["runs"], x["rows"]) for x in m] == [(1, 1, 4)]


def test_microsoft_fills_in_name_and_email(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path))
    s = store.Store()
    entra = sso.Entra(s)
    config = {**sso.settings(s), "reader": "Reader"}
    entra._accept(config, {"oid": "1", "preferred_username": "asha@example.com", "name": "Asha Rao", "roles": ["Reader"]})
    u = s.one("SELECT * FROM users")
    assert (u["full_name"], u["email"]) == ("Asha Rao", "asha@example.com")
    from dbfabric import profile
    assert profile.save(s, u, {"phone": "12345", "email": "asha@example.com"}) == ["Phone number"]
    with pytest.raises(ValueError, match="Entra"):
        profile.save(s, u, {"full_name": "Other"})
