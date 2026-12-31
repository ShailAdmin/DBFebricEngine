"""The hosted service: many organisations that must never see each other, plans, sign-up and the operator."""
import json
import re
import socket
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from dbfabric import network
from dbfabric.connectors import ConnectorError, open_connector

H = {"X-DBFabric": "1"}
PW = "correct horse battery"


def people_db(path, rows=5):
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT)")
    db.executemany("INSERT INTO people VALUES (?,?)", [(i, f"{path.stem} {i}") for i in range(1, rows + 1)])
    db.commit()
    db.close()


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path / "data"))
    from dbfabric.cloud import Cloud
    sent = []
    monkeypatch.setattr("dbfabric.notify.deliver", lambda c, to, subject, text, page: sent.append((to, subject, text)))
    c = Cloud(tmp_path / "data")
    c.sent = sent
    with TestClient(c, headers=H) as t:
        c.t = t
        yield c


def letters(cloud, to, wait=3.0):
    """The emails to someone, newest last."""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if cloud.db.one("SELECT 1 FROM emails WHERE status='queued'") is None:
            time.sleep(0.02)
            break
        time.sleep(0.02)
    return [s for s in cloud.sent if s[0] == to]


@pytest.fixture
def operator(cloud):
    code = (cloud.folder / "setup-code").read_text().strip()
    assert cloud.t.post("/platform/setup", json={"code": code, "username": "boss", "password": PW}).status_code == 200
    r = cloud.t.put("/platform/mail", json={"enabled": True, "method": "smtp", "host": "mail.example.com", "port": 587, "from_address": "app@example.com"})
    assert r.status_code == 200, r.text
    base = {"mode": "open", "public_url": "https://app.example.com", "support_email": "help@example.com", "sites": ["https://www.example.com"], "grace_days": 7}
    r = cloud.t.put("/platform/settings", json=base)
    assert r.status_code == 200, r.text
    cloud.base = base
    return cloud.t


class Member:
    """Someone signed in to one organisation."""

    def __init__(self, cloud, slug, name, password=PW):
        self.t, self.p = TestClient(cloud, headers=H), f"/o/{slug}"
        self.slug, self.cloud = slug, cloud
        r = self.post("/internal/login", json={"username": name, "password": password})
        assert r.status_code == 200, r.text

    def __getattr__(self, verb):
        return lambda path, **kw: self.t.request(verb.upper(), self.p + path, **kw)

    @property
    def org(self):
        return self.cloud.orgs[self.slug]


def org(cloud, operator, name, plan="business", **more):
    slug = re.sub(r"\W+", "-", name.lower())
    r = operator.post("/platform/orgs", json={"name": name, "slug": slug, "plan": plan, "contact": "Ann", "email": f"ann@{slug}.example", **more})
    assert r.status_code == 200, r.text
    token = re.search(r"/welcome#(\S+)", letters(cloud, f"ann@{slug}.example")[-1][2])[1]
    assert cloud.t.post(f"/o/{slug}/internal/welcome", json={"token": token, "password": PW}).status_code == 200
    m = Member(cloud, slug, f"ann@{slug}.example")
    m.id = r.json()["id"]
    return m


def add_db(m, path, name="shop"):
    """SQLite cannot be added through the hosted app, so tests put it in underneath."""
    now = time.time()
    return m.org.store.run("INSERT INTO connections(name, engine, config, secrets, created, updated) VALUES (?,?,?,?,?,?)", name, "sqlite", json.dumps({"path": str(path), "create": True}), m.org.store.seal({}), now, now)


