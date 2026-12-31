"""Schedules, copying only what changed, checking afterwards, and the audit log."""

import datetime as dt
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from dbfabric import schedule, security, store
from dbfabric.app import create_app

HEAD = {"X-DBFabric": "1"}
S = {"on": True, "kind": "times", "days": list(range(7)), "times": ["02:00"], "zone": "Asia/Kolkata", "retries": 2, "wait": 5}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path / "data"))
    s = store.Store()
    security.create_user(s, "boss", "boss password", "admin")
    with TestClient(create_app(s), headers=HEAD) as c:
        c.store, c.timer = s, None
        c.timer = c.app.state.timer
        c.timer.stop()  # the tests turn the clock by hand
        c.post("/internal/login", json={"username": "boss", "password": "boss password"})
        c.src, c.dst = (sqlite3.connect(tmp_path / f"{n}.db", isolation_level=None) for n in ("src", "dst"))
        c.src.executescript("create table items (id integer primary key, name text, changed datetime); insert into items values (1,'a','2024-01-01 10:00:00'),(2,'b','2024-01-02 10:00:00.123456'),(3,'c',null);")
        c.ids = [c.post("/internal/connections", json={"name": n, "engine": "sqlite", "config": {"path": str(tmp_path / f"{n}.db")}}).json()["id"] for n in ("src", "dst")]
        yield c


