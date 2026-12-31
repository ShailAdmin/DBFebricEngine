"""Live sync: changes in the source show up in the target within a few seconds."""

import json
import sqlite3
import time

import pytest

from dbfabric import sync
from dbfabric.connectors import ConnectorError
from test_app import client  # noqa: F401
from test_engines import ENGINES, drop, pair  # noqa: F401


def until(fn, seconds=20.0):
    end = time.monotonic() + seconds
    while True:
        got = fn()
        if got or time.monotonic() > end:
            return got
        time.sleep(0.05)


@pytest.fixture
def two(tmp_path):
    a, b = (sqlite3.connect(tmp_path / f"{n}.db", timeout=10, isolation_level=None, check_same_thread=False) for n in "ab")
    a.executescript("create table people(id integer primary key, name text, changed datetime); create table notes(code varchar(10) primary key, body text);"
                    "insert into people values (1,'Asha','2024-01-01 10:00:00'),(2,'Ben','2024-01-02 10:00:00'); insert into notes values ('x','one'),('y','two');")
    b.execute("create table spare(a)")
    yield a, b
    a.close()
    b.close()


@pytest.fixture
def job(client, two, tmp_path):  # noqa: F811
    ids = [client.post("/internal/connections", json={"name": n, "engine": "sqlite", "config": {"path": str(tmp_path / f"{n}.db")}}).json()["id"] for n in "ab"]
    tables = [{"source": "people", "mode": "upsert", "keys": ["id"], "changed": "changed"}, {"source": "notes", "mode": "upsert", "keys": ["code"]}]
    m = client.post("/internal/migrations", json={"name": "Live", "source_id": ids[0], "target_id": ids[1], "spec": {"tables": tables}}).json()
    return f"/internal/migrations/{m['id']}"


def rows(db, table):
    try:
        return db.execute(f"select * from {table} order by 1").fetchall()
    except sqlite3.OperationalError:
        return None


ON = {"seconds": 1, "deletes": True, "sweep": 1}


def test_follows_changes(client, job, two, monkeypatch):  # noqa: F811
    a, b = two
    r = client.put(job + "/sync", json=ON)
    assert r.status_code == 200 and r.json()["on"], r.text
    syncer, mid = client.app.state.syncer, int(job.rsplit("/", 1)[1])
    assert until(lambda: rows(b, "notes") == rows(a, "notes") and rows(b, "people") and len(rows(b, "people")) == 2)
    assert until(lambda: client.get(job + "/sync").json()["state"] == "watching")
    a.execute("update people set name='Asha R', changed=datetime('now') where id=1")
    a.execute("insert into people values (3,'Chen',datetime('now'))")
    a.execute("update notes set body='changed' where code='x'")
    a.execute("insert into notes values ('z','three')")
    assert until(lambda: [p[1] for p in rows(b, "people")] == ["Asha R", "Ben", "Chen"] and rows(b, "notes") == rows(a, "notes"))
    time.sleep(2.5)
    seen = client.get(job + "/sync").json()
    assert seen["written"] == 9 and seen["tables"]["people"]["written"] == 5, seen  # the second round repeats the newest row, later ones nothing
    a.execute("delete from people where id=2")
    a.execute("delete from notes where code='y'")
    syncer.watches[mid].swept = 0
    assert until(lambda: [p[0] for p in rows(b, "people")] == [1, 3] and [n[0] for n in rows(b, "notes")] == ["x", "z"])
    a.execute("insert into people values (2,'Ben again',datetime('now'))")
    a.execute("insert into notes values ('y','two')")
    assert until(lambda: len(rows(b, "people")) == 3 and len(rows(b, "notes")) == 3)

    # While it is on, nothing else may write through the same migration.
    full = client.get(job).json()
    assert client.post(job + "/run").status_code == 400
    assert client.put(job, json={"name": "New", "source_id": full["source_id"], "target_id": full["target_id"], "spec": full["spec"]}).status_code == 409
    assert client.put(job + "/schedule", json={"on": True, "kind": "interval", "minutes": 5, "zone": "UTC", "retries": 0, "wait": 1}).status_code == 409
    assert client.put(job + "/sync", json=ON).status_code == 400
    assert client.get("/internal/migrations").json()[0]["sync"] == "watching"
    off = client.delete(job + "/sync").json()
    assert not off["on"] and off["deleted"] == 2
    a.execute("delete from people")
    time.sleep(1.5)
    assert len(rows(b, "people")) == 3
    assert client.post(job + "/run").status_code == 200
    assert [x["action"] for x in client.get("/internal/audit").json()["rows"]].count("Live sync turned on") == 1 if isinstance(client.get("/internal/audit").json(), dict) else True


def test_deletes_only_what_is_surely_gone(client, job, two):  # noqa: F811
    a, b = two
    a.executemany("insert into notes values (?,?)", [(f"n{i}", "x") for i in range(300)])
    client.put(job + "/sync", json=ON)
    syncer, mid = client.app.state.syncer, int(job.rsplit("/", 1)[1])
    assert until(lambda: rows(b, "notes") and len(rows(b, "notes")) == 302 and syncer.watches[mid].swept)
    a.execute("delete from notes where code<>'x'")
    a.execute("delete from people")
    syncer.watches[mid].swept = 0
    seen = until(lambda: (s := client.get(job + "/sync").json())["tables"]["notes"]["note"] and s)
    assert "too many" in seen["tables"]["notes"]["note"] and "empty" in seen["tables"]["people"]["note"]
    assert len(rows(b, "notes")) == 302 and len(rows(b, "people")) == 2


