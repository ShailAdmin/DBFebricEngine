"""The inventory, the mandatory tags, and adding them from an Excel file."""

import io
import json
import time

import pytest

pytest.importorskip("moto")
import boto3
from openpyxl import Workbook, load_workbook
from test_scan_app import Desk
from test_scan_aws import cloud  # noqa: F401
from test_scan_clouds import GCP_KEY, SUB, Cloud
from test_scan_money import OWN, closed_role, connect, desk, scan  # noqa: F401

from scanfabric import azure, gcp, inventory, rest, tagging
from scanfabric.providers import Failed, Problem

SEVEN = ["Owner", "Environment", "Cost_Center", "Project", "Application_Name", "SR_Number", "map-migrated"]


def sheet(raw):
    return [list(r) for r in load_workbook(io.BytesIO(raw))["Tags"].iter_rows(values_only=True)]


def book(rows):
    b, out = Workbook(), io.BytesIO()
    b.active.title = "Tags"
    for r in rows:
        b.active.append(r)
    b.save(out)
    return out.getvalue()


def upload(c, rows, **kw):
    return c.post("/internal/tags/upload?name=mine.xlsx", content=rows if isinstance(rows, bytes) else book(rows), **kw)


def finished(c, jid):
    for _ in range(200):
        got = c.get(f"/internal/tags/{jid}").json()
        if got["status"] != "running":
            return got
        time.sleep(.05)
    raise AssertionError("adding tags did not finish")