def endpoint(m, cid, path="/people", **spec):
    r = m.post("/internal/endpoints", json={"name": path, "path": path, "connection_id": cid, "spec": {"mode": "table", "table": "people", "fields": [{"column": "name"}], "filters": [], "params": [], "order": [], "result": "list", **spec}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def migrate(m, source, target, name="copy"):
    r = m.post("/internal/migrations", json={"name": name, "source_id": source, "target_id": target, "spec": {"tables": [{"source": "people", "target": "people", "mode": "replace", "keys": [], "filters": [], "columns": None}]}})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def run(m, mid):
    r = m.post(f"/internal/migrations/{mid}/run")
    if r.status_code != 200:
        return r
    end = time.monotonic() + 20
    while time.monotonic() < end:
        row = m.org.store.one("SELECT * FROM runs WHERE id=?", r.json()["id"])
        if row["status"] not in ("queued", "running"):
            return row
        time.sleep(0.02)
    raise AssertionError("still running")


# ---- keeping organisations apart ------------------------------------------------
def test_organisations_never_meet(cloud, operator, tmp_path):
    a, b = org(cloud, operator, "Alpha"), org(cloud, operator, "Beta")
    for m in (a, b):
        people_db(tmp_path / f"{m.slug}.db")
        m.cid = add_db(m, tmp_path / f"{m.slug}.db")
        endpoint(m, m.cid)
        m.key = m.post("/internal/keys", json={"name": "k"}).json()["key"]
    assert a.cid == b.cid  # the same numbers in both, so a mix-up would show
    for m, other in ((a, b), (b, a)):
        assert m.get("/api/people", headers={"X-API-Key": m.key}).json()[0]["name"] == f"{m.slug} 1"
        assert m.get("/api/people", headers={"X-API-Key": other.key}).status_code == 401
        assert [u["username"] for u in m.get("/internal/users").json()] == [f"ann@{m.slug}.example"]
    # a session of one is nothing to the other, even when the cookie is sent there by hand
    cookie = a.t.cookies.jar.__iter__().__next__().value
    assert cloud.t.get("/o/alpha/internal/users", cookies={"dbfabric_session": cookie}).status_code == 200
    assert cloud.t.get("/o/beta/internal/users", cookies={"dbfabric_session": cookie}).status_code == 401
    assert cloud.t.get("/platform/orgs", cookies={"dbfabric_operator": cookie, "dbfabric_session": cookie}).status_code == 401
    # each has its own files and its own key
    folders = [cloud.db.one("SELECT folder FROM orgs WHERE slug=?", s)["folder"] for s in ("alpha", "beta")]
    keys = {(cloud.folder / "orgs" / f / "secret.key").read_bytes() for f in folders}
    assert len(keys) == 2 and b"alpha" not in (cloud.folder / "orgs" / folders[1] / "dbfabric.sqlite3").read_bytes()


def test_cookies_stay_with_their_organisation(cloud, operator):
    org(cloud, operator, "Alpha")
    r = cloud.t.post("/o/alpha/internal/login", json={"username": "ann@alpha.example", "password": PW})
    assert "Path=/o/alpha/internal;" in r.headers["set-cookie"] + ";"


def test_paths_cannot_leave_an_organisation(cloud, operator):
    a = org(cloud, operator, "Alpha")
    for path in ("/../beta/internal/users", "/%2e%2e/beta/internal/users", "//internal/users", "/../../platform/orgs", "/internal/../../../platform/orgs"):
        r = a.get(path)
        assert "ann@" not in r.text and r.headers.get("content-type", "").startswith("text/html") or r.status_code in (401, 403, 404), path
    for slug in ("nobody", "..", "%2e%2e", "ALPHA", "a", ""):
        assert cloud.t.get(f"/o/{slug}/internal/session").status_code in (200, 404)


def test_operator_pages_need_the_operator(cloud, operator):
    a = org(cloud, operator, "Alpha")
    public = {"/health", "/platform/info", "/platform/plans", "/platform/signup", "/platform/signup/confirm", "/platform/find", "/platform/contact", "/platform/session", "/platform/setup", "/platform/login", "/platform/logout", "/{path:path}"}
    seen = 0
    for route in cloud.front.routes:
        if route.path in public:
            continue
        for verb in route.methods - {"HEAD"}:
            path = re.sub(r"\{\w+\}", "1", route.path)
            assert a.t.request(verb, path, json={}).status_code == 401, (verb, path)
            assert cloud.t.request(verb, path, json={}, headers={"X-DBFabric": "0"}).status_code in ((200, 404) if verb == "GET" else (403,)), (verb, path)
            seen += 1
    assert seen > 20


def test_operator_sees_no_secrets_of_customers(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha")
    people_db(tmp_path / "secretshop.db")
    add_db(a, tmp_path / "secretshop.db", "Secret shop")
    text = operator.get(f"/platform/orgs/{a.id}").text + operator.get("/platform/orgs").text
    assert "ecret" not in text and cloud.db.one("SELECT folder FROM orgs")["folder"] not in text


# ---- plans ------------------------------------------------------------------------
def test_the_plan_limits_how_much_there_can_be(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha", "free")
    people_db(tmp_path / "a.db")
    cid = add_db(a, tmp_path / "a.db")
    add_db(a, tmp_path / "b.db", "two")
    r = a.post("/internal/connections", json={"name": "three", "engine": "postgresql", "config": {"host": "db.invalid", "port": 5432, "database": "x", "username": "x"}})
    assert r.status_code == 402 and "2 database connections" in r.json()["detail"]
    endpoint(a, cid, "/a")
    endpoint(a, cid, "/b")
    first = a.get("/internal/endpoints").json()[0]["id"]
    assert a.post(f"/internal/endpoints/{first}/copy").status_code == 402
    mid = migrate(a, cid, cid + 1)
    assert a.post(f"/internal/migrations/{mid}/copy").status_code == 402
    assert a.put(f"/internal/migrations/{mid}/sync", json={"seconds": 5, "deletes": False, "sweep": 5}).status_code == 400
    assert a.post("/internal/users", json={"username": "bob@alpha.example", "role": "reader"}).json()["invited"] == "bob@alpha.example"
    assert a.post("/internal/users", json={"username": "cy@alpha.example", "role": "reader"}).status_code == 402
    assert a.put("/internal/sso/settings", json={"enabled": True}).status_code == 402
    assert a.put("/internal/directory", json={"enabled": True}).status_code == 402
    # a larger plan applies at once
    operator.put(f"/platform/orgs/{a.id}", json={"plan": "starter"})
    assert a.post("/internal/users", json={"username": "cy@alpha.example", "role": "reader"}).status_code == 200
    # and an agreed exception on top of it
    operator.put(f"/platform/orgs/{a.id}", json={"extra": {"users": 3}})
    assert a.post("/internal/users", json={"username": "di@alpha.example", "role": "reader"}).status_code == 402


def test_calls_are_counted_and_stop_at_the_limit(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha", "free")
    people_db(tmp_path / "a.db")
    endpoint(a, add_db(a, tmp_path / "a.db"), public=True)
    endpoint(a, 1, "/locked")
    operator.put(f"/platform/orgs/{a.id}", json={"extra": {"api_calls": 3}})
    assert [a.get("/api/people").status_code for _ in range(2)] == [200, 200]
    assert a.get("/api/locked").status_code == 401  # strangers cannot use up the limit
    assert [a.get("/api/people").status_code for _ in range(2)] == [200, 429]
    assert "used up" in a.get("/api/people").json()["error"]
    a.org.flush()
    assert cloud.db.one("SELECT api_calls FROM usage")["api_calls"] == 3
    cloud.close("alpha")  # and the count survives a restart
    assert a.get("/api/people").status_code == 429


def test_a_new_month_starts_from_zero(cloud, operator, monkeypatch):
    o = org(cloud, operator, "Alpha", "free").org
    o.spend(5)
    monkeypatch.setattr("dbfabric.cloud.this_month", lambda now=None: "2031-01")
    assert o.count_call() is None and o.used == {"api_calls": 1, "rows": 0, "data": 0}
    assert cloud.db.one("SELECT rows FROM usage WHERE month<>'2031-01'")["rows"] == 5


def test_rows_are_counted_and_undone_rows_are_not(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha", "starter")
    people_db(tmp_path / "a.db", 30)
    mid = migrate(a, add_db(a, tmp_path / "a.db"), add_db(a, tmp_path / "b.db", "two"))
    assert run(a, mid)["status"] == "done" and a.org.used["rows"] == 30
    operator.put(f"/platform/orgs/{a.id}", json={"extra": {"rows": 50}})
    r = run(a, mid)
    assert r["status"] == "failed" and "20 of 50 are left" in r["tables"] and a.org.used["rows"] == 30
    operator.put(f"/platform/orgs/{a.id}", json={"extra": {"rows": 30}})
    r = run(a, mid)
    assert r.status_code == 400 and "used up" in r.json()["detail"]
    assert sqlite3.connect(tmp_path / "b.db").execute("SELECT count(*) FROM people").fetchone()[0] == 30


def test_a_failed_write_gives_its_rows_back(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha")
    people_db(tmp_path / "a.db", 30)
    db = sqlite3.connect(tmp_path / "b.db")
    db.executescript("CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT CHECK (name <> 'a 30'))")
    db.close()
    mid = migrate(a, add_db(a, tmp_path / "a.db"), add_db(a, tmp_path / "b.db", "two"))
    assert run(a, mid)["status"] == "failed"
    assert a.org.used["rows"] <= 30
    before = a.org.used["rows"]
    run(a, mid)
    assert a.org.used["rows"] - before <= 30


def test_places_for_migrations_are_shared(cloud, operator):
    a, b = org(cloud, operator, "Alpha", "free").org, org(cloud, operator, "Beta").org
    assert a.take_turn(0.01) and not a.take_turn(0.01)  # one at a time on the free plan
    assert all(b.take_turn(0.01) for _ in range(5)) and not b.take_turn(0.01)
    a.end_turn()
    assert a.take_turn(0.01)


def test_when_the_time_is_up(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha", "starter", until=time.time() - 86400, trial=True)
    people_db(tmp_path / "a.db")
    cid = add_db(a, tmp_path / "a.db")
    endpoint(a, cid, public=True)
    mid = migrate(a, cid, add_db(a, tmp_path / "b.db", "two"))
    assert a.get("/internal/session").json()["org"]["state"] == "late"
    assert a.get("/api/people").status_code == 200 and run(a, mid)["status"] == "done"
    operator.put(f"/platform/orgs/{a.id}", json={"until": time.time() - 8 * 86400})
    assert a.get("/internal/session").json()["org"]["state"] == "stopped"
    r = a.get("/api/people")
    assert r.status_code == 403 and "trial" in r.json()["error"]
    assert run(a, mid).status_code == 400
    assert a.get("/internal/connections").status_code == 200  # they still get at their settings
    r = operator.post(f"/platform/orgs/{a.id}/payments", json={"amount": 3999, "currency": "INR", "reference": "INV-1", "plan": "starter", "until": time.time() + 30 * 86400})
    assert r.json()["state"] == "active" and r.json()["payments"][0]["reference"] == "INV-1"
    assert a.get("/api/people").status_code == 200


def test_reminders_go_out_once(cloud, operator):
    a = org(cloud, operator, "Alpha", "starter", until=time.time() + 2 * 86400, trial=True)
    for _ in range(3):
        cloud.round()
    mine = [s for _, s, _ in letters(cloud, "ann@alpha.example")]
    assert sum("ends on" in s for s in mine) == 1
    a.org.spend(1_700_000)
    a.org.flush()
    for _ in range(2):
        cloud.round(time.time() + 3 * 86400 if time.gmtime(time.time() + 3 * 86400).tm_mon == time.gmtime().tm_mon else time.time())
    assert sum("80%" in s for _, s, _ in letters(cloud, "ann@alpha.example")) == 1


def test_choosing_a_plan(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha", "starter")
    r = a.post("/internal/plan", json={"plan": "business", "message": "please"})
    assert r.json()["done"] == "asked" and r.json()["waiting"]["plan"] == "business"
    asked = operator.get("/platform/requests").json()[0]
    assert asked["kind"] == "plan" and asked["company"] == "Alpha" and any("business" in s for _, s, _ in letters(cloud, "help@example.com"))
    for n in range(3):
        add_db(a, tmp_path / f"{n}.db", f"d{n}")
    r = a.post("/internal/plan", json={"plan": "free"})
    assert r.status_code == 409 and "3 database connections" in r.json()["detail"]
    a.org.store.run("DELETE FROM connections WHERE name='d2'")
    assert a.post("/internal/plan", json={"plan": "free"}).json()["done"] == "changed"
    assert a.get("/internal/session").json()["org"]["plan"] == "Free"


def test_a_backup_cannot_bring_in_more_than_the_plan(cloud, operator, tmp_path):
    a, b = org(cloud, operator, "Alpha"), org(cloud, operator, "Beta", "free")
    for n in range(3):
        add_db(a, tmp_path / f"{n}.db", f"d{n}")
    data = a.post("/internal/backups/download", json={"password": PW}).content
    r = b.post("/internal/backups/upload", content=data, headers={"X-Backup-Password": PW.replace(" ", "%20")})
    assert r.status_code == 402 and "3 database connections where 2" in r.json()["detail"]
    assert a.post("/internal/backups/upload", content=data, headers={"X-Backup-Password": PW.replace(" ", "%20")}).status_code == 200


# ---- sign-up ------------------------------------------------------------------------
def sign_up(cloud, **more):
    return cloud.t.post("/platform/signup", json={"company": "Gamma Ltd", "name": "Gus", "email": "gus@gamma.example", "plan": "starter", **more})


def token_for(cloud, email="gus@gamma.example"):
    return re.search(r"/confirm#(\S+)", letters(cloud, email)[-1][2])[1]


def test_sign_up(cloud, operator):
    assert sign_up(cloud).status_code == 200
    assert cloud.db.one("SELECT 1 FROM orgs") is None  # nothing before the address is confirmed
    token = token_for(cloud)
    r = cloud.t.post("/platform/signup/confirm", json={"token": token, "password": PW})
    assert r.json() == {"mode": "open", "address": "/o/gamma-ltd", "username": "gus@gamma.example"}
    assert cloud.t.post("/platform/signup/confirm", json={"token": token, "password": PW}).status_code == 400
    g = Member(cloud, "gamma-ltd", "gus@gamma.example")
    o = g.get("/internal/session").json()["org"]
    assert o["trial"] and o["plan"] == "Starter" and 13 * 86400 < o["until"] - time.time() < 14.1 * 86400
    assert [e["id"] for e in g.get("/internal/engines").json() if e["id"] == "sqlite"] == []


def test_sign_up_with_approval(cloud, operator):
    operator.put("/platform/settings", json={**cloud.base, "mode": "approval"})
    sign_up(cloud)
    assert cloud.t.post("/platform/signup/confirm", json={"token": token_for(cloud), "password": PW}).json()["mode"] == "approval"
    assert "approval" in cloud.t.get("/o/gamma-ltd/internal/session").json()["detail"]
    oid = operator.get("/platform/orgs").json()[0]["id"]
    assert operator.put(f"/platform/orgs/{oid}", json={"status": "active"}).json()["state"] == "trial"
    assert operator.get("/platform/requests").json()[0]["done"]
    Member(cloud, "gamma-ltd", "gus@gamma.example")


@pytest.mark.parametrize("more,status", [({"plan": "enterprise"}, 400), ({"email": "nonsense"}, 400), ({"company": "see http://bad.example"}, 400), ({"plan": "unknown"}, 200), ({"website": "x"}, 200)])
def test_odd_sign_ups(cloud, operator, more, status):
    assert sign_up(cloud, **more).status_code == status
    if "website" in more:
        assert letters(cloud, "gus@gamma.example") == []


def test_sign_up_is_closed_until_it_can_work(cloud, operator):
    operator.put("/platform/settings", json={**cloud.base, "mode": "closed"})
    assert sign_up(cloud).status_code == 403 and cloud.t.get("/platform/info").json()["mode"] == "closed"
    assert operator.put("/platform/mail", json={"enabled": False}).status_code == 200
    assert operator.put("/platform/settings", json={**cloud.base, "mode": "open"}).status_code == 400


def test_many_sign_ups_from_one_place_are_refused(cloud, operator):
    codes = [sign_up(cloud, email=f"p{n}@x.example").status_code for n in range(22)]
    assert codes[0] == 200 and codes[-1] == 429
    assert 429 not in codes[:5]


def test_forgotten_password(cloud, operator):
    a = org(cloud, operator, "Alpha")
    before = len(letters(cloud, "ann@alpha.example"))
    assert a.post("/internal/forgot", json={"who": "stranger@alpha.example"}).json() == a.post("/internal/forgot", json={"who": "ann@alpha.example"}).json()
    mail = letters(cloud, "ann@alpha.example")
    assert len(mail) == before + 1 and letters(cloud, "stranger@alpha.example") == []
    token = re.search(r"https://app\.example\.com/o/alpha/welcome#(\S+)", mail[-1][2])[1]
    assert a.post("/internal/welcome", json={"token": token, "password": "a brand new password"}).status_code == 200
    assert a.post("/internal/welcome", json={"token": token, "password": "a brand new password"}).status_code == 400
    Member(cloud, "alpha", "ann@alpha.example", "a brand new password")
    org(cloud, operator, "Beta")
    assert cloud.t.post("/o/beta/internal/login", json={"username": "ann@alpha.example", "password": "a brand new password"}).status_code == 400


def test_finding_your_organisation(cloud, operator):
    org(cloud, operator, "Alpha")
    assert cloud.t.post("/platform/find", json={"email": "ANN@alpha.example"}).json() == cloud.t.post("/platform/find", json={"email": "who@x.example"}).json()
    assert "/o/alpha" in letters(cloud, "ANN@alpha.example")[-1][2] and letters(cloud, "who@x.example") == []


def test_messages_from_the_website(cloud, operator):
    body = {"name": "Wen", "email": "wen@x.example", "message": "Hello", "company": "X"}
    stranger = TestClient(cloud)
    site = {"Origin": "https://www.example.com"}
    r = stranger.post("/platform/contact", json=body, headers=site)
    assert r.json() == {"ok": True} and r.headers["access-control-allow-origin"] == "https://www.example.com"
    assert stranger.options("/platform/contact", headers=site).status_code == 204
    assert "access-control-allow-origin" not in stranger.post("/platform/contact", json=body, headers={"Origin": "https://evil.example"}).headers
    assert "access-control-allow-origin" not in stranger.get("/platform/session", headers=site).headers
    stranger.post("/platform/contact", json={**body, "website": "bot"})
    assert len(operator.get("/platform/requests").json()) == 2
    assert [p["id"] for p in stranger.get("/platform/plans").json()] == ["free", "starter", "business", "enterprise"]


# ---- the operator ----------------------------------------------------------------------
def test_pausing_and_deleting(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha")
    people_db(tmp_path / "a.db")
    endpoint(a, add_db(a, tmp_path / "a.db"), public=True)
    operator.put(f"/platform/orgs/{a.id}", json={"status": "paused"})
    assert a.get("/api/people").status_code == 403 and "paused" in a.get("/internal/session").json()["detail"]
    operator.put(f"/platform/orgs/{a.id}", json={"status": "active"})
    assert a.get("/api/people").status_code == 200
    folder = cloud.folder / "orgs" / cloud.db.one("SELECT folder FROM orgs")["folder"]
    assert operator.delete(f"/platform/orgs/{a.id}?name=alph").status_code == 400 and folder.exists()
    assert operator.delete(f"/platform/orgs/{a.id}?name=Alpha").status_code == 200 and not folder.exists()
    assert a.get("/api/people").status_code == 404


def test_without_email_the_operator_passes_on_a_link(cloud):
    code = (cloud.folder / "setup-code").read_text().strip()
    cloud.t.post("/platform/setup", json={"code": code, "username": "boss", "password": PW})
    r = cloud.t.post("/platform/orgs", json={"name": "Alpha", "plan": "free", "contact": "Ann", "email": "ann@alpha.example"}).json()
    assert r["sent"] is False and "/o/alpha/welcome#" in r["link"]
    again = cloud.t.post(f"/platform/orgs/{r['id']}/link").json()["link"]
    assert cloud.t.post("/o/alpha/internal/welcome", json={"token": r["link"].split("#")[1], "password": PW}).status_code == 400
    assert cloud.t.post("/o/alpha/internal/welcome", json={"token": again.split("#")[1], "password": PW}).status_code == 200
    assert cloud.t.post(f"/platform/orgs/{r['id']}/link").status_code == 409  # no way in for the operator later
    a = Member(cloud, "alpha", "ann@alpha.example")
    assert "password" in a.post("/internal/users", json={"username": "bob@alpha.example", "role": "reader"}).json()


def test_plans_can_be_changed(cloud, operator):
    plans = operator.get("/platform/all-plans").json()["plans"]
    free = next(p for p in plans if p["id"] == "free")
    a = org(cloud, operator, "Alpha", "free")
    assert operator.put("/platform/all-plans", json={**free, "limits": {**free["limits"], "users": 9}}).status_code == 200
    assert next(x for x in a.get("/internal/plan").json()["limits"] if x["id"] == "users")["most"] == 9
    assert operator.delete("/platform/all-plans/free").status_code == 409
    assert operator.delete("/platform/all-plans/starter").status_code == 200
    assert operator.put("/platform/all-plans", json={**free, "limits": {"users": 1}}).status_code == 400
    assert operator.put("/platform/all-plans", json={**free, "limits": {**free["limits"], "rows": -1}}).status_code == 400


def test_notifications_through_the_service(cloud, operator):
    a = org(cloud, operator, "Alpha")
    s = a.get("/internal/email").json()
    assert s["method"] == "included" and s["public_url"] == "https://app.example.com/o/alpha"
    mine = {**s, "enabled": True, "recipients": [{"address": "ann@alpha.example", "events": ["keys"]}]}
    assert a.put("/internal/email", json=mine).status_code == 200
    assert a.put("/internal/email", json={**mine, "recipients": [{"address": "victim@x.example", "events": ["keys"]}]}).status_code == 400
    assert a.post("/internal/email/test", json={"to": "victim@x.example", "settings": mine}).status_code == 400
    a.post("/internal/keys", json={"name": "k9"})
    end = time.monotonic() + 3
    while time.monotonic() < end and not any("k9" in s for _, s, _ in cloud.sent):
        time.sleep(0.02)
    assert any("k9" in s and "/o/alpha/keys" in t for _, s, t in cloud.sent)


def test_documentation_has_the_right_address(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha")
    people_db(tmp_path / "a.db")
    endpoint(a, add_db(a, tmp_path / "a.db"), public=True)
    assert a.get("/docs/openapi.json").json()["servers"] == [{"url": "https://app.example.com/o/alpha/api"}]


def test_everything_comes_back_after_a_restart(cloud, operator, tmp_path):
    from dbfabric.cloud import Cloud
    org(cloud, operator, "Alpha")
    cloud.stop()
    again = Cloud(tmp_path / "data")
    with TestClient(again, headers=H):
        Member(again, "alpha", "ann@alpha.example")


# ---- where customers may connect to -------------------------------------------------------
@pytest.fixture
def guarded():
    network.protect("")
    yield
    network.on = False


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "10.0.0.5", "172.31.0.2", "192.168.1.1", "169.254.169.254", "::1", "[::1]", "fd00:ec2::254", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "0.0.0.0", "100.64.0.1", "2130706433", "0x7f.1", "/var/run/postgresql", "", "8.8.8.8,127.0.0.1", "127.0.0.1:5432"])
@pytest.mark.parametrize("engine", ["postgresql", "mongodb", "mssql"])
def test_inside_addresses_are_refused(guarded, host, engine):
    if not host:
        pytest.skip("the form does not accept it")
    with pytest.raises(ConnectorError):
        open_connector(engine, {"host": host, "port": 5432, "database": "x", "username": "x"})


def test_even_when_a_library_connects_by_itself(guarded):
    for target in (("127.0.0.1", 9), ("169.254.169.254", 80), ("localhost", 9)):
        with pytest.raises(OSError, match="not a public address"):
            socket.create_connection(target, timeout=1)
        with pytest.raises(OSError, match="not a public address"), socket.socket() as s:
            s.connect(target)
    with pytest.raises(OSError, match="not a public"), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.sendto(b"x", ("127.0.0.1", 9))
    with pytest.raises(OSError, match="inside this server"), socket.socket(socket.AF_UNIX) as s:
        s.connect("/var/run/docker.sock")


def test_a_name_that_changes_its_address_is_caught(guarded, monkeypatch):
    c = open_connector("postgresql", {"host": "8.8.8.8", "port": 1, "database": "x", "username": "x"})
    c.config["host"] = "db.example.com"
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 0))])
    with pytest.raises(ConnectorError, match="not a public address"):
        c.version()


@pytest.mark.parametrize("engine,config", [("sqlite", {"path": "/etc/passwd"}), ("dynamodb", {"region": "us-east-1"}), ("bigquery", {"project": "x"}),
                                           ("snowflake", {"account": "evil.example/x", "username": "x", "database": "x"}), ("db2", {"host": "8.8.8.8", "port": 1, "database": "x;HOSTNAME=127.0.0.1", "username": "x"})])
def test_the_servers_own_files_and_rights_are_out_of_reach(guarded, engine, config):
    with pytest.raises(ConnectorError):
        open_connector(engine, config)


def test_allowed_networks(guarded):
    network.protect("127.0.0.0/8")
    assert network.public("127.0.0.1") and not network.public("10.0.0.1")


def test_the_command_line_works_in_both_modes(tmp_path):
    import os
    import subprocess
    import sys

    def run(mode, *args):
        env = {**os.environ, "DBFABRIC_DATA": str(tmp_path / (mode or "own")), "DBFABRIC_MODE": mode}
        return subprocess.run([sys.executable, "-m", "dbfabric", *args], env=env, capture_output=True, text=True)
    for mode in ("", "cloud"):
        r = run(mode, "setup-code")
        assert r.returncode == 0 and len(r.stdout.strip()) == 8, r.stderr
        assert run(mode, "backups").returncode == 0
    assert "no organisation called nobody" in run("cloud", "backups", "--org", "nobody").stderr


def test_a_test_service_lets_people_sign_up_without_email(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from dbfabric.cloud import Cloud  # not create_cloud, which closes the network for every test after this one
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path))
    monkeypatch.setenv("DBFABRIC_TEST", "1")
    with TestClient(Cloud(tmp_path), headers={"X-DBFabric": "1"}) as c:
        info = c.get("/platform/info").json()
        assert info["mode"] == "open" and not info["confirm"]
        token = c.post("/platform/signup", json={"company": "Alpha", "name": "Ann", "email": "ann@alpha.example", "plan": "starter"}).json()["token"]
        made = c.post("/platform/signup/confirm", json={"token": token, "password": "long enough password"}).json()
        assert c.post(made["address"] + "/internal/login", json={"username": made["username"], "password": "long enough password"}).status_code == 200
        # The website on another port of the same server may use the contact form, a stranger's may not
        ask = {"name": "Bo", "email": "bo@beta.example", "company": "Beta", "message": "Hello"}
        for origin, ok in (("http://testserver:8008", True), ("http://elsewhere.example", False)):
            assert ("access-control-allow-origin" in c.post("/platform/contact", json=ask, headers={"Origin": origin}).headers) is ok
        # Settings an operator saved win over the test ones
        code = (tmp_path / "setup-code").read_text().strip()
        assert c.post("/platform/setup", json={"code": code, "username": "op", "password": "long enough password"}).status_code == 200
        s = c.get("/platform/settings").json()
        assert c.put("/platform/settings", json={**s, "confirm_email": True}).status_code == 400  # no mail account yet
        assert c.put("/platform/settings", json={**s, "mode": "closed"}).status_code == 200
        assert c.post("/platform/signup", json={"company": "Beta", "name": "Bo", "email": "bo@beta.example"}).status_code == 403


def test_data_sent_out_is_counted_and_limited(cloud, operator, tmp_path):
    a = org(cloud, operator, "Alpha", "starter")
    db = tmp_path / "a.db"
    people_db(db, 30)
    source, target = add_db(a, db), add_db(a, tmp_path / "b.db", "two")
    a.org.flush()
    before = a.org.used["data"]
    r = a.get("/internal/connections")
    a.org.flush()
    assert a.org.used["data"] - before == len(r.content)
    mid = migrate(a, source, target)
    a.org.flush()
    before = a.org.used["data"]
    assert run(a, mid)["status"] == "done"
    a.org.flush()
    assert 30 * 40 < a.org.used["data"] - before < 30 * 40 + 5000
    # Undone rows are given back, the bytes were sent all the same
    rows, before = a.org.used["rows"], a.org.used["data"]
    a.org.spend(10, 5000)
    a.org.spend(-10)
    assert (a.org.used["rows"], a.org.used["data"]) == (rows, before + 5000)
    # A batch that does not fit is refused, and a used-up limit stops copies, API calls and trying
    a.org.used["data"] = 10 * 10**9 - 100
    assert "more data than your plan includes" in run(a, mid)["tables"]
    a.org.used["data"] = 10 * 10**9
    assert "GB of data" in run(a, mid).json()["detail"]
    message, status = a.org.count_call()
    assert status == 429 and "10 GB of data" in message
    assert a.get("/internal/session").status_code == 200
    a.org.flush()
    assert next(x for x in a.get("/internal/plan").json()["limits"] if x["id"] == "data")["used"] == 10
    # The operator can agree on more
    assert operator.put(f"/platform/orgs/{a.id}", json={"extra": {"data": 20}}).status_code == 200
    assert a.org.count_call() is None


def test_an_installed_service_gets_the_data_limit(tmp_path, monkeypatch):
    from dbfabric.cloud import Cloud
    from dbfabric.store import Store
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path))
    first = Cloud(tmp_path)
    for p in first.plans():  # what 1.8.0 left behind, with one plan changed and one added by the operator
        limits = {k: v for k, v in p["limits"].items() if k != "data"}
        if p["id"] == "starter":
            limits["rows"] = 777
        first.db.run("UPDATE plans SET limits=? WHERE id=?", json.dumps(limits), p["id"])
    first.db.run("INSERT INTO plans SELECT 'own', 'Own', '', 1, 1, 'INR', 0, limits, 1, 9 FROM plans WHERE id='free'")
    first.db.run("ALTER TABLE usage DROP COLUMN data")
    for _ in range(2):
        again = Cloud(tmp_path)
        got = {p["id"]: p["limits"] for p in again.plans()}
        assert {k: v["data"] for k, v in got.items()} == {"free": 1, "starter": 10, "business": 100, "enterprise": None, "own": None}
        assert got["starter"]["rows"] == 777
        assert "data" in {c["name"] for c in Store(tmp_path / "platform").all("PRAGMA table_info(usage)")}


def test_heavy_live_syncs_wait_for_each_other(cloud, operator, tmp_path, monkeypatch):
    from dbfabric import sync
    a = org(cloud, operator, "Alpha")
    monkeypatch.setattr(sync, "MOST_WHOLE", 50)
    people_db(tmp_path / "a.db", 30)
    source = add_db(a, tmp_path / "a.db")
    mids = []
    for n in range(2):
        r = a.post("/internal/migrations", json={"name": f"m{n}", "source_id": source, "target_id": add_db(a, tmp_path / f"t{n}.db", f"t{n}"),
                                                 "spec": {"tables": [{"source": "people", "target": "people", "mode": "upsert", "keys": ["id"], "filters": [], "columns": None}]}})
        mids.append(r.json()["id"])
        assert a.put(f"/internal/migrations/{mids[-1]}/sync", json={"seconds": 1, "deletes": False, "sweep": 5}).status_code == 200
        end = time.monotonic() + 10
        while time.monotonic() < end and not ((s := a.get(f"/internal/migrations/{mids[-1]}/sync").json()) and (s["last_ok"] or s["error"])):
            time.sleep(0.05)
    assert sqlite3.connect(tmp_path / "t0.db").execute("SELECT count(*) FROM people").fetchone()[0] == 30
    assert "as a whole" in s["error"]  # 30 rows of the first and 30 of this one are more than 50
    for mid in mids:
        a.delete(f"/internal/migrations/{mid}/sync")
