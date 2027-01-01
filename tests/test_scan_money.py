"""Cost recommendations, and the fixes that an admin runs, against the simulation in moto."""

import datetime as dt
import json
import time

import pytest

pytest.importorskip("moto")
import boto3
import yaml
from botocore.exceptions import ClientError
from test_scan_app import Desk
from test_scan_aws import cloud  # noqa: F401

from scanfabric import aws, fixes, savings, tagging
from scanfabric.engine import Engine
from scanfabric.providers import Failed

OWN = "123456789012"


@pytest.fixture
def desk(cloud, tmp_path, monkeypatch):  # noqa: F811
    d = Desk(tmp_path)
    d.engine = Engine(d.store)
    monkeypatch.setattr(aws, "server_identity", lambda: {"account": OWN, "arn": f"arn:aws:iam::{OWN}:role/scanner", "on_aws": True})
    return d


def connect(desk, org=1):
    config, _ = aws.clean({"auth": "server", "regions": "us-east-1"}, {}, True)
    return desk.store.run("INSERT INTO targets(org_id,kind,name,config,secrets,proven,size,created,created_by) VALUES(?,'aws','AWS',?,?,1,1,?,'me')", org, json.dumps(config), desk.store.seal({}), time.time())


def scan(desk, tid):
    sid = desk.engine.start(desk.store.one("SELECT * FROM targets WHERE id=?", tid), "me")
    for _ in range(2000):
        s = desk.store.one("SELECT * FROM scans WHERE id=?", sid)
        if s["status"] not in ("queued", "running"):
            assert s["status"] == "done", s["error"]
            return
        time.sleep(.05)
    raise AssertionError("the scan did not finish")


def groups(c, more=""):
    return {g["id"]: g for g in c.get("/internal/savings" + more).json()["groups"]}


def closed_role(monkeypatch):
    """moto does not look at trust policies, so the check for an open role would always complain."""
    monkeypatch.setattr(aws, "_refuse_open_role", lambda *_: None)


def test_savings(desk):
    ec2 = boto3.client("ec2")
    loose = ec2.create_volume(AvailabilityZone="us-east-1a", Size=100, VolumeType="gp3")["VolumeId"]
    ec2.allocate_address(Domain="vpc")
    tid = connect(desk)
    scan(desk, tid)
    got = desk.boss.get("/internal/savings").json()
    found = {g["id"]: g for g in got["groups"]}
    assert found["disk-unattached"]["found"][0]["monthly"] == 8 and found["address-unused"]["n"] == 1 and got["scanned"]
    assert got["saving"]["USD"] == pytest.approx(8 + 3.65)
    assert not [e for e in got["errors"] if "stopped with an error" in e["error"] and "NotImplementedError" not in e["error"]]
    page = desk.boss.get(f"/internal/platforms/{tid}/account?id={OWN}").json()
    assert page["saving"] == got["saving"] and page["fixing"] is None
    assert loose in desk.boss.get("/internal/savings.csv").text
    # money never changes the security score, and what is dismissed stays so
    assert not {"disk-unattached"} & {c["id"] for c in desk.boss.get("/internal/checks").json()}
    row = found["disk-unattached"]["found"][0]["id"]
    assert desk.boss.post(f"/internal/savings/{row}/dismiss", json={"why": "Needed in May"}).status_code == 200
    scan(desk, tid)
    got = desk.boss.get("/internal/savings").json()
    assert got["saving"]["USD"] == 3.65 and got["dismissed"][0]["dismissed_why"] == "Needed in May"
    desk.boss.post(f"/internal/savings/{row}/restore")
    ec2.delete_volume(VolumeId=loose)
    scan(desk, tid)
    assert "disk-unattached" not in groups(desk.boss)