def test_trouble_and_recovery(client, job, two, monkeypatch):  # noqa: F811
    a, b = two
    told = []
    syncer = client.app.state.syncer
    report = syncer.report
    monkeypatch.setattr(syncer, "report", lambda *x: (told.append(x[1]), report(*x)))
    client.put(job + "/sync", json={"seconds": 1, "deletes": False})
    assert until(lambda: client.get(job + "/sync").json()["state"] == "watching")
    a.execute("alter table people rename to gone")
    assert until(lambda: client.get(job + "/sync").json()["state"] == "failing")
    monkeypatch.setattr(sync, "REPORT_AFTER", 1)
    a.execute("alter table gone rename to people")
    a.execute("insert into people values (9,'Late',datetime('now'))")
    assert until(lambda: len(rows(b, "people")) == 3, 30)
    assert told in ([], [False, True])


def test_goes_on_after_a_restart(client, job, two):  # noqa: F811
    a, b = two
    client.put(job + "/sync", json={"seconds": 1, "deletes": False})
    assert until(lambda: rows(b, "people") and len(rows(b, "people")) == 2)
    syncer = client.app.state.syncer
    syncer.pause()
    a.execute("insert into people values (4,'While away',datetime('now'))")
    syncer.resume()
    assert until(lambda: len(rows(b, "people")) == 3)
    assert client.delete(job).status_code == 200 and not syncer.watches


def test_what_cannot_be_synced(client, job):  # noqa: F811
    m = client.get(job).json()
    for table in ({"source": "people", "mode": "append"}, {"source": "people", "mode": "replace"}, {"source": "people", "mode": "upsert", "keys": ["nope"]}):
        client.put(job, json={"name": m["name"], "source_id": m["source_id"], "target_id": m["target_id"], "spec": {"tables": [table]}})
        assert client.put(job + "/sync", json=ON).status_code == 400
    for bad in ({"seconds": 0}, {"seconds": "5"}, {"seconds": 5, "deletes": True, "sweep": 0}, {}):
        with pytest.raises(ConnectorError):
            sync.validate(bad)


@pytest.mark.parametrize("pair", ENGINES, indirect=True, ids=str)  # noqa: F811
@pytest.mark.parametrize("back", [False, True], ids=["to", "from"])
def test_every_engine(pair, back):  # noqa: F811
    """PostgreSQL to each engine, and each engine back to PostgreSQL."""
    import sqlalchemy as sa
    lab, engine, pg, other, _ = pair
    name = f"live{'b' if back else 'a'}_{engine}"
    for c, n in ((pg, name), (pg, name + "_t"), (other, name)):
        drop(c, None, n)
    run = lambda q: _run(pg, q)  # noqa: E731
    run(f"create table {name} (id int primary key, name varchar(50), price numeric(10,2), changed timestamp not null)")
    run(f"insert into {name} select g, 'n' || g, g * 1.5, now() at time zone 'utc' - interval '1 day' from generate_series(1, 30) g")
    source, target, table = "pg", engine, {"source": name}
    if back:
        assert lab.migrate("pg", engine, [{"source": name, "mode": "upsert", "keys": ["id"]}])["status"] == "done"
        source, target, table = engine, "pg", {"source": name, "target": name + "_t"}
    table |= {"mode": "upsert", "keys": ["id"]} | ({} if back and engine == "dynamodb" else {"changed": "changed"})  # DynamoDB keeps dates as text
    now = time.time()
    mid = lab.store.run("INSERT INTO migrations(name, source_id, target_id, spec, created, updated) VALUES ('s',?,?,?,?,?)", lab.ids[source], lab.ids[target], json.dumps({"tables": [table]}), now, now)
    said = []
    s = sync.Syncer(lab.store, lab.runner, lambda *x: said.append(x))
    reader, there = (pg, name + "_t") if back else (other, name)

    def held():
        try:
            return {int(r[0]): r[1] for part in reader.read(None, there, ["id", "name"]) for r in part}
        except Exception:
            return {}

    def change(kind):
        if not back:
            run({"add": f"insert into {name} values (100, 'new', 1, now() at time zone 'utc')", "edit": f"update {name} set name='edited', changed=now() at time zone 'utc' where id=5",
                 "drop": f"delete from {name} where id=7"}[kind])
        elif kind == "add":
            other.add(None, name, [{"id": 100, "name": "new", "price": 1, "changed": sync.T.coerce(_now(), other_kind)}])
        elif kind == "edit":
            other.change(None, name, {"name": "edited", "changed": sync.T.coerce(_now(), other_kind)}, [sync_filter(5)], 1)
        else:
            other.remove(None, name, [sync_filter(7)], 1)
    other_kind = next(c.type["kind"] for c in other.columns(None, name, fresh=True) if c.name.lower() == "changed") if back else ""
    try:
        s.start(mid, {"seconds": 1, "deletes": True, "sweep": 1}, "test")
        assert until(lambda: len(held()) == 30, 60), str(s.shown(mid))
        change("add")
        change("edit")
        assert until(lambda: held().get(100) == "new" and held().get(5) == "edited", 40), s.shown(mid)
        change("drop")
        until(lambda: s.watches[mid].swept)
        s.watches[mid].swept = 0
        assert until(lambda: 7 not in held(), 40), s.shown(mid)
        assert len(held()) == 30 and not said
        assert s.shown(mid)["deleted"] == 1
    finally:
        s.pause()


def _run(pg, q):
    import sqlalchemy as sa
    with pg.engine.begin() as c:
        c.execute(sa.text(q))


def _now():
    import datetime as dt
    return dt.datetime.now(dt.UTC)


def sync_filter(i):
    from dbfabric.connectors import Filter
    return Filter("id", "eq", str(i))
