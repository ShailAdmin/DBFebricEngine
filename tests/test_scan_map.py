"""Creation dates, sizes, connections, and the diagrams that are drawn from them."""

import datetime as dt
import io
import json
import zipfile

import pytest

pytest.importorskip("moto")
import boto3
from test_scan_app import Desk  # noqa: F401
from test_scan_aws import cloud  # noqa: F401
from test_scan_clouds import GCP_KEY, SUB, Cloud
from test_scan_money import OWN, connect, desk, scan  # noqa: F401

from scanfabric import azure, diagram, gcp, inventory, relations, rest
from scanfabric.inventory import Item

NOW = dt.datetime.now(dt.timezone.utc)


def shop():
    """A load balancer, a server behind it, and the database that the server may reach."""
    ec2, elb, rds = boto3.client("ec2"), boto3.client("elbv2"), boto3.client("rds")
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnets = [ec2.create_subnet(VpcId=vpc, CidrBlock=f"10.0.{i}.0/24", AvailabilityZone=f"us-east-1{z}")["Subnet"]["SubnetId"] for i, z in enumerate("ab")]
    ec2.attach_internet_gateway(VpcId=vpc, InternetGatewayId=ec2.create_internet_gateway()["InternetGateway"]["InternetGatewayId"])
    front, back = (ec2.create_security_group(GroupName=n, Description="x", VpcId=vpc)["GroupId"] for n in ("front", "back"))
    ec2.authorize_security_group_ingress(GroupId=back, IpPermissions=[{"IpProtocol": "tcp", "FromPort": 5432, "ToPort": 5432, "UserIdGroupPairs": [{"GroupId": front}]}])
    i = ec2.run_instances(ImageId="ami-12c6146b", MinCount=1, MaxCount=1, SubnetId=subnets[0], SecurityGroupIds=[front], TagSpecifications=[{"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": "shop-server"}]}])["Instances"][0]["InstanceId"]
    lb = elb.create_load_balancer(Name="shop", Subnets=subnets, SecurityGroups=[front], Scheme="internet-facing")["LoadBalancers"][0]
    tg = elb.create_target_group(Name="shop-targets", Protocol="HTTP", Port=80, VpcId=vpc)["TargetGroups"][0]["TargetGroupArn"]
    elb.register_targets(TargetGroupArn=tg, Targets=[{"Id": i}])
    elb.create_listener(LoadBalancerArn=lb["LoadBalancerArn"], Protocol="HTTP", Port=80, DefaultActions=[{"Type": "forward", "TargetGroupArn": tg}])
    rds.create_db_subnet_group(DBSubnetGroupName="g", DBSubnetGroupDescription="x", SubnetIds=subnets)
    db = rds.create_db_instance(DBInstanceIdentifier="orders", DBInstanceClass="db.t3.micro", Engine="postgres", Port=5432, AllocatedStorage=40, MasterUsername="u", MasterUserPassword="password1", VpcSecurityGroupIds=[back], DBSubnetGroupName="g")["DBInstance"]["DBInstanceArn"]
    return lb["LoadBalancerArn"], tg, f"arn:aws:ec2:us-east-1:{OWN}:instance/{i}", db


def names(drawing):
    return [[n["name"] for n in c["nodes"]] for c in drawing["columns"]]