def test_amounts():
    assert savings.disk({"VolumeType": "gp3", "Size": 100, "Iops": 4000, "Throughput": 225}) == pytest.approx(8 + 5 + 4)
    for size in (8, 100, 170, 171, 500, 1000, 2000, 5334, 16000):
        v = {"VolumeType": "gp2", "Size": size, "Iops": min(16000, max(100, 3 * size))}
        to = savings.as_gp3(v)
        assert to["Iops"] >= v["Iops"] and to["Throughput"] <= to["Iops"] / 4, size
    rows = [{"monthly": m, "currency": c, "target_id": 1, "account": "a", "resource": r} for m, c, r in ((5, "USD", "vol-1"), (7, "USD", "vol-1"), (2, "USD", "vol-2"), (None, "USD", "x"), (3, "INR", "y"))]
    assert savings.total(rows) == {"USD": 9, "INR": 3}


class Place:
    region, account, scopes = "us-east-1", OWN, ("region", "account")

    def __init__(self, **answers):
        self.answers = answers

    def all(self, service, call, key="", **_):
        got = self.answers.get(call, [])
        if isinstance(got, Exception):
            raise got
        return got

    def get(self, service, call, **_):
        return self.answers.get(call, {})

    def instances(self):
        return self.answers.get("instances", [])


def test_what_counts_as_idle():
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=90)
    days = lambda n, v: {"Datapoints": [{"Maximum": v, "Sum": v}] * n}  # noqa: E731
    server = {"InstanceId": "i-1", "InstanceType": "m5.large", "State": {"Name": "running"}, "LaunchTime": old}
    run = lambda which, **a: list(savings.ALL[which].run(Place(**a)))  # noqa: E731
    assert run("server-idle", instances=[server], get_metric_statistics=days(14, 2))
    assert not run("server-idle", instances=[server], get_metric_statistics=days(14, 40))
    assert not run("server-idle", instances=[server], get_metric_statistics=days(3, 1))  # too little to tell
    assert not run("server-idle", instances=[{**server, "LaunchTime": dt.datetime.now(dt.timezone.utc)}], get_metric_statistics=days(14, 1))
    nat = {"NatGatewayId": "nat-1", "State": "available", "CreateTime": old}
    assert run("nat-idle", describe_nat_gateways=[nat], get_metric_statistics=days(14, 0))[0].monthly == 32.85
    assert not run("nat-idle", describe_nat_gateways=[nat], get_metric_statistics={})  # no data is not the same as no traffic
    halted = {**server, "State": {"Name": "stopped"}, "StateTransitionReason": "User initiated (2020-01-02 10:00:00 GMT)", "BlockDeviceMappings": [{"Ebs": {"VolumeId": "v"}}]}
    assert run("server-stopped", instances=[halted], describe_volumes=[{"VolumeId": "v", "VolumeType": "gp3", "Size": 50}])[0].monthly == 4


def test_recommendations_from_aws():
    mine = {"recommendationId": "r", "accountId": OWN, "region": "us-east-1", "resourceId": "i-1", "actionType": "Rightsize", "currentResourceSummary": "m5.xlarge", "recommendedResourceSummary": "m5.large", "estimatedMonthlySavings": 70.081, "currencyCode": "USD", "restartNeeded": True, "implementationEffort": "Medium"}
    run = lambda **a: list(savings.ALL["hub"].run(Place(**a)))  # noqa: E731
    on = [{"accountId": OWN, "status": "Active"}]
    got = run(list_enrollment_statuses=on, list_recommendations=[mine, {**mine, "accountId": "9" * 12}])
    assert len(got) == 1 and got[0].monthly == 70.08 and "Needs a restart" in got[0].detail
    assert "It is off" in run(list_enrollment_statuses=[])[0].detail
    with pytest.raises(Failed):  # a missing permission is shown as one, and not as "it is off"
        run(list_enrollment_statuses=Failed("AccessDenied", "The role may not do this."))


