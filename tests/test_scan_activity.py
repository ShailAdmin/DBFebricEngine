"""The last activity of resources without a last use, and flow diagrams for every resource."""

import datetime as dt
import json

import pytest

pytest.importorskip("moto")
from test_scan_app import Desk  # noqa: F401
from test_scan_aws import cloud  # noqa: F401
from test_scan_clouds import GCP_KEY, SUB, Cloud
from test_scan_money import OWN, connect, desk, scan  # noqa: F401
from test_scan_tags import sheet
from test_scan_usage import Fake, ago, look

from scanfabric import activity, azure, diagram, gcp, inventory, rest, usage
from scanfabric.inventory import Item
from scanfabric.providers import Failed
from scanfabric.usage import Use

EC2 = "arn:aws:ec2:us-east-1:1:"


def event(name, days, source="ec2", resources=(), asked=None, **more):
    return {"EventName": name, "EventTime": ago(days), "EventSource": f"{source}.amazonaws.com", "ReadOnly": more.pop("read", "false"), "Resources": [{"ResourceName": r} for r in resources],
            "CloudTrailEvent": json.dumps({"requestParameters": asked, **more})}


class Trail(Fake):
    """CloudTrail with pages."""
    def __init__(self, pages, single=None, **kw):
        super().__init__(**kw)
        self.pages, self.single, self.asked = pages, single or {}, []

    def client(self, name):
        assert name == "cloudtrail"
        return self

    def lookup_events(self, LookupAttributes, MaxResults, NextToken="0"):
        a = LookupAttributes[0]
        self.asked.append(a["AttributeValue"])
        if a["AttributeKey"] == "ResourceName":
            return {"Events": self.single.get(a["AttributeValue"], [])}
        n = int(NextToken)
        return {"Events": self.pages[n], **({"NextToken": str(n + 1)} if n + 1 < len(self.pages) else {})}


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(activity, "WAIT", 0)


def item(rid, kind="Thing", name="", use=Use("")):
    return Item(rid, kind, name or rid.rsplit("/", 1)[-1], "us-east-1", {}, use=use)


def test_the_last_change_in_aws():
    sg, q, fn = EC2 + "security-group/sg-0a1b2c3d4e", "arn:aws:sqs:us-east-1:1:orders", "arn:aws:lambda:us-east-1:1:function:orders"
    things = [item(sg, use=Use("idle", None, "x")), item(q, name="orders"), item(fn, name="orders"), item(EC2 + "volume/vol-0123456789", use=Use("now")), item(EC2 + "subnet/subnet-0a1b2c3d4e", name="web")]
    p = Trail([[event("DeleteQueue", 1, "sqs", asked={"queueName": "orders"}, errorCode="AccessDenied"), event("GetQueueUrl", 1, "sqs", ["orders"], read="true"), event("CreateTags", 1, asked={"x": "web"})],
               [event("UpdateFunctionCode", 4, "lambda", asked={"functionName": "orders"}), event("RunInstances", 9, asked={"groups": [{"groupId": "sg-0a1b2c3d4e"}]}), event("RunInstances", 20, resources=["sg-0a1b2c3d4e"])]])
    a, b, c, d, e = [x.act for x in activity.aws(p, things)]
    assert a == (ago(9).timestamp(), "Last recorded change: RunInstances") and c.at == ago(4).timestamp()
    assert b.at is None and "no change in the last 90 days" in b.note and d is None and e.at is None  # a refused call is no change, and a name can belong to something else
    assert p.asked == ["false", "false"]


def test_a_busy_account_is_asked_one_by_one(monkeypatch):
    monkeypatch.setattr(activity, "PAGES", 1)
    monkeypatch.setattr(activity, "SINGLE", 2)
    ids = [EC2 + f"subnet/subnet-0000000{i}" for i in range(4)]
    p = Trail([[event("X", 1, resources=["subnet-00000000"])], []], {"subnet-00000001": [event("DescribeSubnets", 1, resources=["subnet-00000001"], read="true"), event("ModifySubnetAttribute", 80, resources=["subnet-00000001"])]})
    got = [x.act for x in activity.aws(p, [item(i) for i in ids])]
    assert got[0].at and got[1].note.endswith("ModifySubnetAttribute") and "last 90 days" in got[2].note and "among the latest 50" in got[3].note


def test_stored_data_and_refusals():
    bucket = item("arn:aws:s3:::b", "S3 bucket", "b")
    size = {("AWS/S3", "NumberOfObjects", "b"): [(ago(3), 5.0), (ago(5), 4.0), (ago(4), 5.0), (ago(2), 5.0)]}
    got = activity.aws(Trail([[event("PutBucketTagging", 30, "s3", ["b"])]], metrics=size), [bucket])[0].act
    assert got.at == pytest.approx(ago(4).timestamp()) and "stored data" in got.note
    p = Trail([[]])
    p.lookup_events = lambda **_: (_ for _ in ()).throw(Failed("AccessDenied", "not allowed", True))
    assert "could not be read: not allowed" in activity.aws(p, [bucket])[0].act.note
    p.lookup_events = lambda **_: {}[1]
    assert "report it" in activity.aws(p, [bucket])[0].act.note


