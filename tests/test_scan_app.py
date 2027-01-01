"""The scanner's web server: accounts, plans, keeping customers apart, servers that report, and findings."""

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scanfabric import app as app_module
from scanfabric import mail, plans, security, server, web
from scanfabric.app import create_app
from scanfabric.checks import Row
from scanfabric.engine import key  # noqa: F401
from scanfabric.store import Store

PASSWORD = "correct horse battery"
CUSTOMER_ROUTES = ("/internal/overview", "/internal/checks", "/internal/platforms", "/internal/scans", "/internal/report.csv", "/internal/report.html", "/internal/users", "/internal/audit", "/internal/plan")


class Desk:
    def __init__(self, folder):
        self.store = Store(folder)
        self.app = create_app(self.store, clock=False)
        self.boss = self.browser()
        r = self.boss.post("/internal/setup", json={"code": security.setup_code(self.store), "company": "Us", "name": "Boss", "email": "boss@us.example", "password": PASSWORD})
        assert r.status_code == 200, r.text

    def browser(self):
        return TestClient(self.app, headers={"X-ScanFabric": "1"})

    def customer(self, name, plan="starter"):
        r = self.boss.post("/internal/operator/customers", json={"company": name, "name": "Ann", "email": f"ann@{name.lower()}.example", "plan": plan}).json()
        c = self.browser()
        assert c.post("/internal/login", json={"email": f"ann@{name.lower()}.example", "password": r["password"]}).status_code == 200
        assert c.get("/internal/overview").status_code == 403  # a password somebody else knows has to be changed first
        assert c.post("/internal/password", json={"current": r["password"], "new": PASSWORD}).status_code == 200
        return r["id"], c

    def token(self, org):
        return self.store.one("SELECT enroll FROM orgs WHERE id=?", org)["enroll"]

    def report(self, org, machine="a", **parts):
        text = "=== version\n1\n=== host\nweb-1\n=== machine\n" + machine * 32 + "\n=== os\nID=ubuntu\nVERSION_ID=\"24.04\"\nPRETTY_NAME=\"Ubuntu 24.04\"\n" + "".join(f"=== {k}\n{v}\n" for k, v in parts.items()) + "=== end\n"
        return self.browser().post("/agent/report", content=text, headers={"Authorization": f"Bearer {self.token(org)}"})


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


def test_first_account(desk):
    other = desk.browser()
    assert other.post("/internal/setup", json={"code": "x", "company": "a", "name": "a", "email": "a@b.example", "password": PASSWORD}).status_code == 409
    assert other.get("/internal/overview").status_code == 401
    assert TestClient(desk.app).post("/internal/logout").status_code == 403  # no header, as from another site
    assert desk.boss.get("/internal/overview").json()["score"] is None
    assert desk.boss.get("/health").json()["ok"] and desk.boss.get("/platform/info").json()["mode"] == "closed"
    assert desk.boss.get("/internal/benchmark").json()["version"] == "7.1.0"


def test_guessing_passwords(desk):
    c = desk.browser()
    codes = [c.post("/internal/login", json={"email": "boss@us.example", "password": "wrong"}).status_code for _ in range(12)]
    assert codes[0] == 400 and codes[-1] == 429


