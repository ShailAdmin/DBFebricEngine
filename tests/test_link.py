"""One sign-up for DB Fabric, for Compliance and Security, or for both. The test plays the browser between the two."""
import time

import pytest
from fastapi.testclient import TestClient

from dbfabric import link
from tests.test_cloud import PW, Member, cloud, letters, operator, sign_up, token_for  # noqa: F401
from tests.test_scan_app import Desk

GUS = "gus@gamma.example"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv("LINK_KEY", "k" * 64)
    monkeypatch.setenv("LINK_FABRIC_URL", "https://app.example.com")
    monkeypatch.setenv("LINK_SCAN_URL", ":8100")
    (tmp_path / "scan").mkdir()
    d = Desk(tmp_path / "scan")
    d.boss.put("/internal/operator/settings", json={"signup": "approval"})
    return d


def confirm(cloud):
    return cloud.t.post("/platform/signup/confirm", json={"token": token_for(cloud), "password": PW}).json()


def carry(desk, ticket, password=PW):
    return TestClient(desk.app).post("/platform/signup", json={"ticket": ticket, "password": password}, headers={"Origin": "https://app.example.com"})


def customers(desk):
    return {o["name"]: o for o in desk.boss.get("/internal/operator/customers").json()}


def test_both(cloud, operator, desk):
    assert cloud.t.get("/platform/info").json()["scan"] == "http://testserver:8100"
    assert sign_up(cloud, product="both", scan_plan="business").status_code == 200
    assert "DB Fabric and Compliance and Security" in letters(cloud, GUS)[-1][2]
    made = confirm(cloud)
    assert made["address"] == "/o/gamma-ltd" and made["scan"] == "http://testserver:8100"
    r = carry(desk, made["ticket"])
    assert r.json() == {"state": "waiting"} and r.headers["access-control-allow-origin"] == "https://app.example.com"
    Member(cloud, "gamma-ltd", GUS)
    assert desk.browser().post("/internal/login", json={"email": GUS, "password": PW}).status_code == 200
    assert customers(desk)["Gamma Ltd"]["plan"] == "business"
    assert carry(desk, made["ticket"]).status_code == 409  # a ticket makes one account


def test_only_the_scanner(cloud, operator, desk):
    desk.boss.put("/internal/operator/settings", json={"signup": "open", "smtp_host": "mail.example", "smtp_from": "a@us.example", "public_url": "https://scan.us.example"})
    sign_up(cloud, product="scan", scan_plan="starter", plan="enterprise")
    made = confirm(cloud)
    assert made["address"] == "" and cloud.db.one("SELECT 1 FROM orgs") is None
    assert carry(desk, made["ticket"]).json() == {"state": "active"}  # DB Fabric confirmed the address


def test_only_db_fabric(cloud, operator, desk):
    sign_up(cloud)
    assert "ticket" not in confirm(cloud)


def test_unconfirmed_address_waits(desk):
    desk.boss.put("/internal/operator/settings", json={"signup": "open", "smtp_host": "mail.example", "smtp_from": "a@us.example", "public_url": "https://scan.us.example"})
    assert carry(desk, link.ticket("A", "Ann", "ann@a.example", "", False)).json() == {"state": "waiting"}


def test_tickets_cannot_be_made_up(desk, monkeypatch):
    good = link.ticket("A", "Ann", "ann@a.example", "", True)
    data, seal = good.split(".")
    for bad in ("", ".", "x", data, data + ".", data + "." + "0" * 64, data + ".é", "A" + data[1:] + "." + seal):
        assert carry(desk, bad).status_code in (400, 429), bad
    assert "A" not in customers(desk)


def test_old_closed_and_unlinked(cloud, operator, desk, monkeypatch):
    ticket = link.ticket("A", "Ann", "ann@a.example", "", True)
    real = time.time
    monkeypatch.setattr("scanfabric.link.time.time", lambda: real() + 3700)
    assert carry(desk, ticket).status_code == 400
    monkeypatch.setattr("scanfabric.link.time.time", real)
    desk.boss.put("/internal/operator/settings", json={"signup": "closed"})
    assert carry(desk, ticket).status_code == 403
    desk.boss.put("/internal/operator/settings", json={"signup": "approval"})
    monkeypatch.delenv("LINK_KEY")
    assert carry(desk, ticket).status_code == 400
    assert cloud.t.get("/platform/info").json()["scan"] == "" and sign_up(cloud, product="both").status_code == 400
