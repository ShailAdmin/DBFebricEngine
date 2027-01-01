"""Which protections of the clouds are on, and where there are gaps."""

import json
import time

import pytest

pytest.importorskip("moto")
import boto3
from test_scan_app import Desk  # noqa: F401
from test_scan_aws import cloud  # noqa: F401
from test_scan_money import OWN, connect, desk, scan  # noqa: F401
from test_scan_usage import Fake

from scanfabric import protection
from scanfabric.checks import ALL, enable
from scanfabric.providers import Failed


def run(check, p):
    return [(r.ok, r.detail) for r in ALL[check].run(p)]


class One(Fake):
    Failed, account_name, regions = Failed, "one", ["us-east-1", "eu-west-1"]

    def instances(self):
        return self.answers.get("instances", [])

    def buckets(self):
        return self.answers.get("buckets", [])

    @property
    def whole(self):
        return self


def test_every_measure_has_its_check():
    assert all(not m.checks or ALL[m.checks].provider == m.provider for m in protection.MEASURES)
    assert all(m.link.startswith("https://") or m.cost != "paid" for m in protection.MEASURES)
    assert len({m.checks or m.name for m in protection.MEASURES}) == len(protection.MEASURES)


def test_new_checks_in_aws():
    gd = dict(list_detectors=["d"], get_detector={"Status": "ENABLED", "Features": [{"Name": "S3_DATA_EVENTS", "Status": "ENABLED"}]})
    assert run("guardduty-plans", One(buckets=[{"region": "us-east-1"}], **gd)) == [(True, "")]
    assert run("guardduty-plans", One(instances=[{}], list_functions=[1], **gd)) == [(False, "Off for malware on servers, functions.")]
    assert run("guardduty-plans", One()) == []  # that GuardDuty is off is another finding
    lb = lambda s: {"LoadBalancerArn": s, "LoadBalancerName": s, "Type": "application", "Scheme": s}  # noqa: E731
    p = One(describe_load_balancers=[lb("internet-facing"), lb("internal")], get_web_acl_for_resource={})
    assert run("elb-waf", p) == [(False, "No web application firewall.")]
    assert run("backup-plan", One()) == [] and run("backup-plan", One(instances=[1]))[0][0] is False and run("backup-plan", One(instances=[1], list_backup_plans=[1]))[0][0]
    assert run("ec2-imds-default", One(get_instance_metadata_defaults={"AccountLevel": {"HttpTokens": "required"}}))[0][0] and not run("ami-block-public", One(get_image_block_public_access_state={"ImageBlockPublicAccessState": "unblocked"}))[0][0]
    assert run("org-sign-in", One(list_instances=[{"OwnerAccountId": "other"}])) == [(False, "IAM Identity Center is not on for the organisation.")] and run("org-sign-in", One(list_instances=[{"OwnerAccountId": "1"}]))[0][0]
    trail = {"TrailARN": "arn:aws:cloudtrail:us-east-1:1:trail/t", "HomeRegion": "us-east-1", "IsOrganizationTrail": True, "IsMultiRegionTrail": True}
    assert run("org-trail", One(describe_trails={"trailList": [trail]}, get_trail_status={"IsLogging": True}))[0][0]
    assert "turned off" in run("org-trail", One(describe_trails={"trailList": [trail]}, get_trail_status={"IsLogging": False}))[0][1]
    assert enable.PLANS


def test_states():
    row = lambda p=0, f=0, e=None: {"passed": p, "failed": f, "error": e}  # noqa: E731
    assert protection.judge([row(1), row(0, 1)], 1) == ("part", "Missing in 1 of 2 regions") and protection.judge([row(0, 1)] * 3, 3)[0] == "off" and protection.judge([row(0, 5)], 5) == ("off", "Missing in 5 of 5 resources")
    assert protection.judge([row(0, 1)], 0)[0] == "accepted" and protection.judge([row()], 0)[0] == "none" and protection.judge([row(1), row(e="no")], 0) == ("unknown", "no") and protection.judge([row(3)], 0)[0] == "on"
    t = protection.together
    assert t(["on", "accepted"]) == "on" and t(["on", "off"]) == "part" and t(["off", "unknown"]) == "off" and t(["on", "unknown"]) == "unknown" and t(["none"]) == "none"


def test_the_page(desk):  # noqa: F811
    boto3.client("ec2").enable_ebs_encryption_by_default()
    tid, boss = connect(desk), desk.boss
    assert boss.get("/internal/protection").json()["measures"] == []
    scan(desk, tid)
    got = boss.get("/internal/protection").json()
    by = {m["id"]: m for m in got["measures"]}
    assert by["guardduty"]["state"] == "off" and by["guardduty"]["cost"] == "paid" and by["guardduty"]["accounts"][0]["account"] == OWN and by["ebs-default"]["state"] in ("on", "part")
    assert by["guardduty"]["command"] == "aws guardduty create-detector --region REGION --enable" and "gcp" not in {m["provider"] for m in got["measures"]}
    me = next(a for a in got["accounts"] if a["account"] == OWN)
    assert "GuardDuty" in me["off"] and sum(g["all"] for g in me["groups"]) <= got["all"] + 1 and got["free"] > 0
    texts = " ".join(b["text"] for b in got["blind"])
    assert "somebody presses the button" in texts and "never scanned" not in texts
    # an accepted finding is no gap
    db = desk.store
    db.run("UPDATE findings SET accepted=?, accepted_why='x' WHERE check_id='guardduty'", time.time())
    assert {m["id"]: m for m in boss.get("/internal/protection", params={"target": tid, "account": OWN}).json()["measures"]}["guardduty"]["state"] == "accepted"
    db.run("UPDATE targets SET config=json(?) WHERE id=?", json.dumps({**json.loads(db.one("SELECT config FROM targets WHERE id=?", tid)["config"]), "regions": "us-east-1", "leave_out": "999999999999"}), tid)
    db.run("UPDATE scans SET finished=?, notes=? WHERE target_id=?", time.time() - 50 * 86400, json.dumps([{"account": "2", "name": "Audit", "text": "No role there."}]), tid)
    texts = " ".join(b["text"] for b in boss.get("/internal/protection").json()["blind"])
    assert "50 days old" in texts and "Audit could not be scanned: No role there." in texts and "Only these regions" in texts and "999999999999" in texts
    _, ann = desk.customer("Acme")
    assert ann.get("/internal/protection").json()["accounts"] == [] and ann.get("/internal/protection", params={"target": tid}).status_code == 404