def test_servers_and_findings(desk):
    org, ann = desk.customer("Acme")
    r = desk.report(org, sshd="permitrootlogin yes\npasswordauthentication yes", uid0="root\nmallory")
    assert r.text.startswith("Thanks"), r.text
    assert desk.report(org).status_code == 400  # again within half a minute
    p = ann.get("/internal/platforms").json()
    assert p["used"]["servers"] == 1 and p["platforms"][0]["config"]["system"] == "Ubuntu 24.04"
    rows = {c["id"]: c for c in ann.get("/internal/checks").json()}
    assert rows["srv-ssh-root"]["open"] == 1 and rows["srv-second-root"]["open"] == 1
    c = ann.get("/internal/checks/srv-ssh-root").json()
    assert c["fix"] and c["cis"] == [] and c["findings"][0]["account_name"] == "web-1"
    before = ann.get("/internal/overview").json()["score"]
    tid = p["platforms"][0]["id"]
    row = ann.get(f"/internal/platforms/{tid}/accounts").json()[0]
    assert row["score"] == before and row["levels"] == ann.get("/internal/overview").json()["levels"]
    assert ann.get(f"/internal/checks?target={tid}&account={row['id']}").json() == ann.get(f"/internal/checks?target={tid}").json()
    assert ann.get(f"/internal/checks?target={tid}&account=other").json() == []
    assert ann.get(f"/internal/checks/srv-ssh-root?target={tid}&account=other").json()["findings"] == []
    fid = c["findings"][0]["id"]
    assert ann.post("/internal/findings/accept", json={"ids": [fid], "why": "test server", "days": 30}).json()["done"] == 1
    assert ann.get("/internal/overview").json()["score"] > before
    assert ann.get("/internal/checks/srv-ssh-root?show=accepted").json()["findings"][0]["accepted_why"] == "test server"
    desk.store.run("UPDATE findings SET accepted_until=? WHERE id=?", time.time() - 1, fid)
    assert ann.get("/internal/checks/srv-ssh-root").json()["counts"]["open"] == 1  # an acceptance ends by itself
    desk.store.run("UPDATE scans SET created=created-60")
    assert desk.report(org, sshd="permitrootlogin no", uid0="root").text.startswith("Thanks")
    assert ann.get("/internal/checks/srv-ssh-root").json()["counts"] == {"open": 0, "accepted": 0, "fixed": 1}
    tid = p["platforms"][0]["id"]
    assert len(ann.get(f"/internal/overview?target={tid}").json()["trend"]["days"]) >= 1
    assert ann.delete(f"/internal/platforms/{tid}").status_code == 200
    assert not desk.store.one("SELECT id FROM findings WHERE org_id=?", org) and not desk.store.one("SELECT 1 AS x FROM results WHERE org_id=?", org)


def test_customers_do_not_see_each_other(desk):
    a, ann = desk.customer("Acme")
    b, bob = desk.customer("Beta")
    assert desk.report(a, sshd="permitrootlogin yes").text.startswith("Thanks")
    tid = ann.get("/internal/platforms").json()["platforms"][0]["id"]
    fid = ann.get("/internal/checks/srv-ssh-root").json()["findings"][0]["id"]
    uid = desk.store.one("SELECT id FROM users WHERE org_id=?", a)["id"]
    sid = desk.store.one("SELECT id FROM scans WHERE org_id=?", a)["id"]
    for who in (bob, desk.boss):  # not even the operator sees what was found at a customer
        assert "web-1" not in "".join(who.get(u).text for u in CUSTOMER_ROUTES)
        assert who.get("/internal/checks/srv-ssh-root").json()["findings"] == []
        for method, url, body in (("GET", f"/internal/overview?target={tid}", None), ("GET", f"/internal/checks?target={tid}", None), ("GET", f"/internal/checks/srv-ssh-root?target={tid}", None), ("GET", f"/internal/report.csv?target={tid}", None),
                                  ("GET", f"/internal/report.html?target={tid}", None), ("GET", f"/internal/platforms/{tid}/accounts", None), ("DELETE", f"/internal/platforms/{tid}", None), ("POST", f"/internal/platforms/{tid}/scan", {}), ("POST", f"/internal/platforms/{tid}/prove", {}),
                                  ("PUT", f"/internal/platforms/{tid}/schedule", {}), ("PUT", f"/internal/platforms/{tid}", {"kind": "web", "name": "x", "config": {}}), ("POST", f"/internal/scans/{sid}/cancel", {}), ("PUT", f"/internal/users/{uid}", {"reset": True}), ("DELETE", f"/internal/users/{uid}", None),
                                  ("POST", "/internal/findings/accept", {"ids": [fid], "why": "not mine"}), ("POST", "/internal/findings/reopen", {"ids": [fid]})):
            r = who.request(method, url, **({"json": body} if body is not None else {}))
            assert r.status_code == 404, (method, url, r.status_code, r.text)
    assert "web-1" not in desk.boss.get("/internal/operator/customers").text
    for url in ("/internal/operator/customers", "/internal/operator/settings"):
        assert bob.get(url).status_code == 404
    assert bob.get("/internal/benchmark").status_code == 404
    desk.boss.put("/internal/operator/settings", json={"show_cis": True})
    assert bob.get("/internal/benchmark").status_code == 200