def test_aws(desk, monkeypatch):  # noqa: F811
    closed_role(monkeypatch)
    ec2, s3 = boto3.client("ec2"), boto3.client("s3")
    full = ec2.create_volume(AvailabilityZone="us-east-1a", Size=10, TagSpecifications=[{"ResourceType": "volume", "Tags": [{"Key": k, "Value": "x"} for k in SEVEN]}])["VolumeId"]
    some = ec2.create_volume(AvailabilityZone="us-east-1a", Size=10, TagSpecifications=[{"ResourceType": "volume", "Tags": [{"Key": "Name", "Value": "=1+1"}, {"Key": "Owner", "Value": "Ann"}, {"Key": "owner", "Value": "not the same"}]}])["VolumeId"]
    none = ec2.create_volume(AvailabilityZone="us-east-1a", Size=10)["VolumeId"]
    s3.create_bucket(Bucket="plain-bucket")
    tid, boss = connect(desk), desk.boss
    scan(desk, tid)
    got = boss.get("/internal/inventory").json()
    assert [r["key"] for r in got["rules"]] == SEVEN and got["scanned"]
    assert not [e for e in got["errors"] if "stopped with an error" in e["error"]], got["errors"]
    kinds = {k["name"]: k for k in got["kinds"]}
    assert kinds["EBS volume"]["n"] == 3 and kinds["EBS volume"]["missing"] == 2 and kinds["EBS volume"]["untagged"] == 1 and kinds["S3 bucket"]["n"] == 1
    assert next(r for r in got["rules"] if r["key"] == "Owner")["missing"] == got["resources"] - 2
    assert got["missing"] == got["resources"] - 1 and got["complete"] == 1
    volumes = {r["rid"].split("/")[-1]: r for r in boss.get("/internal/inventory/resources?kind=EBS volume").json()["rows"]}
    assert volumes[full]["missing"] == [] and volumes[none]["missing"] == SEVEN and "Owner" not in volumes[some]["missing"]
    assert boss.get("/internal/inventory/resources?missing=untagged&kind=EBS volume").json()["n"] == 1

    rows = sheet(boss.get("/internal/inventory.xlsx?kind=EBS volume").content)
    head = rows[0]
    assert head[7:14] == SEVEN and len(rows) == 3
    by = {r[6].split("/")[-1]: r for r in rows[1:]}
    assert by[some][5] == "=1+1" and by[some][7] == "Ann"  # a name is never a formula
    by[some][7] = "Bob"            # there already, so it stays
    by[some][head.index("Environment")] = "prod"
    by[none][head.index("Owner")], by[none][head.index("SR_Number")], by[none][1] = "Cy", 42.0, int(OWN)
    bucket = [r for r in sheet(boss.get("/internal/inventory.xlsx?kind=S3 bucket").content)[1:]][0]
    bucket[head.index("Project")] = "Shop"
    wrong = [*by[none]]
    wrong[6] = "arn:aws:ec2:us-east-1:1:volume/vol-x"
    plan = upload(boss, [head, by[some], by[none], bucket, wrong, by[none]]).json()
    assert {c["rid"].split("/")[-1].split(":")[-1]: c["tags"] for c in plan["changes"]} == {some: {"Environment": "prod"}, none: {"Owner": "Cy", "SR_Number": "42"}, "plain-bucket": {"Project": "Shop"}}
    assert plan["tags"] == 4 and plan["n_problems"] == 3 and plan["accounts"][0]["on"] is False
    assert boss.post(f"/internal/tags/{plan['id']}/run").status_code == 409  # off until an admin turns it on
    assert boss.put(f"/internal/platforms/{tid}/fixing", json={"account": OWN, "on": True}).status_code == 200
    ec2.create_tags(Resources=[none], Tags=[{"Key": "Owner", "Value": "Dee"}])  # somebody was faster
    assert not [t for t in ec2.describe_volumes(VolumeIds=[some])["Volumes"][0]["Tags"] if t["Key"] == "Environment"]
    assert boss.post(f"/internal/tags/{plan['id']}/run").status_code == 200
    done = finished(boss, plan["id"])
    assert done["status"] == "done" and done["counts"] == {"done": 3}, done
    tags = lambda v: {t["Key"]: t["Value"] for t in ec2.describe_volumes(VolumeIds=[v])["Volumes"][0]["Tags"]}  # noqa: E731
    assert tags(none) == {"Owner": "Dee", "SR_Number": "42"} and tags(some)["Owner"] == "Ann" and tags(some)["Environment"] == "prod"
    assert s3.get_bucket_tagging(Bucket="plain-bucket")["TagSet"] == [{"Key": "Project", "Value": "Shop"}]
    assert boss.post(f"/internal/tags/{plan['id']}/run").status_code == 409
    assert boss.get("/internal/inventory/resources?text=plain-bucket").json()["rows"][0]["tags"] == {"Project": "Shop"}
    assert {"Adding tags started", "Adding tags finished"} <= {a["action"] for a in desk.store.all("SELECT action FROM audit")}
    assert boss.get("/internal/tags").json()[0]["file"] == "mine.xlsx"
    ec2.delete_volume(VolumeId=none)
    scan(desk, tid)
    assert boss.get("/internal/inventory/resources?kind=EBS volume").json()["n"] == 2


