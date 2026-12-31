"""Websites that may call the APIs, backups, copies, and the activity page."""

import json
import sqlite3
import time
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from test_automation import make, run, world  # noqa: F401
from test_more import endpoint, make_key

from dbfabric import backup, store
from dbfabric.app import site

SHOP = "https://shop.example.com"


# ---- calls from a browser on another website ----------------------------------
def test_websites(world):  # noqa: F811
    c = world
    endpoint(c, "/items", public=True)
    out = TestClient(c.app)
    asks = {"Origin": SHOP, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "x-api-key"}
    assert "access-control-allow-origin" not in out.options("/api/items", headers=asks).headers
    assert "access-control-allow-origin" not in out.get("/api/items", headers={"Origin": SHOP}).headers
    assert c.put("/internal/sites", json={"origins": ["Shop.example.com/", "http://localhost:3000", "https://shop.example.com:443"]}).json() == {"origins": ["http://localhost:3000", SHOP]}
    r = out.options("/api/items", headers=asks)
    assert r.status_code == 204 and r.headers["access-control-allow-origin"] == SHOP and "X-API-Key" in r.headers["access-control-allow-headers"]
    r = out.get("/api/items", headers={"Origin": SHOP})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == SHOP and r.headers["vary"] == "Origin"
    assert out.get("/api/none", headers={"Origin": SHOP}).headers["access-control-allow-origin"] == SHOP  # so that the page can read the problem
    assert "access-control-allow-origin" not in out.get("/api/items", headers={"Origin": "https://evil.example"}).headers
    assert "access-control-allow-origin" not in out.get("/internal/session", headers={"Origin": SHOP}).headers
    c.put("/internal/sites", json={"origins": ["*"]})
    assert out.get("/api/items", headers={"Origin": "https://any.example"}).headers["access-control-allow-origin"] == "https://any.example"


@pytest.mark.parametrize("bad", ["ftp://x.com", "https://x.com/page", "https://*.x.com", "https://a b", "https://u@x.com", "https://x:99999", "https://"])
def test_bad_websites(world, bad):  # noqa: F811
    assert world.put("/internal/sites", json={"origins": [bad]}).status_code == 400


def test_international_name():
    assert site("https://bücher.example:8443") == "https://xn--bcher-kva.example:8443"


# ---- backups ------------------------------------------------------------------
def test_download_and_restore(world, tmp_path):  # noqa: F811
    c = world
    endpoint(c, "/items")
    _, key = make_key(c)
    assert c.post("/internal/backups/download", json={"password": "short"}).status_code == 400
    r = c.post("/internal/backups/download", json={"password": "a löng password"})
    assert r.status_code == 200 and b"SQLite" not in r.content and b"secret.key" not in r.content
    before = c.get("/internal/connections").json()
    c.delete("/internal/endpoints/1")
    assert c.get("/api/items", headers=key).status_code == 404

    def up(data, password):
        return c.post("/internal/backups/upload", content=data, headers={"X-Backup-Password": quote(password)})
    assert "password" in up(r.content, "wrong password").json()["detail"]
    assert up(b"junk", "a löng password").status_code == 400
    assert up(r.content[:-20], "a löng password").status_code == 400
    assert up(r.content, "a löng password").json() == {"ok": True}
    assert c.get("/internal/session").json()["user"] is None  # everyone signs in again
    assert c.get("/api/items", headers=key).status_code == 200
    c.post("/internal/login", json={"username": "boss", "password": "boss password"})
    assert [x["name"] for x in c.get("/internal/connections").json()] == [x["name"] for x in before]
    kept = c.get("/internal/backups").json()
    assert [k["why"] for k in kept][:1] == ["restore"]
    assert c.post(f"/internal/backups/{kept[0]['name']}/restore").status_code == 200
    assert c.get("/api/items", headers=key).status_code == 404  # what the restore replaced is back
    c.post("/internal/login", json={"username": "boss", "password": "boss password"})
    assert c.post("/internal/backups/..%2Fsecret.key/restore").status_code in (400, 404, 405)