def test_more_kinds_say_when_they_were_used():
    p = Fake(instances=[], describe_volumes=[{"VolumeId": "v", "SnapshotId": "snap-1", "CreateTime": ago(8)}], describe_images=[{"ImageId": "i", "BlockDeviceMappings": [{"Ebs": {"SnapshotId": "snap-2"}}, {"DeviceName": "x"}]}], describe_cluster={"cluster": {"status": "ACTIVE"}})
    a, b, c, k = look(p, *(("EBS snapshot", f"x/snap-{i}") for i in (1, 2, 3)), ("EKS cluster", "x/c"))
    assert a.at == ago(8).timestamp() and b.state == "now" and c.state == "" and k.state == "now"


def test_azure(monkeypatch):
    rid = f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.Web/serverFarms/plan"
    monkeypatch.setattr(rest.requests, "request", Cloud([(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"/providers\?", {"value": []}), (r"/resourcegroups\?", {"value": [{"id": f"/subscriptions/{SUB}/resourceGroups/{n}", "name": n} for n in ("rg", "empty")]}),
                                                        (r"/resources\?\$expand=createdTime,changedTime", {"value": [{"id": rid, "name": "plan", "type": "Microsoft.Web/serverFarms", "changedTime": "2026-11-02T00:00:00Z"}]}), (r".", {"value": []})]))
    got = {x.name: x.act for x in inventory.examine(azure.AzurePlace(azure.tokens({"tenant": SUB, "client_id": SUB}, {"client_secret": "s"}), SUB, "Main", "global", ("account",)), "azure")[0]}
    assert got["plan"].at == got["rg"].at == dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc).timestamp() and "this group" in got["rg"].note and got["empty"].at is None


def test_google(monkeypatch):
    entry = lambda name, method, day, **status: {"timestamp": f"2026-12-{day:02d}T00:00:00Z", "protoPayload": {"resourceName": name, "methodName": method, "status": status}}  # noqa: E731
    monkeypatch.setattr(rest.requests, "request", Cloud([(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"entries:list", {"entries": [entry("projects/_/buckets/b", "storage.buckets.update", 9, code=7), entry("projects/_/buckets/b/objects/x", "storage.objects.update", 8), entry("projects/home-project/topics/t", "Publisher.UpdateTopic", 5), entry("projects/home-project/topics/t", "CreateTopic", 1)]})]))
    p = gcp.GcpPlace(gcp.tokens({"key": GCP_KEY}), "home-project", "Home", "global", ("account",))
    got = [x.act for x in activity.gcp(p, [item("//storage.googleapis.com/b"), item("//pubsub.googleapis.com/projects/home-project/topics/t"), item("//bigquery.googleapis.com/projects/home-project/datasets/d")])]
    assert got[0].note.endswith("objects.update") and got[1].note.endswith("UpdateTopic") and got[2].at is None and "400 days" in got[2].note


def test_flows_for_every_kind(desk):  # noqa: F811
    from test_scan_map import names, shop
    lb, tg, vm, db = shop()
    tid, boss = connect(desk), desk.boss
    scan(desk, tid)
    shapes = {}
    for r in [r for k in boss.get("/internal/inventory").json()["kinds"] for r in boss.get("/internal/inventory/resources", params={"kind": k["name"]}).json()["rows"][:20]]:
        got = boss.get("/internal/map", params={"target": tid, "account": r["account"], "rid": r["rid"]}).json()
        assert sum(n["main"] for c in got["flow"]["columns"] for n in c["nodes"]) == 1, r["rid"]
        shapes.setdefault(r["kind"], []).append((got["shape"], got["flow"]))
    shape, flow = shapes["RDS database"][0]  # who may reach it, and how requests come there
    assert shape == "way" and names(flow)[:5] == [["Visitors"], ["shop"], ["shop-targets"], ["shop-server"], ["orders"]], names(flow)
    shape, flow = next(x for x in shapes["Security group"] if "shop-server" in json.dumps(x[1]))
    assert shape == "around" and names(flow)[0][0] in ("front", "back") and {e["flow"] for e in flow["edges"]} >= {0, 1}
    row = boss.get("/internal/inventory/resources", params={"kind": "Security group"}).json()["rows"][0]
    assert row["act_note"]
    desk.store.run("UPDATE resources SET act_at=?, act_note='Last recorded change: X', used_state='' WHERE kind='VPC'", dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc).timestamp())
    assert "Last activity 2026-12-03. Last recorded change: X" in json.dumps(sheet(boss.get("/internal/inventory.xlsx?missing=&kind=VPC").content))


def test_circles_end():
    link = lambda a, b, flow=1: {"a": a, "b": b, "what": "x", "flow": flow}  # noqa: E731
    at, way = diagram.around("net", [link("a", "net", 0), link("b", "net", 0), link("a", "b"), link("b", "a"), link("b", "c")])
    assert at["net"] == 0 and min(at[r] for r in "abc") == 1 and len(way) == 5
    assert diagram.around("x", []) == ({"x": 0}, [])
