"""Accounts, roles, single sign-on, and updating a database from the first release."""

import re
import sqlite3
from urllib.parse import unquote, urlsplit

import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from fake_entra import CLIENT, SECRET, TENANT, FakeEntra

from dbfabric import security, sso, store
from dbfabric.app import create_app

HEAD = {"X-DBFabric": "1"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path / "data"))
    s = store.Store()
    security.create_user(s, "boss", "boss password", "admin")
    app = create_app(s)
    with TestClient(app, headers=HEAD) as c:
        c.store = s
        c.post("/internal/login", json={"username": "boss", "password": "boss password"})
        yield c


def sign_in(client, name, password):
    c = TestClient(client.app, headers=HEAD)
    r = c.post("/internal/login", json={"username": name, "password": password})
    return c if r.status_code == 200 else None


def member(client, name, role):
    """Create someone and take them through the forced password change."""
    r = client.post("/internal/users", json={"username": name, "role": role})
    assert r.status_code == 200, r.text
    c = sign_in(client, name, r.json()["password"])
    assert c.get("/internal/connections").status_code == 403  # nothing works before that
    assert c.post("/internal/password", json={"current": r.json()["password"], "new": r.json()["password"]}).status_code == 400
    assert c.post("/internal/password", json={"current": r.json()["password"], "new": name + " password"}).status_code == 200
    c.uid = r.json()["id"]
    return c


def test_every_route_checks_the_role(client):
    """Walks all console routes, so a new one cannot be forgotten."""
    reader, maintainer = member(client, "rita", "reader"), member(client, "max", "maintainer")
    anonymous = TestClient(client.app, headers=HEAD)
    everyone = {"/internal/session", "/internal/setup", "/internal/login", "/internal/logout", "/internal/sso/start", "/internal/sso/callback"}
    seen = 0
    for route in client.app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/internal/") or path in everyone:
            continue
        for method in route.methods - {"HEAD"}:
            seen += 1
            url = re.sub(r"\{\w+\}", "9999", path) + ("?table=x" if path.endswith(("rows", "columns")) else "")
            body = {} if method in ("POST", "PUT") else None

            def status(c):
                return c.request(method, url, json=body).status_code
            assert status(anonymous) == 401, (method, path)
            if path == "/internal/password" or (path == "/internal/profile" and method == "PUT"):
                continue
            admin_only = path.startswith(("/internal/users", "/internal/sso", "/internal/email", "/internal/audit", "/internal/sites", "/internal/backups", "/internal/directory"))
            changes = method != "GET" or path.endswith("/rows")
            assert (status(reader) == 403) == (admin_only or changes), (method, path)
            assert (status(maintainer) == 403) == admin_only, (method, path)
    assert seen > 35


def test_reader_does_not_see_sign_in_details(client, tmp_path):
    client.post("/internal/connections", json={"name": "a", "engine": "sqlite", "config": {"path": str(tmp_path / "x.db"), "create": True}})
    row = member(client, "rita", "reader").get("/internal/connections").json()[0]
    assert row["name"] == "a" and row["config"] == {} and row["message"] is None


def test_changes_apply_at_once(client):
    rita = member(client, "rita", "reader")
    client.put(f"/internal/users/{rita.uid}", json={"role": "admin"})
    assert rita.get("/internal/users").status_code == 200
    client.put(f"/internal/users/{rita.uid}", json={"disabled": True})
    assert rita.get("/internal/connections").status_code == 401 and sign_in(client, "rita", "rita password") is None
    client.put(f"/internal/users/{rita.uid}", json={"disabled": False})
    assert sign_in(client, "rita", "rita password")
    new = client.post(f"/internal/users/{rita.uid}/reset").json()["password"]
    assert sign_in(client, "rita", "rita password") is None and sign_in(client, "rita", new)
    assert client.delete(f"/internal/users/{rita.uid}").status_code == 200 and sign_in(client, "rita", new) is None


def test_the_last_password_admin_stays(client):
    boss = client.store.one("SELECT id FROM users")["id"]
    for r in (client.put(f"/internal/users/{boss}", json={"role": "reader"}), client.put(f"/internal/users/{boss}", json={"disabled": True}), client.delete(f"/internal/users/{boss}")):
        assert r.status_code in (400, 409)
    other = member(client, "ada", "admin")
    assert client.put(f"/internal/users/{boss}", json={"role": "maintainer"}).status_code == 200
    assert other.put(f"/internal/users/{other.uid}", json={"disabled": True}).status_code == 409
    assert client.post("/internal/users", json={"username": "ada", "role": "reader"}).status_code == 403


def test_bad_users_are_refused(client):
    assert client.post("/internal/users", json={"username": "boss", "role": "reader"}).status_code == 409
    assert client.post("/internal/users", json={"username": "x", "role": "owner"}).status_code == 422


# ---- single sign-on ---------------------------------------------------------
@pytest.fixture
def entra(client, monkeypatch):
    fake = FakeEntra()
    monkeypatch.setattr(sso, "AUTHORITY", fake.url)
    client.config = {"enabled": True, "tenant": TENANT, "client_id": CLIENT, "client_secret": SECRET, "public_url": "https://data.example.com"}
    r = client.put("/internal/sso/settings", json=client.config)
    assert r.status_code == 200 and SECRET not in r.text, r.text
    yield fake
    fake.server.shutdown()