def test_fix(desk, monkeypatch):
    closed_role(monkeypatch)
    ec2, ddb = boto3.client("ec2"), boto3.client("dynamodb")
    ddb.create_table(TableName="orders", KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}], AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}], BillingMode="PAY_PER_REQUEST")
    tid = connect(desk)
    scan(desk, tid)
    boss, store = desk.boss, desk.store
    f = store.one("SELECT * FROM findings WHERE check_id='ebs-default' AND state='open'")
    what = {"kind": "finding", "id": f["id"]}
    assert boss.get("/internal/checks/ebs-default").json()["fixable"]
    assert boss.get(f"/internal/fixes/where?kind=finding&id={f['id']}").json()["on"] is False
    assert boss.post("/internal/fixes/preview", json=what).status_code == 409  # off until an admin turns it on
    assert boss.put(f"/internal/platforms/{tid}/fixing", json={"account": "9" * 12, "on": True}).status_code == 404
    r = boss.put(f"/internal/platforms/{tid}/fixing", json={"account": OWN, "on": True})
    assert r.status_code == 200, r.text
    plan = boss.post("/internal/fixes/preview", json=what).json()
    assert plan["call"] == {"service": "ec2", "operation": "EnableEbsEncryptionByDefault", "region": "us-east-1", "parameters": {}} and not plan["done"]
    assert not ec2.get_ebs_encryption_by_default()["EbsEncryptionByDefault"]  # looking changes nothing
    assert boss.post("/internal/fixes/run", json={**what, "seal": "x"}).status_code == 409  # only what was shown
    assert not ec2.get_ebs_encryption_by_default()["EbsEncryptionByDefault"]
    r = boss.post("/internal/fixes/run", json={**what, "seal": plan["seal"]})
    assert r.status_code == 200 and r.json()["seen"], r.text
    assert ec2.get_ebs_encryption_by_default()["EbsEncryptionByDefault"]
    assert store.one("SELECT state FROM findings WHERE id=?", f["id"])["state"] == "fixed"
    assert boss.post("/internal/fixes/run", json={**what, "seal": plan["seal"]}).status_code == 404
    run = boss.get("/internal/fixes").json()[0]
    assert run["status"] == "done" and run["actor"] and run["call"]["operation"] == "EnableEbsEncryptionByDefault"
    assert {"Fixes turned on", "Fix started", "Fix done"} <= {a["action"] for a in store.all("SELECT action FROM audit")}
    # a check without an automatic fix
    other = store.one("SELECT * FROM findings WHERE state='open' AND check_id NOT IN (%s)" % ",".join("?" * len(fixes.ALL)), *fixes.ALL)
    assert boss.post("/internal/fixes/preview", json={"kind": "finding", "id": other["id"]}).status_code == 400
    # and off again
    boss.put(f"/internal/platforms/{tid}/fixing", json={"account": OWN, "on": False})
    t = store.one("SELECT * FROM findings WHERE check_id='dynamodb-deletion' AND state='open'") or store.one("SELECT * FROM findings WHERE check_id='dynamodb-recovery' AND state='open'")
    assert boss.post("/internal/fixes/preview", json={"kind": "finding", "id": t["id"]}).status_code == 409