def test_rules_and_files(desk):  # noqa: F811
    boss, store = desk.boss, desk.store
    tid = connect(desk)
    add = lambda org, t, rid, tags, **k: store.run("INSERT INTO resources(org_id,target_id,cloud,account,account_name,region,kind,rid,name,tags,here,first_seen,scan_id) VALUES(?,?,?,?,'Main','r','Thing',?,?,?,?,1,1)", org, t, k.get("cloud", "aws"), k.get("account", OWN), rid, rid, json.dumps(tags), k.get("here", 1))  # noqa: E731
    put = lambda *rules: boss.put("/internal/tag-rules", json={"rules": [{"key": k, "values": v} for k, v in rules]})  # noqa: E731
    assert put(("aws:x", [])).status_code == put(("Cost-Center", []), ("cost-center", [])).status_code == put(("1a", [])).status_code == 400
    assert put(("Env", ["prod", "test"]), ("Owner", [])).status_code == 200
    add(1, tid, "a", {"Env": "Prod", "Owner": " "})
    add(1, tid, "b", {"env": "prod"}, here=0)
    got = boss.get("/internal/inventory").json()
    assert got["rules"] == [{"key": "Env", "values": ["prod", "test"], "missing": 1, "wrong": 1}, {"key": "Owner", "values": [], "missing": 2, "wrong": 0}] and got["by_hand"] == 1
    head = ["Account", "Resource ID", "Env", "Owner"]
    plan = upload(boss, [head, [OWN, "a", "test", "Ann"], [OWN, "b", "prod", None]]).json()
    assert [(c["rid"], c["tags"]) for c in plan["changes"]] == [("a", {"Owner": "Ann"})] and len(plan["problems"]) == 2
    bad = upload(boss, [head, [OWN, "b", "nope", "a<b"]]).json()
    assert bad["changes"] == [] and "not allowed" in bad["problems"][0]["text"] and "AWS allows only" in bad["problems"][1]["text"]
    for raw in (b"no", book([["x"]]), book([["Account", "Resource ID"]])):
        assert upload(boss, raw).status_code == 400
    assert upload(boss, b"x" * (tagging.SIZE + 1)).status_code == 413
    # customers start with no list, cannot upload unless that is allowed, and see nothing of others
    org, ann = desk.customer("Acme")
    got = ann.get("/internal/inventory").json()
    assert got["rules"] == [] and got["resources"] == 0 and not got["may_tag"]
    assert upload(ann, [head]).status_code == 403 and ann.get(f"/internal/tags/{bad['id']}").status_code == 404
    store.run("UPDATE users SET role='maintainer' WHERE org_id=?", org)
    assert ann.put("/internal/tag-rules", json={"rules": []}).status_code == 403


def test_names_in_each_cloud():
    want = [{"key": "Cost_Center", "values": []}]
    assert inventory.judge({"cost_center": "1"}, want, "gcp") == ([], []) and inventory.judge({"COST_CENTER": "1"}, want, "azure") == ([], []) and inventory.judge({"cost_center": "1"}, want, "aws") == (["Cost_Center"], [])
    assert tagging.fitting("gcp", "Cost_Center", "R&D Team") == ("cost_center", "r_d_team")


def change(rid, tags, kind="x"):
    return {"id": 1, "rid": rid, "region": "global", "tags": tags}


def test_azure(monkeypatch):
    vm = f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/vm"
    routes = [(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"permissions\?", {"value": [{"actions": ["*/read"], "notActions": []}]}), (r"tags/default", {"properties": {"tags": {"OWNER": "Ann"}}}),
              (r"/providers\?", {"value": [{"namespace": "Microsoft.Compute", "resourceTypes": [{"resourceType": "virtualMachines", "capabilities": "SupportsTags, SupportsLocation"}, {"resourceType": "odd", "capabilities": "None"}]}]}),
              (r"/resources\?", {"value": [{"id": vm, "name": "vm", "type": "Microsoft.Compute/virtualMachines", "location": "uksouth", "tags": {"OWNER": "Ann"}}, {"id": vm + "/odd/1", "name": "1", "type": "Microsoft.Compute/odd"}]}), (r"/resourcegroups\?", {"value": [{"id": "/subscriptions/x/resourceGroups/rg", "name": "rg"}]})]
    web = Cloud(routes)
    monkeypatch.setattr(rest.requests, "request", web)
    config, hidden = {"tenant": SUB, "client_id": SUB}, {"client_secret": "s"}
    p = azure.AzurePlace(azure.tokens(config, hidden), SUB, "Main", "global", ("account",))
    found, errors = inventory.examine(p, "azure")
    assert [(x.kind, x.name) for x in found] == [("Resource group", "rg"), ("Compute/virtualMachines", "vm")] and not errors
    with pytest.raises(Problem, match="Tag Contributor"):
        tagging.ready("azure", config, hidden, "", SUB)
    routes[1] = (r"permissions\?", {"value": [{"actions": ["Microsoft.Resources/tags/*"], "notActions": []}]})
    tagging.ready("azure", config, hidden, "", SUB)
    got = list(tagging.azure_add(config, hidden, "", SUB, [change(vm, {"Owner": "Bob", "Project": "Shop"})]))
    assert got[0][1:] == ({"Project": "Shop"}, "") and [m for m, _ in web.calls if m not in ("GET", "POST")] == ["PATCH"]