def test_an_application_in_aws(desk):  # noqa: F811
    lb, tg, vm, db = shop()
    tid, boss = connect(desk), desk.boss
    scan(desk, tid)
    ask = lambda rid, c=boss: c.get("/internal/map", params={"target": tid, "account": OWN, "rid": rid})  # noqa: E731
    got = ask(lb).json()
    flow = names(got["flow"])
    assert flow[:4] == [["Visitors"], ["shop"], ["shop-targets"], ["shop-server"]] and "orders" in flow[4], flow
    lines = {(e["a"], e["b"]): e for e in got["flow"]["edges"]}
    assert lines["visitors", lb]["flow"] == lines[lb, tg]["flow"] == lines[tg, vm]["flow"] == 1 and lines[vm, db]["flow"] == 2 and "5432" in lines[vm, db]["what"]
    titles = {c["title"]: [n["kind"] for n in c["nodes"]] for c in got["map"]["columns"]}
    assert {"VPC", "Subnet"} <= set(titles["Network"]) and "Security group" in titles["Access"] and "RDS database" in titles["Data"]
    about = {c["rid"]: c for c in got["connected"]}
    assert about[db]["size"] == 40 * relations.GB and about[db]["created"] and about[vm]["created"]
    assert got["doors"][0]["since"] and got["doors"][0]["since_note"] == "Created" and not [e for e in got["errors"] if "stopped with an error" in e["error"]], got["errors"]
    # the database, seen from its own side
    other = ask(db).json()
    assert other["map"] and vm in {c["rid"] for c in other["connected"]} and other["resource"]["size_note"] == "Storage that was ordered"
    assert ask("arn:aws:ec2:us-east-1:1:instance/i-none").status_code == 404
    apps = boss.get("/internal/applications").json()["apps"]
    assert next(a for a in apps if a["rid"] == lb)["since"]
    row = boss.get("/internal/inventory/resources", params={"kind": "RDS database"}).json()["rows"][0]
    assert row["size"] == 40 * relations.GB
    # findings know it too, whatever way the check names the resource
    seen = [f["about"] for c in boss.get("/internal/checks", params={"target": tid}).json() for f in boss.get(f"/internal/checks/{c['id']}").json()["findings"]]
    assert {vm, db} & {a["rid"] for a in seen if a}
    org, ann = desk.customer("Acme")
    assert ask(lb, ann).status_code == 404
    scan(desk, tid)
    assert len(ask(lb).json()["flow"]["edges"]) == len(got["flow"]["edges"])  # a second scan replaces the connections