def through(client, browser=None):
    """What a browser does: go to Microsoft, come back. Returns the client and any message."""
    c = browser or TestClient(client.app, headers=HEAD, base_url="https://data.example.com", follow_redirects=False)
    away = c.get("/internal/sso/start").headers["location"]
    back = requests.get(away, allow_redirects=False).headers["Location"]
    assert back.startswith("https://data.example.com/internal/sso/callback?")
    r = c.get(urlsplit(back)._replace(scheme="", netloc="").geturl())
    assert r.status_code == 303 and r.headers["location"] == "/"
    return c, unquote(r.cookies.get("dbfabric_problem") or "").strip('"')


def test_sso_signs_in_with_the_role_from_entra(client, entra):
    c, problem = through(client)
    assert not problem
    me = c.get("/internal/session").json()
    assert (me["user"], me["role"], me["source"]) == ("asha@example.com", "maintainer", "entra")
    entra.person |= {"roles": ["Reader", "Admin"], "preferred_username": "asha.rao@example.com"}  # renamed and promoted
    c, _ = through(client)
    assert c.get("/internal/session").json()["role"] == "admin"
    rows = client.store.all("SELECT * FROM users WHERE source='entra'")
    assert len(rows) == 1 and rows[0]["username"] == "asha.rao@example.com"
    assert c.post("/internal/password", json={"current": "", "new": "0123456789"}).status_code == 400
    assert client.put(f"/internal/users/{rows[0]['id']}", json={"role": "reader"}).status_code == 400
    assert client.post("/internal/login", json={"username": "asha.rao@example.com", "password": ""}).status_code == 400
    client.put(f"/internal/users/{rows[0]['id']}", json={"disabled": True})
    assert c.get("/internal/users").status_code == 401
    assert "turned off" in through(client)[1]


def test_sso_roles_from_groups_and_fallback(client, entra):
    entra.person["roles"] = []
    assert "no role" in through(client)[1]
    entra.person["groups"] = ["ABC-1"]
    client.put("/internal/sso/settings", json=client.config | {"client_secret": "", "reader": "Reader, abc-1"})  # an empty secret keeps the old one
    assert through(client)[0].get("/internal/session").json()["role"] == "reader"
    entra.person["groups"] = []
    client.put("/internal/sso/settings", json=client.config | {"fallback": "reader"})
    assert not through(client)[1]


def test_sso_never_takes_over_a_password_account(client, entra):
    entra.person |= {"preferred_username": "boss", "roles": ["Admin"]}
    c, problem = through(client)
    assert "already called boss" in problem and c.get("/internal/session").json()["user"] is None


@pytest.mark.parametrize("claims", [{"nonce": "other"}, {"aud": "another-app"}, {"iss": "https://evil.example/v2.0"}, {"exp": 1000}])
def test_sso_refuses_bad_tokens(client, entra, claims):
    entra.override = claims
    c, problem = through(client)
    assert problem and c.get("/internal/session").json()["user"] is None


def test_sso_refuses_foreign_signatures(client, entra):
    entra.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert "could not be verified" in through(client)[1]


def test_sso_answer_only_works_once_in_the_same_browser(client, entra):
    a, b = (TestClient(client.app, base_url="https://data.example.com", follow_redirects=False) for _ in range(2))
    away = a.get("/internal/sso/start").headers["location"]
    b.get("/internal/sso/start")
    back = "/internal/sso/callback?" + urlsplit(requests.get(away, allow_redirects=False).headers["Location"]).query
    assert "another browser" in unquote(b.get(back).cookies["dbfabric_problem"])
    assert "another browser" in unquote(a.get(back).cookies["dbfabric_problem"])  # already used up


@pytest.mark.parametrize("bad", [{"tenant": "common"}, {"tenant": "../x"}, {"public_url": "http://data.example.com"}, {"public_url": "https://a.example/x"},
                                 {"client_id": ""}, {"tenant": "99999999-0000-0000-0000-000000000000"}, {"fallback": "owner"}])
def test_sso_settings_are_checked(client, entra, bad):
    assert client.put("/internal/sso/settings", json=client.config | bad).status_code == 400


# ---- updating ---------------------------------------------------------------
def test_update_keeps_the_first_account_as_admin(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("DBFABRIC_DATA", str(data))
    db = sqlite3.connect(data / "dbfabric.sqlite3")
    db.executescript(store.SCHEMA)  # exactly what the first release created
    db.execute("INSERT INTO users(username, password, created) VALUES ('owner', ?, 1)", (security.hash_password("old password"),))
    db.commit()
    db.close()
    for _ in range(2):  # starting again changes nothing more
        with TestClient(create_app(), headers=HEAD) as c:
            assert c.post("/internal/login", json={"username": "owner", "password": "old password"}).status_code == 200
            me = c.get("/internal/session").json()
            assert me["role"] == "admin" and not me["must_change"] and not me["setup"]
            assert c.get("/internal/users").status_code == 200