def test_roles(desk):
    org, ann = desk.customer("Acme")
    made = ann.post("/internal/users", json={"email": "rita@acme.example", "name": "Rita", "role": "reader"}).json()
    rita = desk.browser()
    rita.post("/internal/login", json={"email": "rita@acme.example", "password": made["password"]})
    rita.post("/internal/password", json={"current": made["password"], "new": PASSWORD})
    assert rita.get("/internal/overview").status_code == 200
    for method, url in (("GET", "/internal/users"), ("GET", "/internal/audit"), ("GET", "/internal/connect"), ("GET", "/internal/aws-role.yaml"), ("POST", "/internal/enroll"), ("DELETE", "/internal/platforms/1")):
        assert rita.request(method, url, **({"json": {}} if method == "POST" else {})).status_code == 403, url
    uid = next(u["id"] for u in ann.get("/internal/users").json() if u["name"] == "Rita")
    own = next(u["id"] for u in ann.get("/internal/users").json() if u["name"] == "Ann")
    assert ann.put(f"/internal/users/{own}", json={"role": "reader"}).status_code == 400  # the last admin
    ann.put(f"/internal/users/{uid}", json={"disabled": True})
    assert rita.get("/internal/overview").status_code == 401


def test_plan_limits(desk):
    org, ann = desk.customer("Tiny", "free")
    for m in "abc":
        assert desk.report(org, m).text.startswith("Thanks")
    assert "Your plan covers 3 servers" in desk.report(org, "d").text
    assert ann.post("/internal/platforms", json={"kind": "web", "name": "Shop", "config": {"url": "https://shop.example.com"}}).status_code == 200
    r = ann.post("/internal/platforms", json={"kind": "web", "name": "Two", "config": {"url": "https://two.example.com"}})
    assert r.status_code == 400 and "covers 1 web application," in r.json()["detail"]
    tid = next(t["id"] for t in ann.get("/internal/platforms").json()["platforms"] if t["kind"] == "web")
    assert "yours" in ann.post(f"/internal/platforms/{tid}/scan", json={}).json()["detail"]
    assert ann.post("/internal/platforms/test", json={"kind": "aws", "name": "x", "config": {}, "id": 99999}).status_code == 404  # only with the saved secrets of a platform of your own
    assert ann.put(f"/internal/platforms/{tid}/schedule", json={"every": "day"}).status_code == 400
    assert ann.put(f"/internal/platforms/{tid}/schedule", json={"every": "week", "zone": "Asia/Kolkata"}).status_code == 200
    assert ann.post("/internal/users", json={"email": "b@tiny.example", "name": "B", "role": "reader"}).status_code == 200
    assert ann.post("/internal/users", json={"email": "c@tiny.example", "name": "C", "role": "reader"}).status_code == 400
    # customers cannot use the service's own cloud account
    assert ann.post("/internal/platforms", json={"kind": "aws", "name": "x", "config": {"auth": "server"}}).status_code == 400
    # a plan that ended: seven days later scans pause, and a payment starts them again
    desk.store.run("UPDATE orgs SET until=? WHERE id=?", time.time() - 8 * 86400, org)
    desk.store.run("UPDATE scans SET created=created-60")
    assert "paused" in desk.report(org, "a").text
    assert desk.boss.post(f"/internal/operator/customers/{org}/payment", json={"amount": 7999, "months": 1}).status_code == 200
    assert desk.report(org, "a").text.startswith("Thanks")


def test_web_proof(desk, monkeypatch):
    org, ann = desk.customer("Acme")
    tid = ann.post("/internal/platforms", json={"kind": "web", "name": "Shop", "config": {"url": "https://shop.example.com"}}).json()["id"]
    proof = ann.get("/internal/platforms").json()["platforms"][0]["proof"]
    assert proof["record"] == "_scanfabric.shop.example.com"
    monkeypatch.setattr(web, "proven", lambda config, token, own: False)
    assert ann.post(f"/internal/platforms/{tid}/prove", json={}).status_code == 400
    monkeypatch.setattr(web, "proven", lambda config, token, own: proof["content"] == token and not own)
    assert ann.post(f"/internal/platforms/{tid}/prove", json={}).status_code == 200


def sign_up(c, email, company="New"):
    return c.post("/internal/signup", json={"company": company, "name": "Nina", "email": email, "password": PASSWORD, "plan": "starter"})


