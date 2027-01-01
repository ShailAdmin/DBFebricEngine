"""What the clouds' own security services found, the standards, and the numbers on the first page."""

import datetime as dt
import json
import time

import pytest

pytest.importorskip("moto")
from test_scan_app import Desk  # noqa: F401
from test_scan_aws import cloud  # noqa: F401
from test_scan_money import OWN, connect, desk, scan  # noqa: F401

from scanfabric import alerts, dashboard, standards
from scanfabric.alerts import Alert
from scanfabric.checks import ALL
from scanfabric.providers import Failed

NOW = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)


class Cloud:
    """Answers from a table. What is a Failed is refused."""
    account, region, Failed = "1", "us-east-1", Failed

    def __init__(self, scopes=("region",), **answers):
        self.scopes, self.answers, self.asked = scopes, answers, []

    def there(self, service, region):
        return True

    def get(self, service, operation, **kw):
        self.asked.append((operation, kw))
        got = self.answers.get(operation, {})
        if isinstance(got, Failed):
            raise got
        return got

    def all(self, service, operation, key, **kw):
        return self.get(service, operation, **kw) or []

    list = lambda self, path, *_: self.get("", next((k for k in self.answers if k in path), path)) or []  # noqa: E731


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setattr(alerts, "some", lambda p, service, operation, key, most=500, **kw: p.get(service, operation if service != "securityhub" else "hub_" + kw["Filters"]["SeverityLabel"][0]["Value"], **kw) or [])


HUB_OFF = Failed("InvalidAccessException", "not subscribed")


def test_aws_services(listed):
    account = {"accounts": [{"resourceState": {"ec2": {"status": "ENABLED"}}}]}
    hub = lambda title, product: {"Id": title, "Title": title, "ProductName": product, "Resources": [{"Id": "arn:aws:s3:::b"}], "Remediation": {"Recommendation": {"Text": "Do it.", "Url": "https://x"}}, "UpdatedAt": "2026-12-01T00:00:00Z"}  # noqa: E731
    p = Cloud(list_detectors=["d"], get_detector={"Status": "ENABLED"}, **{"list_findings": ["1", "2"]},
              get_findings={"Findings": [{"Id": "1", "Severity": 5.0, "Type": "Recon", "Title": "Somebody looks around", "UpdatedAt": "2026-12-01T00:00:00Z", "Service": {"Count": 3}, "Resource": {"InstanceDetails": {"InstanceId": "i-1"}}}, {"Id": "2", "Severity": 9.1, "Type": "Attack"}]},
              batch_get_account_status={"accounts": [{"resourceState": {"ec2": {"status": "DISABLED"}}}]}, get_macie_session=Failed("AccessDeniedException", "Macie is not enabled"), list_analyzers=Failed("AccessDenied", "may not do that", True),
              describe_hub={}, hub_HIGH=[hub("Turn on logs", "Security Hub")], hub_LOW=[hub("Other", "Partner")])
    got = alerts.examine(p, "aws")
    assert got[alerts.GUARD][0] == "on" and [(a.severity, a.name) for a in got[alerts.GUARD][1]] == [("critical", ""), ("medium", "i-1")] and "Seen 3 times" in got[alerts.GUARD][1][1].detail
    assert got[alerts.INSPECTOR][0] == got[alerts.MACIE][0] == "off" and got[alerts.ACCESS] == ("error", [], "may not do that")
    assert [a.title for a in got[alerts.HUB][1]] == ["Turn on logs", "Other"] and "Found by Partner." in got[alerts.HUB][1][1].detail
    left_out = next(kw for op, kw in p.asked if op == "hub_HIGH")["Filters"]["ProductName"]
    assert left_out == [{"Value": "GuardDuty", "Comparison": "NOT_EQUALS"}]  # nothing twice, and nothing lost when a service could not be asked

    fixed = {"findingArn": "f", "severity": "HIGH", "type": "PACKAGE_VULNERABILITY", "title": "CVE-1 - openssl", "exploitAvailable": "YES", "resources": [{"id": "arn:aws:ec2:r:1:instance/i-9", "tags": {"Name": "web"}}], "packageVulnerabilityDetails": {"vulnerablePackages": [{"name": "openssl", "fixedInVersion": "3.0.9"}]}}
    a, b = alerts.inspector(Cloud(batch_get_account_status=account, list_findings=[fixed, {**fixed, "severity": "INFORMATIONAL"}])) + [None]
    assert a.name == "web" and a.fix == "Update to openssl 3.0.9." and "known way to attack" in a.detail and b is None
    opened = {"id": "1", "resourceType": "AWS::S3::Bucket", "resource": "arn:aws:s3:::b", "isPublic": True, "principal": {"AWS": "*"}}
    a, = alerts.access(Cloud(list_analyzers=[{"arn": "a", "status": "ACTIVE", "type": "ACCOUNT"}], list_findings=[opened, {**opened, "id": "2"}]))
    assert a.severity == "high" and a.title == "S3 Bucket can be used from outside"