def make(c, name="M", check="none", **table):
    r = c.post("/internal/migrations", json={"name": name, "source_id": c.ids[0], "target_id": c.ids[1], "spec": {"check": check, "tables": [{"source": "items", "mode": "append", **table}]}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def finish(c, mid, n=1):
    end = time.monotonic() + 15
    while time.monotonic() < end:
        runs = c.get(f"/internal/migrations/{mid}/runs").json()
        # The report on the end of a run is written just after its status.
        if len(runs) == n and runs[0]["status"] not in ("queued", "running") and len(c.store.all("SELECT 1 FROM audit WHERE action LIKE 'Migration f%' OR action='Migration stopped'")) >= n:
            return runs[0]
        time.sleep(0.02)
    raise AssertionError(runs)


def run(c, mid, n=1):
    assert c.post(f"/internal/migrations/{mid}/run").status_code == 200
    return finish(c, mid, n)


# ---- when -------------------------------------------------------------------
def at(text, zone):
    return dt.datetime.fromisoformat(text).replace(tzinfo=schedule.ZoneInfo(zone)).timestamp()


def test_next_time():
    after = at("2026-03-02T12:00", "Asia/Kolkata")  # a Monday
    assert schedule.next_time(S, after) == at("2026-03-03T02:00", "Asia/Kolkata")
    assert schedule.next_time(S | {"times": ["02:00", "18:30"]}, after) == at("2026-03-02T18:30", "Asia/Kolkata")
    assert schedule.next_time(S | {"days": [0]}, after) == at("2026-03-09T02:00", "Asia/Kolkata")
    assert schedule.next_time(S | {"on": False}, after) is None
    assert schedule.next_time({"on": True, "kind": "interval", "minutes": 60, "zone": "Asia/Kolkata"}, after) == at("2026-03-02T13:00", "Asia/Kolkata")
    assert schedule.next_time(S | {"times": ["12:00"]}, after) == at("2026-03-03T12:00", "Asia/Kolkata")  # not the same moment again


def test_next_time_when_clocks_change():
    z = "Europe/Berlin"
    s = S | {"zone": z, "times": ["02:30"]}
    first = schedule.next_time(s, at("2026-03-28T12:00", z))  # 02:30 does not exist on the 29th
    assert dt.datetime.fromtimestamp(first, schedule.ZoneInfo(z)).isoformat() == "2026-03-29T03:30:00+02:00"
    assert schedule.next_time(s, first) == at("2026-03-30T02:30", z)
    autumn = schedule.next_time(s, at("2026-10-24T12:00", z))  # 02:30 comes twice on the 25th, and runs once
    assert schedule.next_time(s, autumn) == at("2026-10-26T02:30", z)


@pytest.mark.parametrize("bad", [{"kind": "yearly"}, {"days": []}, {"days": [7]}, {"times": []}, {"times": ["25:00"]}, {"zone": "Mars/Base"}, {"zone": ""}, {"retries": 99}, {"wait": 0}, {"kind": "interval", "minutes": 1},
                                 {"kind": "interval", "minutes": True}, {"times": "02:00"}])
def test_bad_schedules_are_refused(world, bad):
    assert world.put(f"/internal/migrations/{make(world)}/schedule", json=S | bad).status_code == 400


def test_schedule_runs_and_plans_the_next(world):
    c, mid = world, make(world, mode="replace")
    m = c.put(f"/internal/migrations/{mid}/schedule", json=S).json()
    due = m["next_run"]
    c.timer.tick(due - 1)
    assert c.get(f"/internal/migrations/{mid}/runs").json() == []
    c.timer.tick(due + 1)
    r = finish(c, mid)
    assert r["status"] == "done" and r["origin"] == "schedule" and r["actor"] == "Schedule"
    m = c.get(f"/internal/migrations/{mid}").json()
    assert m["next_run"] == due + 86400 and m["retry_at"] is None
    c.timer.tick(due + 2)
    assert len(c.get(f"/internal/migrations/{mid}/runs").json()) == 1
    c.put(f"/internal/migrations/{mid}/schedule", json=S | {"on": False})
    c.timer.tick(due + 10**7)
    assert len(c.get(f"/internal/migrations/{mid}/runs").json()) == 1


def test_only_failed_tables_are_tried_again(world):
    c = world
    c.src.execute("create table good (id integer primary key)")
    c.src.execute("insert into good values (1)")
    c.dst.execute("create table items (id integer primary key, name integer)")  # 'a' does not fit
    mid = c.post("/internal/migrations", json={"name": "M", "source_id": c.ids[0], "target_id": c.ids[1], "spec": {"tables": [{"source": "items"}, {"source": "good"}]}}).json()["id"]
    now = c.put(f"/internal/migrations/{mid}/schedule", json=S).json()["next_run"] + 1
    for n in (1, 2, 3):
        c.timer.tick(now)
        r = finish(c, mid, n)
        time.sleep(0.05)
        m = c.get(f"/internal/migrations/{mid}").json()
        assert r["attempt"] == n and [t["source"] for t in r["tables"]] == (["items", "good"] if n == 1 else ["items"])
        assert (m["retry_at"] is not None) == (n < 3)  # two new tries were asked for
        if n < 3:
            assert 290 < m["retry_at"] - time.time() < 301
            c.store.run("UPDATE migrations SET retry_at=1")
            now = time.time()
    assert c.dst.execute("select count(*) from good").fetchone() == (1,)


def test_rows_already_written_are_not_added_twice(world):
    c, mid = world, make(world)
    c.put(f"/internal/migrations/{mid}/schedule", json=S)
    for state, again in (({"written": 5, "atomic": False}, False), ({"written": 0, "atomic": False}, True), ({"written": 0, "atomic": True, "unsure": True}, False), ({"written": 5, "atomic": False, "mode": "upsert"}, True)):
        rid = c.store.run("INSERT INTO runs(migration_id, status, created, tables, origin, error) VALUES (?,'failed',1,?,'schedule','x')", mid, json.dumps([{"source": "items", "status": "failed", "mode": "append", **state}]))
        c.store.run("UPDATE migrations SET retry_at=NULL")
        c.timer.run_finished(rid)
        assert bool(c.store.one("SELECT retry_at FROM migrations")["retry_at"]) == again
        assert ("twice" in c.store.one("SELECT error FROM runs WHERE id=?", rid)["error"]) != again


# ---- only what changed ------------------------------------------------------
def test_only_changed_rows_are_copied(world):
    c, mid = world, make(world, mode="upsert", keys=["id"], changed="changed", check="values")
    assert run(c, mid)["tables"][0]["written"] == 3  # the row without a date comes along once
    c.src.executescript("update items set name='b2', changed='2024-01-05 10:00:00' where id=2; insert into items values (4,'d','2024-01-04T10:00:00'),(5,'e',null);")
    r = run(c, mid, 2)
    assert r["status"] == "done" and r["tables"][0]["written"] == 2, r
    assert c.dst.execute("select id, name from items order by id").fetchall() == [(1, "a"), (2, "b2"), (3, "c"), (4, "d")]
    assert run(c, mid, 3)["tables"][0]["written"] == 1  # the newest row once more, because of the five minutes of overlap
    c.post(f"/internal/migrations/{mid}/start-over")
    assert run(c, mid, 4)["tables"][0]["written"] == 5


def test_new_rows_by_number(world):
    c, mid = world, make(world, changed="id", check="values")
    assert run(c, mid)["tables"][0]["written"] == 3
    assert run(c, mid, 2)["tables"][0]["written"] == 0
    c.src.execute("insert into items values (9,'z',null)")
    r = run(c, mid, 3)
    assert r["status"] == "done" and r["tables"][0]["written"] == 1 and c.dst.execute("select count(*) from items").fetchone() == (4,), r


def test_an_empty_source_does_not_lose_the_first_rows(world):
    c = world
    c.src.execute("delete from items")
    mid = make(c, changed="id")
    assert run(c, mid)["status"] == "done"
    c.src.execute("insert into items values (1,'a',null)")
    assert run(c, mid, 2)["tables"][0]["written"] == 1


def test_a_failed_run_does_not_move_the_mark(world):
    c = world
    c.dst.execute("create table items (id integer primary key, name integer)")
    mid = make(c, changed="id")
    assert run(c, mid)["status"] == "failed" and c.get(f"/internal/migrations/{mid}").json()["marks"] == []
    c.dst.execute("drop table items")
    assert run(c, mid, 2)["tables"][0]["written"] == 3


def test_a_date_far_ahead_does_not_block_later_rows(world):
    c = world
    c.src.execute("insert into items values (8,'future','2099-01-01 00:00:00')")
    mid = make(c, mode="upsert", keys=["id"], changed="changed")
    t = run(c, mid)["tables"][0]
    assert t["written"] == 3 and "future" in t["note"]
    c.src.execute("insert into items values (9,'late','2024-06-01 00:00:00')")
    run(c, mid, 2)
    assert c.dst.execute("select count(*) from items where id=9").fetchone() == (1,)


@pytest.mark.parametrize("table,word", [({"changed": "name"}, "cannot show"), ({"changed": "gone"}, "no longer"), ({"changed": "id", "mode": "replace"}, "do not go together")])
def test_bad_change_columns_are_explained(world, table, word):
    body = {"name": "x", "source_id": world.ids[0], "target_id": world.ids[1], "spec": {"tables": [{"source": "items", **table}]}}
    assert word in " ".join(world.post("/internal/migrations/check", json=body).json()[0]["problems"])


# ---- checking ---------------------------------------------------------------
def test_check_passes_and_finds_problems(world):
    c, mid = world, make(world, check="values", mode="replace")
    r = run(c, mid)
    assert r["status"] == "done" and r["tables"][0]["check"]["ok"] and "All 3" in r["tables"][0]["check"]["text"]
    # A trigger that spoils rows stands in for whatever could go wrong in a target.
    c.dst.executescript("create trigger t after insert on items when new.id=3 begin update items set name='spoiled' where id=1; delete from items where id=2; end;")
    r = run(c, mid, 2)
    check = r["tables"][0]["check"]
    assert r["status"] == "mismatch" and "expected" in check["text"] and "1 row is missing" in check["text"] and "1 row is different" in check["text"]
    assert check["examples"] == ["id 2 is missing", "id 1 differs in name"]
    reader = c.post("/internal/users", json={"username": "rita", "role": "reader"}).json()
    other = TestClient(c.app, headers=HEAD)
    other.post("/internal/login", json={"username": "rita", "password": reader["password"]})
    other.post("/internal/password", json={"current": reader["password"], "new": "rita password"})
    assert "examples" not in other.get(f"/internal/migrations/{mid}/runs").text


def test_check_by_counting(world):
    c = world
    c.dst.executescript("create table items (id integer, name text); insert into items values (77,'old');")
    mid = make(c, check="count")
    assert run(c, mid)["status"] == "done"
    c.dst.executescript("create trigger t after insert on items when new.id=3 begin delete from items where id=77; end;")
    assert run(c, mid, 2)["status"] == "mismatch"


def test_values_need_a_key(world):
    c = world
    c.src.executescript("create table loose (a text); insert into loose values ('x');")
    mid = make(c, check="values", source="loose")
    r = run(c, mid)
    assert r["status"] == "done" and "no key" in r["tables"][0]["check"]["text"]


# ---- audit log --------------------------------------------------------------
def test_audit_log(world):
    c, mid = world, make(world)
    run(c, mid)
    cid = c.ids[0]
    config = c.get("/internal/connections").json()[1]["config"]
    c.put(f"/internal/connections/{cid}", json={"name": "=renamed", "engine": "sqlite", "config": config})
    TestClient(c.app, headers=HEAD).post("/internal/login", json={"username": "boss", "password": "wrong"})
    lines = [(r["actor"], r["action"], r["target"]) for r in c.get("/internal/audit").json()]
    assert lines == [("boss", "Sign-in refused", ""), ("boss", "Database connection changed", "=renamed"), ("boss", "Migration finished", "M"), ("boss", "Migration started", "M"),
                     ("boss", "Migration created", "M"), ("boss", "Database connection added", "dst"), ("boss", "Database connection added", "src"), ("boss", "Signed in", "")]
    rows = c.get("/internal/audit?q=renam").json()
    assert len(rows) == 1 and rows[0]["detail"] == "Changed: name" and rows[0]["client"] == "testclient"
    assert c.get("/internal/audit?q=%25").json() == []  # a percent sign is only a percent sign
    first = c.get("/internal/audit").json()[-1]["id"]
    assert c.get(f"/internal/audit?before={first}").json() == []
    assert ",'=renamed," in c.get("/internal/audit/file").text
    assert not [r for r in c.app.routes if "audit" in getattr(r, "path", "") and r.methods - {"GET", "HEAD"}]  # nobody can change it