def test_restore_on_another_server(world, tmp_path):  # noqa: F811
    """The key travels with the settings, so database passwords still open."""
    c = world
    data = backup.pack(c.store.folder, c.store.db)
    other = store.Store((tmp_path / "other") if (tmp_path / "other").mkdir() is None else None)
    mask = other.mask_key
    other.restore(data)
    assert other.connection(1)["config"] == c.store.connection(1)["config"] and other.mask_key == c.store.mask_key != mask
    assert store.Store(tmp_path / "other").connection(1)  # and after starting again
    # Stopped between the two steps: the right key is found.
    for right in (True, False):
        folder = tmp_path / "other"
        good = (folder / "secret.key").read_bytes()
        (folder / "secret.key.new").write_bytes(good if right else backup.Fernet.generate_key())
        if right:
            (folder / "secret.key").write_bytes(backup.Fernet.generate_key())
        assert store.Store(folder).connection(1) and (folder / "secret.key").read_bytes() == good


def test_refuses_newer_and_running(world):  # noqa: F811
    c = world
    c.store.db.execute("PRAGMA user_version = 999")
    data = backup.pack(c.store.folder, c.store.db)
    c.store.db.execute(f"PRAGMA user_version = {len(store.UPGRADES)}")
    with pytest.raises(backup.BackupError, match="newer version"):
        c.store.restore(data)


def test_copy_before_an_update(tmp_path):
    db = sqlite3.connect(tmp_path / "dbfabric.sqlite3")
    db.executescript(store.SCHEMA + "INSERT INTO users(username, password, created) VALUES ('old', 'x', 1);")
    db.close()
    s = store.Store(tmp_path)
    made = backup.listed(tmp_path)
    assert [b["why"] for b in made] == ["update"]
    s.restore(backup.read(tmp_path, made[0]["name"]))  # an old copy is brought up to date
    assert s.one("SELECT role FROM users")["role"] == "admin"
    store.Store(tmp_path)
    assert sum(b["why"] == "update" for b in backup.listed(tmp_path)) == 1


def test_daily_copy(world):  # noqa: F811
    c = world
    c.app.state.timer.daily_backup()
    c.app.state.timer.daily_backup()
    daily = [b for b in backup.listed(c.store.folder) if b["why"] == "daily"]
    assert len(daily) == 1 and oct((c.store.folder / "backups" / daily[0]["name"]).stat().st_mode)[-3:] == "600"


# ---- copies and activity --------------------------------------------------------
def test_copies(world):  # noqa: F811
    c = world
    mid = make(c)
    run(c, mid)
    c.put(f"/internal/migrations/{mid}/schedule", json={"on": True, "kind": "interval", "minutes": 60, "zone": "UTC", "retries": 0, "wait": 5})
    old = c.get(f"/internal/migrations/{mid}").json()
    new = c.post(f"/internal/migrations/{mid}/copy").json()
    assert new["spec"] == old["spec"] and new["name"] == f"Copy of {old['name']}" and new["schedule"] is None
    assert c.post(f"/internal/migrations/{mid}/copy").json()["name"] == f"Copy 2 of {old['name']}"
    eid = endpoint(c, "/items/{id}", params=[{"name": "id", "type": "integer", "required": True}])
    assert [c.post(f"/internal/endpoints/{eid}/copy").json()["path"] for _ in range(2)] == ["/items-copy/{id}", "/items-copy2/{id}"]
    assert {e["path"]: e["enabled"] for e in c.get("/internal/endpoints").json()} == {"/items/{id}": 1, "/items-copy/{id}": 0, "/items-copy2/{id}": 0}


def test_activity(world):  # noqa: F811
    c = world
    mid = make(c)
    run(c, mid)
    endpoint(c, "/items", public=True)
    endpoint(c, "/locked")
    c.get("/api/items")
    c.get("/api/locked")
    for offset in (0, 330, -480):
        days = c.get(f"/internal/activity/days?offset={offset}").json()
        assert len(days) == 14 and days[-1]["good"] == 1 and days[-1]["rows"] > 0 and days[-1]["calls"] == 2 and days[-1]["errors"] == 0
    r = c.get("/internal/activity/runs").json()
    assert r[0]["migration_id"] == mid and r[0]["rows"] == days[-1]["rows"] and c.get("/internal/activity/runs?only=bad").json() == []
    calls = c.get("/internal/activity/calls").json()
    assert [k["path"] for k in calls] == ["/locked", "/items"] and [k["status"] for k in c.get("/internal/activity/calls?only=refused").json()] == [401]
    assert c.get(f"/internal/activity/calls?before={calls[0]['id']}").json() == calls[1:]
    assert json.dumps(calls) and time.time() - calls[0]["at"] < 60
