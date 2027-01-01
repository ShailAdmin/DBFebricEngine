"""When resources were last used."""

import datetime as dt
import json
import sqlite3
import time
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("moto")
import boto3
from test_scan_app import Desk  # noqa: F401
from test_scan_aws import cloud  # noqa: F401
from test_scan_clouds import GCP_KEY, SUB, Cloud
from test_scan_money import closed_role, connect, desk, scan  # noqa: F401
from test_scan_tags import sheet

from scanfabric import azure, gcp, inventory, rest, usage
from scanfabric.inventory import Item
from scanfabric.providers import Failed
from scanfabric.store import Store

NOW = dt.datetime.now(dt.timezone.utc)


def ago(days):
    return NOW - dt.timedelta(days=days)


class Fake:
    """Answers AWS's questions from a table. What is a Failed is refused."""
    account, region = "1", "us-east-1"

    def __init__(self, metrics=None, **answers):
        self.metrics, self.answers, self.calls = metrics or {}, answers, []

    def get(self, service, operation, **kw):
        self.calls.append(operation)
        if operation == "get_metric_statistics":
            got = self.metrics.get((kw["Namespace"], kw["MetricName"], kw["Dimensions"][0]["Value"]), {})
            if isinstance(self.metrics, Failed):
                raise self.metrics
            return {"Datapoints": [{"Timestamp": at, kw["Statistics"][0]: n} for at, n in got]}
        got = self.answers.get(operation, {})
        got = got(kw) if callable(got) else got
        if isinstance(got, Exception):
            raise got
        return got

    def all(self, service, operation, key, **kw):
        return self.get(service, operation, **kw) or []

    def instances(self):
        return self.answers["instances"]


def look(p, *things):
    return [x.use for x in usage.aws(p, [Item(rid, kind, rid.rsplit("/", 1)[-1], "us-east-1", {}) for kind, rid in things], {})]


def test_states_and_dates_in_aws():
    stopped = {"InstanceId": "i-2", "State": {"Name": "stopped"}, "LaunchTime": ago(90), "StateTransitionReason": "User initiated (2026-10-05 08:30:00 GMT)"}
    p = Fake(instances=[{"InstanceId": "i-1", "State": {"Name": "running"}, "LaunchTime": ago(3), "ImageId": "ami-1"}, stopped, {**stopped, "InstanceId": "i-3", "StateTransitionReason": ""}],
             describe_volumes=[{"VolumeId": "v-1", "Attachments": [{"InstanceId": "i-1"}]}, {"VolumeId": "v-2", "Attachments": [{"InstanceId": "i-2"}]}, {"VolumeId": "v-3", "Attachments": []}],
             describe_images=[{"ImageId": "ami-1"}, {"ImageId": "ami-2", "LastLaunchedTime": "2026-02-17T20:22:19Z"}, {"ImageId": "ami-3"}],
             describe_network_interfaces=[{"Groups": [{"GroupId": "sg-1"}], "SubnetId": "s-1", "VpcId": "vpc-1"}], list_secrets=[{"ARN": "arn:x/a", "LastAccessedDate": ago(5)}, {"ARN": "arn:x/b"}],
             get_key_last_usage=lambda kw: Failed("AccessDenied", "no", True) if kw["KeyId"].endswith("1") else {"KeyLastUsage": {}, "TrackingStartDate": ago(200)},
             describe_log_streams=lambda kw: {"logStreams": [{"lastEventTimestamp": 1_700_000_000_000}]}, metrics={("AWS/EBS", "VolumeReadOps", "v-3"): [(ago(40), 9.0), (ago(60), 9.0)]})
    vm = "arn:aws:ec2:us-east-1:1:instance/"
    a, b, c = look(p, *(("EC2 instance", vm + i) for i in ("i-1", "i-2", "i-3")))
    assert a.state == "now" and b.state == "used" and b.at == dt.datetime(2026, 10, 5, 8, 30, tzinfo=dt.timezone.utc).timestamp() and c.state == "idle" and "Last started on" in c.note
    v = look(p, *(("EBS volume", "x/" + i) for i in ("v-1", "v-2", "v-3")))
    assert [u.state for u in v] == ["now", "used", "used"] and v[1].at == b.at and v[2].at == pytest.approx(ago(40).timestamp())
    assert [u.state for u in look(p, *(("EC2 image", "x/" + i) for i in ("ami-1", "ami-2", "ami-3")))] == ["now", "used", "never"]
    assert [u.state for u in look(p, ("Security group", "x/sg-1"), ("Security group", "x/sg-2"), ("Subnet", "x/s-1"), ("VPC", "x/vpc-2"))] == ["now", "idle", "now", "idle"]
    assert [u.state for u in look(p, ("Secret", "arn:x/a"), ("Secret", "arn:x/b"), ("Log group", "x/g"))] == ["used", "never", "used"]
    k = look(p, ("KMS key", "k/1"), ("KMS key", "k/2"))  # one key that keeps us out says nothing about the next
    assert k[0].state == "" and "did not say" in k[0].note and k[1].state == "never" and k[1].at == pytest.approx(ago(200).timestamp())
    assert look(p, ("S3 bucket", "arn:aws:s3:::b"), ("EBS snapshot", "x/snap"))[0] == usage.Use("")