def test_google(monkeypatch):
    sent = []
    vm, api = "https://www.googleapis.com/compute/v1/projects/home-project/zones/z/instances/vm", "https://compute.googleapis.com/compute/v1/projects/home-project"
    routes = [(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"testIamPermissions", {"permissions": tagging.GCP_RIGHTS[1:]}), (r"aggregated/instances", {"items": {"zones/z": {"instances": [{"name": "vm", "selfLink": vm, "zone": "https://x/zones/z", "labels": {"owner": "ann"}}]}}}), (r"aggregated", {"items": {}}),
              (r"global/", {"items": []}), (r"setLabels", {}), (r"instances/vm$", {"labels": {"owner": "ann"}, "labelFingerprint": "f"}), (r"storage/v1/b\?", {"items": [{"name": "b", "location": "EU"}]}), (r"storage/v1/b/b", {"labels": {}}),
              (r"datasets\?", {"datasets": [{"datasetReference": {"datasetId": "d"}, "location": "EU"}]}), (r"datasets/d", {"etag": "e"}), (r"sqladmin", ({"error": {"code": 403, "message": "no"}}, 403)), (r"clusters|topics", {})]
    web = Cloud(routes)
    monkeypatch.setattr(rest.requests, "request", lambda m, u, **kw: (sent.append((m, u, kw.get("json"), kw.get("headers", {}).get("If-Match"))), web(m, u, **kw))[1])
    hidden = {"key": GCP_KEY}
    p = gcp.GcpPlace(gcp.tokens(hidden), "home-project", "Home", "global", ("account",))
    found, errors = inventory.examine(p, "gcp")
    assert {x.kind for x in found} == {"VM instance", "Bucket", "BigQuery dataset"} and list(errors) == ["SQL instance"]
    with pytest.raises(Problem, match=tagging.GCP_RIGHTS[0]):
        tagging.ready("gcp", {}, hidden, "", "home-project")
    sent.clear()
    got = list(tagging.gcp_add({}, hidden, "", "home-project", [change(x.rid, {"owner": "bob", "project": "shop"}) for x in found]))
    assert [(a, e) for _, a, e in got] == [({"project": "shop"}, ""), ({"owner": "bob", "project": "shop"}, ""), ({"owner": "bob", "project": "shop"}, "")], got
    made = [s for s in sent if s[0] == "PATCH" or "setLabels" in s[1]]
    assert made[0][1:3] == (api + "/zones/z/instances/vm/setLabels", {"labels": {"owner": "ann", "project": "shop"}, "labelFingerprint": "f"}) and made[2][3] == "e"


def test_only_tags_can_change():
    for method, url, body in (("PATCH", f"https://management.azure.com/subscriptions/{SUB}/providers/Microsoft.Resources/tags/default?api-version=2021-04-01", {"operation": "Delete", "properties": {"tags": {}}}),
                              ("PATCH", "https://storage.googleapis.com/storage/v1/b/x", {"labels": {}, "iamConfiguration": {}}), ("DELETE", "https://storage.googleapis.com/storage/v1/b/x", {"labels": {}}),
                              ("PATCH", "https://storage.googleapis.com/storage/v1/b/x/iam", {"labels": {}}), ("POST", "https://evil.example/compute/v1/projects/a/global/images/b/setLabels", {"labels": {}})):
        with pytest.raises(Failed, match="could change something"):
            rest.send(method, url, True, json=body)