def test_azure_and_google():
    alert = {"id": "a", "properties": {"status": "Active", "severity": "High", "alertDisplayName": "Strange sign-in", "alertUri": "javascript:x", "remediationSteps": ["Look.", "Lock."], "compromisedEntity": "vm1", "timeGeneratedUtc": "2026-12-01T00:00:00.0000000Z"}}
    p = Cloud(("account",), **{"alerts": [alert, {"id": "b", "properties": {"status": "Dismissed", "severity": "High"}}], "assessmentMetadata": [{"name": "k", "properties": {"severity": "Low", "remediationDescription": "1. Open <b>it</b>&amp; close<br>"}}],
                               "assessments": [{"id": "s", "name": "k", "properties": {"displayName": "Turn it on", "status": {"code": "Unhealthy"}, "resourceDetails": {"id": "/x/y/vm2"}}}, {"id": "t", "name": "k", "properties": {"status": {"code": "Healthy"}}}]})
    got = alerts.examine(p, "azure")
    (a,), (b,) = got[alerts.DEFENDER][1], got[alerts.ADVICE][1]
    assert a.fix == "Look. Lock." and a.link == "" and a.at == NOW.timestamp() and (b.severity, b.name, b.fix) == ("low", "vm2", "1. Open it & close")
    row = {"finding": {"name": "n", "severity": "MEDIUM", "category": "PUBLIC_BUCKET_ACL", "resourceName": "//storage.googleapis.com/b", "nextSteps": "Close it."}, "resource": {"displayName": "b"}}
    got = alerts.examine(Cloud(("account",), securitycenter=[row, {"finding": {"severity": "SEVERITY_UNSPECIFIED"}}]), "gcp")
    assert [(a.title, a.severity, a.name) for a in got[alerts.CENTER][1]] == [("Public bucket acl", "medium", "b")]
    assert alerts.examine(Cloud(("account",), securitycenter=Failed("NotOffered", "")), "gcp")[alerts.CENTER][0] == "off"
    assert alerts.examine(Cloud(("account",)), "server") == {}


def test_kept_and_shown(desk):  # noqa: F811
    tid, boss = connect(desk), desk.boss
    target = dict(desk.store.one("SELECT * FROM targets WHERE id=?", tid))
    put = lambda sid, got: alerts.save(desk.store, sid, target, OWN, "main", got)  # noqa: E731
    put(1, {"us-east-1": {"GuardDuty": ("on", [Alert("1", "high", "Attack", name="a"), Alert("2", "low", "Attack", name="b", link="javascript:1")], ""), "Inspector": ("off", [], "")}, "eu-west-1": {"GuardDuty": ("on", [Alert("3", "low", "Noise")], "")}})
    got = boss.get("/internal/alerts").json()
    assert [(r["title"], r["severity"], r["n"]) for r in got["rows"]] == [("Attack", "high", 2), ("Noise", "low", 1)] and got["services"][0]["on"] == 2 and got["services"][1]["off"] == 1
    one = boss.get(f"/internal/alerts/{got['rows'][0]['id']}").json()
    assert one["n"] == 2 and {f["link"] for f in one["found"]} == {""}
    assert [r["title"] for r in boss.get("/internal/alerts", params={"text": "noi"}).json()["rows"]] == ["Noise"] and boss.get("/internal/alerts", params={"level": "high"}).json()["n"] == 1
    desk.store.run("UPDATE alerts SET first_seen=5")
    put(2, {"us-east-1": {"GuardDuty": ("error", [], "refused")}, "eu-west-1": {"GuardDuty": ("on", [], "")}})  # what could not be read stays, and what is gone goes
    got = boss.get("/internal/alerts").json()
    assert [r["title"] for r in got["rows"]] == ["Attack"] and got["services"][0]["notes"][0]["text"] == "refused"
    put(3, {"us-east-1": {"GuardDuty": ("on", [Alert("1", "high", "Attack")], "")}})
    assert desk.store.one("SELECT first_seen FROM alerts")["first_seen"] == 5
    _, ann = desk.customer("Acme")
    assert ann.get("/internal/alerts").json() == {"services": [], "rows": [], "more": False, "n": 0} and ann.get(f"/internal/alerts/{got['rows'][0]['id']}").status_code == 404