def test_metrics_in_aws():
    fn, lb = "arn:aws:lambda:us-east-1:1:function:", "arn:aws:elasticloadbalancing:us-east-1:1:loadbalancer/"
    p = Fake({("AWS/Lambda", "Invocations", "a"): [(ago(9), 4.0), (ago(2), 0.0)], ("AWS/ApplicationELB", "RequestCount", "app/w/1"): [(ago(1), 5.0)], ("AWS/SQS", "NumberOfMessagesReceived", "q"): [(ago(7), 1.0)]})
    a, b, c, q = look(p, ("Lambda function", fn + "a"), ("Lambda function", fn + "b"), ("Load balancer", lb + "app/w/1"), ("SQS queue", "arn:aws:sqs:us-east-1:1:q"))
    assert a.at == pytest.approx(ago(9).timestamp()) and b.state == "never" and b.at < ago(400).timestamp() and c.state == q.state == "used"
    refused = Fake()
    refused.metrics = type("No", (Failed,), {"get": lambda self, *_: {}})("AccessDenied", "not allowed", True)
    uses = look(refused, *(("Lambda function", fn + str(i)) for i in range(5)))
    assert all(u.state == "" and "not allowed" in u.note for u in uses) and len(refused.calls) == 1  # it does not ask again and again
    many = Fake()
    uses = look(many, *(("Lambda function", fn + str(i)) for i in range(usage.MOST + 5)))
    assert len(many.calls) == usage.MOST and uses[-1].state == "" and "too many" in uses[-1].note


def test_azure(monkeypatch):
    def rid(kind, name):
        return f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.{kind}/{name}"
    data = lambda *points: {"value": [{"timeseries": [{"data": [{"timeStamp": f"{ago(d):%Y-%m-%dT00:00:00Z}", "total": n} for d, n in points]}]}]}  # noqa: E731
    routes = [(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"storageAccounts/old.*interval=P1D", ({"error": {"code": "BadRequest", "message": "interval"}}, 400)), (r"storageAccounts/old.*interval=PT1H", data((30, 2), (3, 0))),
              (r"storageAccounts/no/", ({"error": {"code": "AuthorizationFailed", "message": "no"}}, 403)), (r"virtualMachines/off.*Percentage", {"value": []}),
              (r"virtualMachines\?", {"value": [{"id": rid("Compute/virtualMachines", "ON").upper(), "properties": {"instanceView": {"statuses": [{"code": "PowerState/running"}]}}}]}),
              (r"Compute/disks\?", {"value": [{"id": rid("Compute/disks", "d"), "properties": {"diskState": "Unattached", "LastOwnershipUpdateTime": "2026-05-01T10:00:00.1234567+00:00"}}]})]
    monkeypatch.setattr(rest.requests, "request", Cloud(routes))
    p = azure.AzurePlace(azure.tokens({"tenant": SUB, "client_id": SUB}, {"client_secret": "s"}), SUB, "Main", "global", ("account",))
    got = [x.use for x in usage.azure(p, [Item(rid(k, n), k, n, "x") for k, n in (("Storage/storageAccounts", "old"), ("Compute/virtualMachines", "on"), ("Compute/virtualMachines", "off"), ("Compute/disks", "d"), ("Odd/things", "o"), ("Storage/storageAccounts", "no"))])]
    assert [u.state for u in got] == ["used", "now", "never", "used", "", ""], got
    assert usage.words(got[0].at) == usage.words(ago(30).timestamp()) and usage.words(got[3].at) == "1 May 2026"