def test_who_may_fix(desk, monkeypatch):
    closed_role(monkeypatch)
    org, ann = desk.customer("Acme")
    tid = connect(desk, org)
    scan(desk, tid)
    f = desk.store.one("SELECT id FROM findings WHERE org_id=? AND check_id='ebs-default'", org)["id"]
    what, turn = {"kind": "finding", "id": f}, {"account": OWN, "on": True}
    assert ann.put(f"/internal/platforms/{tid}/fixing", json=turn).status_code == 403  # the service has not allowed it to customers
    assert ann.get("/internal/session").json()["org"]["fixes"] is False
    from scanfabric import plans
    settings = desk.boss.get("/internal/operator/settings").json()
    assert settings["fixes"] is False
    assert desk.boss.put("/internal/operator/settings", json={**settings, "fixes": True}).status_code == 200 and plans.settings(desk.store)["fixes"]
    assert ann.put(f"/internal/platforms/{tid}/fixing", json=turn).status_code == 400  # the service's own account
    desk.store.run("INSERT INTO fixing(target_id, account, org_id, actor, at) VALUES (?,?,?,'ann',1)", tid, OWN, org)
    # another organisation gets nowhere, not even the one that runs the service
    assert desk.boss.post("/internal/fixes/preview", json=what).status_code == 404
    assert desk.boss.put(f"/internal/platforms/{tid}/fixing", json=turn).status_code == 404
    assert desk.boss.get("/internal/savings").json()["n"] == 0 and desk.boss.get("/internal/fixes").json() == []
    # and nor do people who are not admins
    desk.store.run("UPDATE users SET role='maintainer' WHERE org_id=?", org)
    assert ann.post("/internal/fixes/preview", json=what).status_code == 403
    assert ann.post("/internal/fixes/run", json={**what, "seal": "x"}).status_code == 403
    assert ann.put(f"/internal/platforms/{tid}/fixing", json={**turn, "on": False}).status_code == 403


def session(which):
    ses = fixes._session(aws._session(), OWN, "org-1", fixes.ALL[which])
    return lambda service: aws._client(ses, service, "us-east-1")


def test_a_fix_can_only_do_one_thing(cloud):  # noqa: F811
    client = session("ebs-default")
    client("ec2").describe_volumes()
    client("ec2").enable_ebs_encryption_by_default()
    for call in (lambda: client("ec2").disable_ebs_encryption_by_default(), lambda: client("s3").create_bucket(Bucket="b"), lambda: client("iam").create_user(UserName="x")):
        with pytest.raises(Failed):
            call()


def test_every_fix(cloud):  # noqa: F811
    s3, kms, ddb, ecr, ec2 = (boto3.client(x) for x in ("s3", "kms", "dynamodb", "ecr", "ec2"))
    s3.create_bucket(Bucket="quiet"); s3.create_bucket(Bucket="site"); s3.create_bucket(Bucket="open")
    s3.put_bucket_website(Bucket="site", WebsiteConfiguration={"IndexDocument": {"Suffix": "i.html"}})
    s3.put_bucket_acl(Bucket="open", ACL="public-read")
    k = kms.create_key()["KeyMetadata"]["Arn"]
    ddb.create_table(TableName="t", KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}], AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}], BillingMode="PAY_PER_REQUEST")
    ecr.create_repository(repositoryName="app")
    v = ec2.create_volume(AvailabilityZone="us-east-1a", Size=400, VolumeType="gp2")["VolumeId"]
    vpc = ec2.describe_vpcs()["Vpcs"][0]["VpcId"]
    nets = [n["SubnetId"] for n in ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["Subnets"]][:2]
    lb = boto3.client("elbv2").create_load_balancer(Name="lb", Subnets=nets)["LoadBalancers"][0]["LoadBalancerArn"]
    about = {"s3-bucket-block": {"name": "quiet"}, "kms-rotation": {"resource": k}, "dynamodb-recovery": {"name": "t"}, "dynamodb-deletion": {"name": "t"}, "elb-deletion": {"resource": lb}, "ecr-scan": {"name": "app"}, "disk-gp2": {"resource": v}, "ebs-default": {}}
    for which, row in about.items():
        f = fixes.ALL[which]
        c = session(which)(f.service)
        plan = f.look(c, row)
        assert plan and plan.before and plan.after, which
        assert c.meta.method_to_api_mapping[plan.operation] == f.operation, which  # else the guard would refuse it
        getattr(c, plan.operation)(**plan.params)
        assert f.look(c, row) is None, which
    assert set(fixes.ALL) - set(about) == {"ebs-block-public"}  # moto does not simulate this one
    for name in ("site", "open"):
        with pytest.raises(fixes.Problem):
            fixes.ALL["s3-bucket-block"].look(session("s3-bucket-block")("s3"), {"name": name})