def test_every_check_counts_for_a_standard():
    known = {i for t in standards.TOPICS for i in standards.checks_of(t)}
    assert known == set(ALL)
    for s in standards.STANDARDS.values():
        assert len({n for n, *_ in s.parts}) == len(s.parts) <= s.total and {i for p in s.parts for i in standards.checks_of(p[2])}
        assert not {i for p in s.parts for i in standards.checks_of(p[2])} - set(ALL)


def test_scores(desk):  # noqa: F811
    tid, boss = connect(desk), desk.boss
    assert all(s["score"] is None for s in boss.get("/internal/standards").json())
    scan(desk, tid)
    rows = {s["id"]: s for s in boss.get("/internal/standards").json()}
    assert all(0 <= s["score"] <= 100 and s["open"] for s in rows.values())
    pci = boss.get("/internal/standards/pci", params={"target": tid, "account": OWN}).json()
    mfa = next(p for p in pci["parts"] if p["number"] == "8.4")
    assert mfa["state"] == "open" and mfa["checks"][0]["id"] == "root-mfa" and pci["first"][0]["severity"] == "critical" and boss.get("/internal/standards/none").status_code == 404
    desk.store.run("UPDATE findings SET accepted=?, accepted_why='x'", time.time())
    assert {s["score"] for s in boss.get("/internal/standards").json()} == {100}
    assert "ISO 27001" in boss.get("/internal/report.html").text
    _, ann = desk.customer("Acme")
    assert all(s["score"] is None for s in ann.get("/internal/standards").json()) and ann.get("/internal/standards/pci", params={"target": tid}).status_code == 404


def test_first_page(desk):  # noqa: F811
    tid, db, day = connect(desk), desk.store, 86400
    now = int(time.time() // day) * day + 3600
    scan(desk, tid)
    db.run("DELETE FROM findings")
    db.run("UPDATE scans SET finished=?", now - 20 * day)
    add = lambda level, came, state="open", fixed=None, accepted=None: db.run("INSERT INTO findings(org_id,target_id,key,account,account_name,region,check_id,severity,resource,name,detail,title,fix,first_seen,last_seen,scan_id,state,fixed,accepted) VALUES(1,?,?,'1','one','r','root-mfa',?,'r','n','','','',?,?,1,?,?,?)",  # noqa: E731
                                                                              tid, json.dumps([level, came, state, accepted]), level, came, now, state, fixed, accepted)
    add(0, now - 20 * day)
    add(1, now - 20 * day, "fixed", now - 5 * day)
    add(3, now - 2 * day)
    add(3, now - 20 * day, accepted=now - 10 * day)
    got = dashboard.trend(db, 1, None, now)
    assert len(got["days"]) == 21 and {k: got["days"][0][k] for k in ("critical", "high", "low")} == {"critical": 1, "high": 1, "low": 1}
    assert {k: got["days"][-1][k] for k in ("critical", "high", "low")} == {"critical": 1, "high": 0, "low": 1}
    assert sum(w["new"] for w in got["weeks"]) == 1 and sum(w["closed"] for w in got["weeks"]) == 2
    page = desk.boss.get("/internal/overview").json()
    assert page["standards"] and page["protection"]["groups"] and page["platforms"][0]["id"] == tid and {s["service"] for s in page["services"]} == {"GuardDuty", "Inspector", "Macie", "IAM Access Analyzer", "Security Hub"}