def test_sign_up(desk, monkeypatch):
    c = desk.browser()
    assert sign_up(c, "nina@new.example").status_code == 403
    assert desk.boss.put("/internal/operator/settings", json={"signup": "open"}).status_code == 400
    desk.boss.put("/internal/operator/settings", json={"signup": "approval"})
    assert sign_up(c, "nina@new.example").json() == {"next": "wait"}
    assert c.post("/internal/login", json={"email": "nina@new.example", "password": PASSWORD}).status_code == 200
    assert "approved" in c.post("/internal/platforms", json={"kind": "web", "name": "x", "config": {"url": "https://a.example.com"}}).json()["detail"]
    org = next(o for o in desk.boss.get("/internal/operator/customers").json() if o["name"] == "New")
    assert org["state"] == "waiting" and org["trial"]
    assert desk.boss.put(f"/internal/operator/customers/{org['id']}", json={"name": "New", "plan": "starter", "state": "active", "until": org["until"]}).status_code == 200
    assert c.post("/internal/platforms", json={"kind": "web", "name": "x", "config": {"url": "https://a.example.com"}}).status_code == 200
    # with a mail server, the address is confirmed first, and nobody learns who has an account
    sent = []
    monkeypatch.setattr(mail, "send", lambda s, to, subject, text: sent.append((to, text)))
    assert desk.boss.put("/internal/operator/settings", json={"signup": "open", "smtp_host": "mail.example", "smtp_from": "a@us.example", "public_url": "https://scan.us.example"}).status_code == 200
    d = desk.browser()
    assert sign_up(d, "zoe@zed.example", "Zed").json() == sign_up(d, "nina@new.example").json() == {"next": "email"}
    token = sent[0][1].split("/confirm#")[1].split()[0]
    assert "/confirm#" not in sent[1][1]
    assert d.post("/internal/confirm", json={"token": token}).status_code == 200
    assert d.get("/internal/session").json()["org"]["state"] == "active"
    assert desk.browser().post("/internal/confirm", json={"token": token}).status_code == 400


def test_names_from_outside_cannot_do_harm(desk, monkeypatch):
    """A resource's name can be chosen by an attacker. It must stay a name in commands, spreadsheets and pages."""
    org, ann = desk.customer("Acme")
    desk.report(org)
    t = desk.store.one("SELECT * FROM targets WHERE org_id=?", org)
    evil = "=cmd|'x'!A1;$(reboot)<script>alert(1)</script>"
    sid = desk.store.run("INSERT INTO scans(org_id,target_id,status,actor,created) VALUES(?,?,'running','x',?)", org, t["id"], time.time())
    desk.app.state.engine.save(sid, t, "1", evil, {"us-east-1": {"s3-bucket-block": (0, [Row(False, evil, evil, "x")], None)}})
    c = ann.get("/internal/checks/s3-bucket-block").json()["findings"][0]["command"]
    assert "'=cmd|'\"'\"'x'\"'\"'!A1;$(reboot)<script>" in c
    csv, page = ann.get("/internal/report.csv").text, ann.get("/internal/report.html").text
    assert "'=cmd" in csv and ",=cmd" not in csv and "<script" not in page and "&lt;script&gt;" in page and "CIS" not in page


def test_script(desk):
    text = desk.boss.get("/agent.sh").text
    assert 'SERVICE="http://testserver"' in text and "@@" not in text
    assert subprocess.run(["sh", "-n"], input=text, text=True).returncode == 0
    bad = desk.browser().post("/agent/report", content="x", headers={"Authorization": "Bearer sft_nope"})
    assert bad.status_code == 400
    assert desk.browser().post("/agent/report", content=b"x" * (server.MOST + 1)).status_code == 413