def test_google(monkeypatch):
    base = "https://www.googleapis.com/compute/v1/projects/home-project/zones/a/"
    routes = [(r"oauth2", {"access_token": "t", "expires_in": 3600}),
              (r"aggregated/instances", {"items": {"a": {"instances": [{"selfLink": base + "instances/on", "status": "RUNNING", "lastStartTimestamp": "2026-12-01T00:00:00.000-07:00"}, {"selfLink": base + "instances/off", "status": "TERMINATED", "lastStopTimestamp": "2026-11-02T00:00:00.000-07:00"}]}}}),
              (r"aggregated/disks", {"items": {"a": {"disks": [{"selfLink": base + "disks/a", "users": [base + "instances/on"]}, {"selfLink": base + "disks/b", "lastDetachTimestamp": "2026-10-02T00:00:00.000-07:00"}]}}}),
              (r"monitoring.*request_count.*bucket", {"timeSeries": [{"resource": {"labels": {"bucket_name": "b"}}, "points": [{"interval": {"startTime": f"{ago(4):%Y-%m-%dT%H:%M:%SZ}", "endTime": f"{ago(3):%Y-%m-%dT%H:%M:%SZ}"}, "value": {"int64Value": "3"}}]}]}),
              (r"monitoring.*pubsub", ({"error": {"code": 403, "message": "Cloud Monitoring API has not been used"}}, 403))]
    monkeypatch.setattr(rest.requests, "request", Cloud(routes))
    p = gcp.GcpPlace(gcp.tokens({"key": GCP_KEY}), "home-project", "Home", "global", ("account",))
    mine = base.replace("//www.", "//compute.")
    got = [x.use for x in usage.gcp(p, [Item(r, k, r.rsplit("/", 1)[-1], "a") for k, r in (("VM instance", mine + "instances/on"), ("VM instance", mine + "instances/off"), ("Disk", mine + "disks/a"), ("Disk", mine + "disks/b"), ("Bucket", "//storage.googleapis.com/b"), ("Bucket", "//storage.googleapis.com/c"), ("Pub/Sub topic", "x/t"), ("Image", "x/i"))])]
    assert [u.state for u in got] == ["now", "used", "now", "used", "used", "never", "", ""], got
    assert "did not say" in got[6].note


def test_page_filters_and_file(desk):  # noqa: F811
    ec2 = boto3.client("ec2")
    i = ec2.run_instances(ImageId="ami-12c6146b", MinCount=1, MaxCount=1)["Instances"][0]["InstanceId"]
    boto3.client("s3").create_bucket(Bucket="plain-bucket")
    ec2.create_security_group(GroupName="alone", Description="x")
    scan(desk, connect(desk))
    boss = desk.boss
    rows = lambda q: boss.get("/internal/inventory/resources?" + q).json()["rows"]  # noqa: E731
    got = {k: rows("kind=" + k)[0] for k in ("EC2 instance", "S3 bucket")}
    assert got["EC2 instance"]["used_state"] == "now" and got["S3 bucket"]["used_state"] == "" and not got["S3 bucket"]["used_note"], got
    assert not [r for r in rows("") if "stopped with an error" in (r["used_note"] or "")]
    assert [r["rid"].split("/")[-1] for r in rows("used=now&kind=EC2 instance")] == [i] and len(rows("used=unknown&kind=S3 bucket")) == 1
    assert [r["name"] for r in rows("used=idle&kind=Security group")] == ["alone"]
    db = desk.store
    db.run("UPDATE resources SET used_state='used', used_at=? WHERE kind='S3 bucket'", time.time() - 40 * 86400)
    assert [r["kind"] for r in rows("used=30")] == ["S3 bucket"] and rows("used=90") == [] and boss.get("/internal/inventory/resources?used=x").status_code == 400
    file = sheet(boss.get("/internal/inventory.xlsx?used=30&missing=").content)
    assert len(file) == 2 and file[0][-1] == "Last used (not read)" and file[1][-1][:4].isdigit()
    assert boss.post("/internal/tags/upload?name=a.xlsx", content=boss.get("/internal/inventory.xlsx?missing=").content).status_code == 200


def test_a_database_from_before(tmp_path):
    Store(tmp_path).db.close()
    db = sqlite3.connect(next(tmp_path.glob("*.sqlite3")))
    old = db.execute("SELECT sql FROM sqlite_master WHERE name='resources'").fetchone()[0]
    db.execute("DROP TABLE resources")
    db.execute(old.split(", used_state")[0] + ")" if ", used_state" in old else old)
    db.commit()
    db.close()
    for _ in range(2):  # the second start finds the columns there
        s = Store(tmp_path)
        assert s.one("SELECT count(used_state) AS n FROM resources") == {"n": 0}
        s.db.close()