def test_functions_and_queues(desk):  # noqa: F811
    iam, sqs, sns, lam, s3, ddb = (boto3.client(n) for n in ("iam", "sqs", "sns", "lambda", "s3", "dynamodb"))
    role = iam.create_role(RoleName="r", AssumeRolePolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}))["Role"]["Arn"]
    ddb.create_table(TableName="orders-table", KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}], AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}], BillingMode="PAY_PER_REQUEST")
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("a.py", "def f(e, c): pass")
    fn = lam.create_function(FunctionName="worker", Runtime="python3.12", Role=role, Handler="a.f", Code={"ZipFile": raw.getvalue()}, Environment={"Variables": {"TABLE": "orders-table", "PASSWORD": "very-secret-value"}})["FunctionArn"]
    url = sqs.create_queue(QueueName="jobs")["QueueUrl"]
    q = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    lam.create_event_source_mapping(EventSourceArn=q, FunctionName="worker")
    topic = sns.create_topic(Name="news")["TopicArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=q)
    tid = connect(desk)
    scan(desk, tid)
    got = desk.boss.get("/internal/map", params={"target": tid, "account": OWN, "rid": q}).json()
    assert names(got["flow"]) == [["news"], ["jobs"], ["worker"], ["orders-table"]], got["errors"]
    links = desk.store.all("SELECT * FROM resource_links")
    assert "very-secret-value" not in json.dumps(links) and (fn, "names it in its settings") in {(x["a"], x["what"]) for x in links}
    assert next(c for c in got["connected"] if c["name"] == "worker")["created"] is None  # Lambda does not say, and nothing is made up


def test_steps_and_big_pictures():
    link = lambda a, b, flow=1: {"a": a, "b": b, "what": "x", "flow": flow}  # noqa: E731
    at = diagram.layers("lb", [link("cdn", "lb"), link("lb", "tg"), link("tg", "s1"), link("s1", "db", 2), link("db", "more", 2), link("s1", "lb"), link("other", "s1", 2)])
    assert at == {"cdn": -1, "lb": 0, "tg": 1, "s1": 2, "db": 3}  # a circle ends, and the way stops behind what may only be reached
    about = {"tg": {"kind": "Target group", "name": "tg", "area": "Entry"}, **{f"s{i}": {"kind": "EC2 instance", "name": f"s{i:02}", "area": "Runs here"} for i in range(30)}}
    d = diagram.draw([("", ["tg"]), ("", [f"s{i}" for i in range(30)])], [link("tg", f"s{i}") for i in range(30)], about, "tg")
    assert names(d)[1] == ["s00", "s01", "s02", "s03", "s04", "25 more"] and len(d["edges"]) == 6


def test_hosts_across_regions(desk):  # noqa: F811
    tid = connect(desk)
    target = desk.store.one("SELECT * FROM targets WHERE id=?", tid)
    east, west = relations.Web(), relations.Web()
    east.add("cdn", "host:front.eu-west-1.elb.amazonaws.com", "gets its content from", 1)
    east.add("cdn", "host:other.example.com", "gets its content from", 1)
    west.hosts["front.eu-west-1.elb.amazonaws.com"] = "lb"
    relations.save(desk.store, target, OWN, {"us-east-1": east, "eu-west-1": west, "global": None})
    assert {x["b"] for x in desk.store.all("SELECT b FROM resource_links")} == {"lb", "host:other.example.com"}
    w = relations.Web()
    w.add("a", "b", "belongs to")
    w.add("b", "a", "sends", 1)
    w.add("a", "b", "may", 2)
    assert [tuple(x) for x in w.links.values()] == [("b", "a", "sends", 1)]
    for host, name in (("my.files.s3.amazonaws.com", "my.files"), ("files.s3.eu-west-1.amazonaws.com", "files"), ("files.s3-website-us-east-1.amazonaws.com", "files"), ("files.s3-website.eu-central-1.amazonaws.com", "files")):
        assert relations.BUCKET_HOST.fullmatch(host)[1] == name, host


def test_azure(monkeypatch):
    at = lambda kind, name: f"/subscriptions/{SUB}/resourceGroups/rg/providers/Microsoft.{kind}/{name}"  # noqa: E731
    vm, nic, ip, disk, net, store = at("Compute/virtualMachines", "vm"), at("Network/networkInterfaces", "nic"), at("Network/publicIPAddresses", "ip"), at("Compute/disks", "d"), at("Network/virtualNetworks", "net"), at("Storage/storageAccounts", "st")
    types = {"Compute/virtualMachines": [(vm, {"networkProfile": {"networkInterfaces": [{"id": nic}]}, "storageProfile": {"osDisk": {"managedDisk": {"id": disk.upper()}}}})],
             "Network/networkInterfaces": [(nic, {"ipConfigurations": [{"properties": {"subnet": {"id": net + "/subnets/a"}, "publicIPAddress": {"id": ip}}}]})], "Compute/disks": [(disk, {"diskSizeGB": 64, "diskState": "Attached"})]}
    routes = [(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"/providers\?", {"value": []}), (r"/resourcegroups\?", {"value": []}),
              (r"/resources\?\$expand=createdTime", {"value": [{"id": r, "name": r.rsplit("/", 1)[-1], "type": "Microsoft." + "/".join(r.split("/")[-3:-1]).removeprefix("Microsoft."), "location": "uksouth", "createdTime": "2026-03-04T05:06:07.1234567Z"} for r in (vm, nic, ip, disk, net, store)]}),
              (r"UsedCapacity", {"value": [{"timeseries": [{"data": [{"timeStamp": "x", "average": 5.0}, {"timeStamp": "y", "average": 7.0}]}]}]}),
              *((rf"providers/Microsoft\.{k}\?", {"value": [{"id": r, "name": "x", "properties": p} for r, p in types.get(k, [])]}) for k in relations.AZURE), (r"metrics", {"value": []})]
    monkeypatch.setattr(rest.requests, "request", Cloud(routes))
    p = azure.AzurePlace(azure.tokens({"tenant": SUB, "client_id": SUB}, {"client_secret": "s"}), SUB, "Main", "global", ("account",))
    got = inventory.examine(p, "azure")
    by = {x.rid: x for x in got[0]}
    assert by[vm].kind == "Compute/virtualMachines" and by[vm].created == dt.datetime(2026, 3, 4, 5, 6, 7, 123456, dt.timezone.utc).timestamp()
    assert by[disk].size == 64 * relations.GB and by[store].size == 7.0 and by[net].size is None
    w = relations.examine(p, "azure", got)
    assert {(x.a, x.b, x.flow) for x in w.links.values()} == {(ip, nic, 1), (nic, vm, 1), (vm, disk, 1), (nic, net, 0)} and not w.errors


def test_google(monkeypatch):
    base = "https://www.googleapis.com/compute/v1/projects/home-project/"
    z = base + "zones/a/"
    part = lambda kind, *rows: (rf"aggregated/{kind}$", {"items": {"x": {kind: list(rows)}}})  # noqa: E731
    routes = [(r"oauth2", {"access_token": "t", "expires_in": 3600}),
              part("instances", {"name": "vm", "selfLink": z + "instances/vm", "zone": z[:-1], "creationTimestamp": "2026-02-03T00:00:00.000-07:00", "disks": [{"source": z + "disks/d"}], "metadata": {"items": [{"key": "created-by", "value": "projects/12/zones/a/instanceGroupManagers/g"}]}}),
              part("disks", {"name": "d", "selfLink": z + "disks/d", "sizeGb": "20", "users": [z + "instances/vm"]}), part("forwardingRules", {"name": "fr", "selfLink": base + "global/forwardingRules/fr", "target": base + "global/targetHttpProxies/px"}),
              part("targetHttpProxies", {"name": "px", "selfLink": base + "global/targetHttpProxies/px", "urlMap": base + "global/urlMaps/um"}), part("urlMaps", {"name": "um", "selfLink": base + "global/urlMaps/um", "defaultService": base + "global/backendServices/bs"}),
              part("backendServices", {"name": "bs", "selfLink": base + "global/backendServices/bs", "backends": [{"group": z + "instanceGroups/g"}]}), part("instanceGroups", {"name": "g", "selfLink": z + "instanceGroups/g", "zone": z[:-1]}),
              (r"aggregated/", {"items": {}}), (r"run.googleapis", {"items": [{"metadata": {"name": "api"}, "spec": {"template": {"metadata": {"annotations": {"run.googleapis.com/cloudsql-instances": "home-project:eu:db"}}}}}]}),
              (r"total_bytes", {"timeSeries": [{"resource": {"labels": {"bucket_name": "b"}}, "points": [{"value": {"doubleValue": 9.0}}, {"value": {"doubleValue": 1.0}}]}]}), (r"storage/v1/b\?", {"items": [{"name": "b", "timeCreated": "2025-01-02T00:00:00Z"}]}), (r".", {})]
    monkeypatch.setattr(rest.requests, "request", Cloud(routes))
    p = gcp.GcpPlace(gcp.tokens({"key": GCP_KEY}), "home-project", "Home", "global", ("account",))
    got = inventory.examine(p, "gcp")
    by = {x.name: x for x in got[0]}
    assert by["vm"].created == dt.datetime(2026, 2, 3, 7, tzinfo=dt.timezone.utc).timestamp() and by["d"].size == 20 * relations.GB and by["b"].size == 9.0, got
    w = relations.examine(p, "gcp", got)
    edges = [{"a": x.a, "b": x.b, "what": x.what, "flow": x.flow} for x in w.links.values()]
    way = diagram.layers(by["fr"].rid, edges)
    assert [r.rsplit("/", 1)[-1] for r in sorted(way, key=way.get)] == ["fr", "px", "um", "bs", "g", "vm", "d"] and not w.errors
    assert ("//run.googleapis.com/projects/home-project/services/api", "//sqladmin.googleapis.com/projects/home-project/instances/db") in {(e["a"], e["b"]) for e in edges}


def test_sizes_in_aws(desk):  # noqa: F811
    boto3.client("s3").create_bucket(Bucket="large-bucket")
    day = NOW.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=1)
    boto3.client("cloudwatch").put_metric_data(Namespace="AWS/S3", MetricData=[{"MetricName": "BucketSizeBytes", "Timestamp": day, "Value": v, "Unit": "Bytes", "Dimensions": [{"Name": "BucketName", "Value": "large-bucket"}, {"Name": "StorageType", "Value": t}]} for t, v in (("StandardIAStorage", 1000.0), ("GlacierStorage", 500.0))])
    boto3.client("ec2").create_volume(AvailabilityZone="us-east-1a", Size=7)
    scan(desk, connect(desk))
    rows = {k: desk.boss.get("/internal/inventory/resources", params={"kind": k}).json()["rows"] for k in ("S3 bucket", "EBS volume", "KMS key", "VPC")}
    assert rows["S3 bucket"][0]["size"] == 1500 and rows["S3 bucket"][0]["created"]
    assert rows["EBS volume"][0]["size"] == 7 * relations.GB and rows["EBS volume"][0]["created"]
    assert relations.each([Item("x", "Odd", "x", "r")], {}, "")[0].created is None