def test_aws_template_names_who_is_trusted(desk, monkeypatch):
    monkeypatch.setattr(app_module.aws, "server_identity", lambda: None)
    for url in ("/internal/aws-role.yaml", "/internal/aws-role.yaml?whole=true"):
        r = desk.boss.get(url)
        assert r.status_code == 409 and "no AWS role yet" in r.json()["detail"]
    user = "arn:aws:iam::111122223333:user/scan"
    assert f'Default: "{user}"' in desk.boss.get("/internal/aws-role.yaml", params={"whole": "true", "principal": user}).text
    for wrong in ("*", "arn:aws:iam::111122223333:root", user + '"\n    X: "y'):
        assert desk.boss.get("/internal/aws-role.yaml", params={"principal": wrong}).status_code == 400
    # as soon as the server has a role, it is filled in
    monkeypatch.setattr(app_module.aws, "server_identity", lambda: {"account": "111122223333", "arn": "arn:aws:iam::111122223333:role/scanner"})
    later = time.time() + 11
    monkeypatch.setattr(app_module.time, "time", lambda: later)
    text = desk.boss.get("/internal/aws-role.yaml?whole=true").text
    assert text.count('Default: "arn:aws:iam::111122223333:role/scanner"') == 2 and "OrganizationRoot" in text and "sf-" in text and "@@" not in text


def test_old_sqlite():
    """The server may run an old SQLite, so newer words are kept out of every statement."""
    text = "\n".join(f.read_text() for f in Path(app_module.__file__).parent.glob("*.py"))
    for word in ("ON CONFLICT", "RETURNING", " OVER (", "DROP COLUMN", "json_extract", "WITH RECURSIVE", "iif("):
        assert word not in text, word
    assert plans.OWN == "own"


def test_page_of_an_account(desk):
    """Each account has a best practice score, a CIS score of its own, and the steps for what is open."""
    org = desk.store.one("SELECT id FROM orgs WHERE plan='own'")["id"]
    tid = desk.store.run("INSERT INTO targets(org_id,kind,name,config,secrets,size,created,created_by) VALUES(?,'aws','A','{}',?,2,?,'x')", org, desk.store.seal({}), time.time())
    t, sid = desk.store.one("SELECT * FROM targets WHERE id=?", tid), desk.store.run("INSERT INTO scans(org_id,target_id,status,actor,created) VALUES(?,?,'running','x',?)", org, tid, time.time())
    desk.app.state.engine.save(sid, t, "111111111111", "One", {"us-east-1": {"s3-bucket-block": (0, [Row(False, "b", "b", "Open")], None)}})
    desk.app.state.engine.save(sid, t, "222222222222", "Two", {"us-east-1": {"s3-bucket-block": (3, [], None)}})
    one, two = (desk.boss.get(f"/internal/platforms/{tid}/account", params={"id": i * 12}).json() for i in "12")
    assert (one["score"], one["cis"]["score"], two["score"], two["cis"]["score"]) == (0, 0, 100, 100) and not two["open"]
    todo = one["open"][0]
    assert todo["fix"] and todo["link"].startswith("https://docs.aws.amazon.com/") and "b" in todo["found"][0]["command"]
    assert not any(c["number"].startswith("2.1.") for c in one["controls"])
    listed = {a["name"]: a["cis"]["score"] for a in desk.boss.get(f"/internal/platforms/{tid}/accounts").json()}
    assert listed == {"One": 0, "Two": 100}
    page = desk.boss.get("/internal/report.html", params={"target": tid, "account": "1" * 12}).text
    assert "account One" in page and "CIS score" in page and "Documentation" in page
    assert "Open" not in desk.boss.get("/internal/report.csv", params={"target": tid, "account": "2" * 12}).text
    assert desk.boss.get(f"/internal/platforms/{tid}/account", params={"id": "9"}).status_code == 404
    # a customer neither sees this account nor, until the operator allows it, a CIS score
    _, ann = desk.customer("Acme")
    assert ann.get(f"/internal/platforms/{tid}/account", params={"id": "1" * 12}).status_code == 404
    desk.store.run("UPDATE targets SET org_id=(SELECT max(id) FROM orgs) WHERE id=?", tid)
    for table in ("results", "findings", "scans"):
        desk.store.run(f"UPDATE {table} SET org_id=(SELECT max(id) FROM orgs)")
    got = ann.get(f"/internal/platforms/{tid}/account", params={"id": "1" * 12}).json()
    assert got["cis"] is None and got["controls"] == [] and got["open"][0]["cis"] == [] and got["benchmark"] == ""
    assert ann.get(f"/internal/platforms/{tid}/accounts").json()[0]["cis"] is None


def test_an_open_page_learns_about_an_update(desk):
    page = desk.boss.get("/").text
    assert "/assets/" + desk.boss.get("/internal/session").headers["x-console"] + '"' in page
