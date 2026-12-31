"""Sign-in through Active Directory, against an imitation that runs inside the test."""

import ldap3
import pytest

from dbfabric import directory
from dbfabric.sso import SsoError
from test_app import client, shop  # noqa: F401
from test_users import sign_in

BASE = "DC=corp,DC=example,DC=com"
READER, SETTINGS = f"CN=reader,{BASE}", {"enabled": True, "servers": "dc1.corp.example.com", "base": BASE, "bind_user": f"CN=reader,{BASE}", "bind_password": "Read3r-pass",
                                         "admin": "DBF Admins", "maintainer": f"CN=DBF Maintainers,{BASE}\nOther", "reader": ""}


def person(name, number, groups=(), off=False, **more):
    return f"CN={name},{BASE}", {"objectClass": ["top", "person", "user"], "sAMAccountName": name, "userPrincipalName": f"{name}@corp.example.com", "displayName": name.title(), "objectGUID": bytes([number] * 16),
                                 "userPassword": f"{name}-password", "userAccountControl": 514 if off else 512, "memberOf": [f"CN={g},{BASE}" for g in groups], **more}


def group(name, *groups):
    return f"CN={name},{BASE}", {"objectClass": ["top", "group"], "cn": name, "sAMAccountName": name, "memberOf": [f"CN={g},{BASE}" for g in groups]}


@pytest.fixture
def world(monkeypatch):
    """Entries by distinguished name. A test can change them between sign-ins."""
    entries = dict([(BASE, {"objectClass": ["top", "domain"]}), (READER, {"objectClass": ["top", "person"], "userPassword": "Read3r-pass"}), group("Data Team", "DBF Maintainers"),
                    group("DBF Maintainers", "Data Team"), group("DBF Admins"), group("Other"), person("asha", 1, ["Data Team"], mail="asha@example.com", title="Engineer"), person("ben", 2, ["Data Team"], off=True), person("carl", 3)])

    def connect(c, host, user, password):
        conn = ldap3.Connection(ldap3.Server(host, get_info=ldap3.NONE), user, password, client_strategy=ldap3.MOCK_SYNC)
        for dn, attributes in entries.items():
            conn.strategy.add_entry(dn, attributes)
        return conn
    monkeypatch.setattr(directory, "_connect", connect)
    return entries


@pytest.fixture
def corp(client, world):  # noqa: F811
    r = client.put("/internal/directory", json=SETTINGS)
    assert r.status_code == 200, r.text
    assert r.json()["has_password"] and "bind_password" not in r.json()
    return client


def people(client):  # noqa: F811
    return {u["username"]: u for u in client.get("/internal/users").json()}


def test_sign_in_with_groups_inside_groups(corp, world):
    for name in ("asha", "CORP\\asha", "asha@corp.example.com"):
        asha = sign_in(corp, name, "asha-password")
        assert asha.get("/internal/session").json() | {"user": "asha@corp.example.com", "role": "maintainer", "source": "ldap"} == asha.get("/internal/session").json()
    row = people(corp)["asha@corp.example.com"]
    assert row["email"] == "asha@example.com" and row["full_name"] == "Asha"
    # What the directory says counts at the next sign-in, and the account stays the same after a new name.
    world[f"CN=asha,{BASE}"].update(memberOf=[f"CN=DBF Admins,{BASE}"], userPrincipalName="asha.rao@corp.example.com")
    assert sign_in(corp, "asha", "asha-password").get("/internal/session").json()["role"] == "admin"
    assert people(corp)["asha.rao@corp.example.com"]["id"] == row["id"]
    world[f"CN=asha,{BASE}"]["memberOf"] = []
    assert sign_in(corp, "asha", "asha-password") is None
    assert asha.get("/internal/session").json()["user"] is None  # and open sessions end


@pytest.mark.parametrize("name,password", [("asha", "wrong"), ("asha", ""), ("ben", "ben-password"), ("carl", "carl-password"), ("nobody", "x"), ("*", "asha-password"), ("asha)(cn=*", "asha-password"), ("DBF Admins", "x")])
def test_refused(corp, name, password):
    assert sign_in(corp, name, password) is None
    assert set(people(corp)) == {"admin"}


def test_managed_accounts(corp):
    asha = sign_in(corp, "asha", "asha-password")
    row = people(corp)["asha@corp.example.com"]
    uid = row["id"]
    assert corp.put(f"/internal/users/{uid}", json={"role": "admin"}).status_code == 400
    assert corp.post(f"/internal/users/{uid}/reset").status_code == 400
    assert asha.post("/internal/password", json={"current": "asha-password", "new": "another password"}).status_code == 400
    assert asha.put("/internal/profile", json={"email": "x@example.com"}).status_code == 400
    assert asha.put("/internal/profile", json={"job_title": "Lead"}).status_code == 200
    asha = sign_in(corp, "asha", "asha-password")
    assert asha.get("/internal/profile").json()["person"]["job_title"] == "Lead"
    corp.put(f"/internal/users/{uid}", json={"disabled": True})
    assert sign_in(corp, "asha", "asha-password") is None
    assert sign_in(corp, "admin", "correct horse")  # passwords of this app still work


def test_settings(corp, world):
    test = lambda **kw: corp.post("/internal/directory/test", json={**SETTINGS, **kw})  # noqa: E731
    assert test(person="asha").json()["person"] == {"found": True, "name": "Asha", "role": "maintainer", "disabled": False}
    assert test(person="carl").json()["person"]["role"] is None and test(person="zed").json()["person"] == {"found": False}
    assert test(admin="Nope").json()["missing"] == ["Nope"]
    assert corp.put("/internal/directory", json={**SETTINGS, "admin": "Nope"}).status_code == 400
    # The saved password goes to the server it was entered for, and to no other.
    assert test(bind_password="").status_code == 200
    r = test(bind_password="", servers="evil.example.com")
    assert r.status_code == 400 and "again" in r.json()["detail"]
    assert corp.put("/internal/directory", json={**SETTINGS, "enabled": False, "bind_password": "", "servers": ""}).status_code == 200
    assert sign_in(corp, "asha", "asha-password") is None


@pytest.mark.parametrize("change", [{"servers": ""}, {"servers": "ldap://dc1"}, {"port": "x"}, {"port": 70000}, {"security": "none"}, {"check": "ca", "ca": "junk"}, {"bind_password": ""}, {"admin": "", "maintainer": ""}])
def test_settings_that_cannot_work(change):
    with pytest.raises(SsoError):
        directory.validate({**SETTINGS, **change})


def test_server_down_says_so(corp, monkeypatch):
    def down(*_):
        raise OSError("timed out")
    monkeypatch.setattr(directory, "_connect", down)
    r = corp.post("/internal/login", json={"username": "asha", "password": "asha-password"})
    assert r.status_code == 400 and "did not answer" in r.json()["detail"]
    assert sign_in(corp, "admin", "correct horse")