def test_role_for_fixes(desk):
    class Loader(yaml.SafeLoader):
        pass
    Loader.add_multi_constructor("!", lambda loader, tag, node: node.value)
    r = desk.boss.get("/internal/aws-role.yaml?whole=true")
    assert 'filename="scan-organisation.yaml"' in r.headers["content-disposition"]
    roles = yaml.load(r.text, Loader)["Resources"]
    role = roles["FixRole"]["Properties"]
    assert role["RoleName"] == fixes.ROLE and "ManagedPolicyArns" not in role
    allowed = role["Policies"][0]["PolicyDocument"]["Statement"][0]["Action"]
    assert allowed == sorted({*fixes.ACTIONS, *tagging.ACTIONS}) and not [a for a in allowed if "*" in a or a.startswith(("iam:", "sts:")) or "Delete" in a]
    assert role["AssumeRolePolicyDocument"] == roles["Role"]["Properties"]["AssumeRolePolicyDocument"]
    reads = roles["Role"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Action"]
    assert not set(reads) & ({a for f in fixes.ALL.values() for a in f.allow} | {a for a in tagging.ACTIONS if "Get" not in a})  # the role for scans still changes nothing


def test_options_fit_the_setup():
    server = {"InstanceId": "i-1", "InstanceType": "m4.large", "State": {"Name": "running"}, "LaunchTime": dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)}
    kinds = [{"InstanceType": x} for x in ("m4.large", "m5.large", "m5.xlarge", "t3.small", "t3.nano")]
    run = lambda which, **a: list(savings.ALL[which].run(Place(describe_instance_type_offerings=kinds, **a)))  # noqa: E731
    assert [o.split(",")[0] for o in run("server-old", instances=[server])[0].options] == ["Change it to m5.large"]  # m5a is not offered there
    quiet = {"Datapoints": [{"Maximum": 1.0}] * 14}
    idle = lambda kind: " ".join(run("server-idle", instances=[{**server, "InstanceType": kind}], get_metric_statistics=quiet)[0].options)  # noqa: E731
    assert "m5.large" in idle("m5.xlarge") and "t3.nano" in idle("t3.small") and "Change it to" not in idle("m5.large")
    loose = lambda kind: run("disk-unattached", describe_volumes=[{"VolumeId": "v", "State": "available", "VolumeType": kind, "Size": 100}])[0].options  # noqa: E731
    assert [("$3.00" in loose("gp3")[0]), "$8.00" in loose("gp3")[1], len(loose("sc1"))] == [True, True, 1]  # a snapshot of a cold disk saves nothing


def test_a_failed_fix_is_recorded(desk, monkeypatch):
    closed_role(monkeypatch)
    tid = connect(desk)
    scan(desk, tid)
    desk.boss.put(f"/internal/platforms/{tid}/fixing", json={"account": OWN, "on": True})
    f = desk.store.one("SELECT id FROM findings WHERE check_id='ebs-default'")["id"]
    seal = desk.boss.post("/internal/fixes/preview", json={"kind": "finding", "id": f}).json()["seal"]
    real = aws._client

    def refuse(ses, service, region):
        c = real(ses, service, region)
        if service == "ec2":
            def no(**_):
                raise ClientError({"Error": {"Code": "AccessDenied", "Message": "A policy of the organisation forbids it."}}, "EnableEbsEncryptionByDefault")
            c.enable_ebs_encryption_by_default = no
        return c
    monkeypatch.setattr(aws, "_client", refuse)
    r = desk.boss.post("/internal/fixes/run", json={"kind": "finding", "id": f, "seal": seal})
    assert r.status_code == 400 and "forbids it" in r.text
    assert desk.boss.get("/internal/fixes").json()[0]["status"] == "failed"
    assert desk.store.one("SELECT state FROM findings WHERE id=?", f)["state"] == "open"
