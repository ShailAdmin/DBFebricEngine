"""AWS, against the simulation in moto."""

import re
import json

import pytest

pytest.importorskip("moto")
import boto3
import yaml
from botocore.exceptions import ClientError
from moto import mock_aws
from scanlab import ScanLab

from scanfabric import aws
from scanfabric import engine as engine_module
from scanfabric.checks import of
from scanfabric.checks.policy import full_admin, public
from scanfabric.providers import Failed, Problem


@pytest.fixture
def cloud(monkeypatch):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        yield


def test_organisation(cloud, tmp_path):
    ec2, s3, iam = boto3.client("ec2"), boto3.client("s3"), boto3.client("iam")
    org = boto3.client("organizations")
    org.create_organization(FeatureSet="ALL")
    other = org.create_account(AccountName="Payments", Email="a@example.com")["CreateAccountStatus"]["AccountId"]
    s3.create_bucket(Bucket="open-bucket")
    s3.put_bucket_policy(Bucket="open-bucket", Policy=json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::open-bucket/*"}]}))
    group = ec2.create_security_group(GroupName="ssh", Description="d", VpcId=ec2.describe_vpcs()["Vpcs"][0]["VpcId"])["GroupId"]
    everybody = [{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]
    ec2.authorize_security_group_ingress(GroupId=group, IpPermissions=everybody)
    iam.create_user(UserName="bob")
    iam.create_login_profile(UserName="bob", Password="x" * 12)
    policy = iam.create_policy(PolicyName="all", PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}))["Policy"]["Arn"]
    iam.attach_user_policy(UserName="bob", PolicyArn=policy)

    lab = ScanLab(tmp_path)
    config, secrets = aws.clean({"auth": "server", "whole": True, "regions": "us-east-1"}, {}, True)
    tid = lab.target("aws", config, secrets)
    s = lab.scan(tid)
    assert s["status"] == "done" and s["total"] == s["done"] == 2, s["error"]
    found = lab.found(tid)
    assert found["user-mfa"] == {"bob"} and found["s3-public"] == {"open-bucket"} and found["sg-admin-ipv4"] and found["admin-policy"] == {"all"}
    assert {r["account"] for r in lab.store.all("SELECT DISTINCT account FROM results")} == {"123456789012", other}
    assert {r["check_id"] for r in lab.store.all("SELECT DISTINCT check_id FROM results")} >= {c.id for c in of("aws")} - {"x"}
    # Checks that could not be carried out are the ones that moto does not simulate, never a mistake of ours.
    ours = {(c, e) for c, e in lab.errors(tid) if "stopped with an error" in e and "NotImplementedError" not in e}
    assert not ours

    ec2.revoke_security_group_ingress(GroupId=group, IpPermissions=everybody)
    s3.delete_bucket_policy(Bucket="open-bucket")
    lab.scan(tid)
    assert "s3-public" not in lab.found(tid) and {"s3-public", "sg-admin-ipv4"} <= set(lab.found(tid, "fixed"))


def test_organisation_template(cloud):
    """One stack for the whole organisation, and a stack for one account can become it without losing its role."""
    class Lax(yaml.SafeLoader):
        pass
    Lax.add_multi_constructor("!", lambda loader, tag, node: node.value)
    me = "arn:aws:iam::111122223333:role/scan", "ext-1", ["ec2:ModifyVolume"]
    text, alone = aws.template(*me, True), aws.template(*me)
    outer, one = yaml.load(text, Lax), yaml.load(alone, Lax)
    assert list(outer["Resources"]) == ["Role", "FixRole", "Members"] and "OrganizationRoot" in outer["Parameters"] and "OrganizationRoot" not in one["Parameters"]
    assert {k: outer["Resources"][k] for k in one["Resources"]} == one["Resources"]
    members = outer["Resources"]["Members"]["Properties"]
    assert members["TemplateBody"].strip() == alone.strip() and members["AutoDeployment"]["Enabled"] and members["PermissionModel"] == "SERVICE_MANAGED"
    assert {p["ParameterKey"] for p in members["Parameters"]} == set(one["Parameters"]) and len(text) < 51200
    assert one["Parameters"]["AllowFixes"]["Default"] == "No" and one["Resources"]["FixRole"]["Condition"] == "Fixes" and "Condition" not in one["Resources"]["Role"]
    allowed = re.compile(yaml.load(alone, Lax)["Parameters"]["TrustedPrincipal"]["AllowedPattern"])
    assert allowed.match("arn:aws:iam::111122223333:role/path/scan") and allowed.match("arn:aws:iam::111122223333:user/scan")
    assert not any(allowed.match(x) for x in ("*", "", '{ "Version": "2012-10-17", "Statement": [] }', "arn:aws:iam::*:role/ScanFabricReadOnly", "arn:aws:iam::111122223333:root"))
    cf, iam = boto3.client("cloudformation"), boto3.client("iam")
    cf.create_stack(StackName="s", TemplateBody=alone, Capabilities=["CAPABILITY_NAMED_IAM"])
    assert [r["RoleName"] for r in iam.list_roles()["Roles"] if r["RoleName"].startswith("ScanFabric")] == [aws.ROLE]  # fixes are off
    cf.create_stack(StackName="t", TemplateBody=alone.replace(aws.ROLE, "Other"), Parameters=[{"ParameterKey": "AllowFixes", "ParameterValue": "Yes"}], Capabilities=["CAPABILITY_NAMED_IAM"])
    assert iam.get_role(RoleName="ScanFabricFix")
    trust = boto3.client("iam").get_role(RoleName=aws.ROLE)["Role"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert trust["Principal"]["AWS"].endswith(":role/scan") and trust["Condition"]["StringEquals"]["sts:ExternalId"] == "ext-1"


def test_one_account_that_manages_an_organisation(cloud):
    config, secrets = aws.clean({"auth": "server", "whole": False}, {}, True)
    assert not aws.test(config, secrets, "x", True)["manages"]
    boto3.client("organizations").create_organization(FeatureSet="ALL")
    assert aws.test(config, secrets, "x", True)["manages"]


def test_accounts_of_an_organisation(cloud, monkeypatch):
    org = boto3.client("organizations")
    org.create_organization(FeatureSet="ALL")
    ids = {n: org.create_account(AccountName=n, Email="a@example.com")["CreateAccountStatus"]["AccountId"] for n in ("Payments", "Data", "Old")}
    real = aws.who

    def who(session):  # moto lets everybody into every role, so one account is closed here
        me = real(session)
        if me["Account"] == ids["Data"]:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "AssumeRole")
        return me
    monkeypatch.setattr(aws, "who", who)
    config, secrets = aws.clean({"auth": "server", "whole": True, "leave_out": ids["Old"]}, {}, True)
    got = aws.test(config, secrets, "ext-1", [], True)
    assert {a["id"] for a in got["accounts"]} == {"123456789012", ids["Payments"], ids["Data"]}
    assert [a["name"] for a in got["unreachable"]] == ["Data"] and "missing in this account" in got["unreachable"][0]["why"] and [a["name"] for a in got["left_out"]] == ["Old"]


def test_nothing_to_scan_is_explained(cloud, monkeypatch, tmp_path):
    boto3.client("organizations").create_organization(FeatureSet="ALL")
    config, secrets = aws.clean({"auth": "server", "whole": True, "leave_out": "123456789012"}, {}, True)
    with pytest.raises(Problem, match="The only account is left out"):
        aws.test(config, secrets, "x", True)
    lab = ScanLab(tmp_path)  # a platform that was saved like this before
    s = lab.scan(lab.target("aws", config, secrets))
    assert s["status"] == "failed" and "nothing to scan" in s["error"]

    def listed(*accounts):
        class Client:
            def get_paginator(self, _):
                return self

            def paginate(self):
                return [{"Accounts": []}, {"Accounts": [{"Id": str(i) * 12, "Name": f"n{i}", **a} for i, a in enumerate(accounts)]}]
        monkeypatch.setattr(aws, "_client", lambda *_: Client())
        return [a["name"] for a in aws.members(None, "0" * 12, {"leave_out": ""})]
    assert listed({"State": "ACTIVE", "Status": "ACTIVE"}, {"Status": "ACTIVE"}, {}, {"State": "CLOSED"}, {"Status": "SUSPENDED"}) == ["n0", "n1", "n2"]
    with pytest.raises(Problem, match="only 1 that are closed"):
        listed({"State": "PENDING_ACTIVATION"})


def test_scan_that_reads_nothing_is_no_success(cloud, monkeypatch, tmp_path):
    org = boto3.client("organizations")
    org.create_organization(FeatureSet="ALL")
    other = org.create_account(AccountName="Shared", Email="a@example.com")["CreateAccountStatus"]["AccountId"]
    config, secrets = aws.clean({"auth": "server", "whole": True, "regions": "us-east-1"}, {}, True)
    lab = ScanLab(tmp_path)
    tid = lab.target("aws", config, secrets)
    real = engine_module.examine
    refuse = lambda place, kind: {"mfa": (0, [], "The role may not call iam:ListUsers."), "s3-public": (0, [], "The role may not call iam:ListUsers.")}
    monkeypatch.setattr(engine_module, "examine", lambda place, kind: refuse(place, kind) if place.account == other else real(place, kind))
    s = lab.scan(tid)  # one of two accounts says nothing
    assert s["status"] == "done" and [n["name"] for n in json.loads(s["notes"])] == ["Shared"] and "iam:ListUsers" in s["notes"]
    monkeypatch.setattr(engine_module, "examine", refuse)
    s = lab.scan(tid)
    assert s["status"] == "failed" and "Nothing could be read here" in s["error"]
    config["regions"] = "xx-nowhere-1"
    s = lab.scan(lab.target("aws", config, secrets))
    assert s["status"] == "failed" and "xx-nowhere-1" in s["error"]


def test_why_a_member_account_is_closed():
    def said(text, code="AccessDenied"):
        return aws.refused(ClientError({"Error": {"Code": code, "Message": text}}, "AssumeRole"), aws.ROLE)
    assert "may not call sts:AssumeRole" in said("User: x is not authorized to perform: sts:AssumeRole on resource: y because no identity-based policy allows the sts:AssumeRole action")
    assert "missing in this account" in said("User: x is not authorized to perform: sts:AssumeRole on resource: y")
    assert "policy of the organisation" in said("not authorized with an explicit deny in a service control policy")


def test_root_is_filled_in(cloud):
    boto3.client("organizations").create_organization(FeatureSet="ALL")
    config, secrets = aws.clean({"auth": "server", "whole": True}, {}, True)
    at = aws.root(config, secrets, "x")
    assert at.startswith("r-") and f'Default: "{at}"' in aws.template("arn:aws:iam::111122223333:role/scan", "ext-1", [], True, at)
    assert "@@" not in aws.template("arn:aws:iam::111122223333:role/scan", "ext-1", [], True)


def test_nothing_is_changed(cloud):
    session = aws._session()
    with pytest.raises(Failed):
        session.client("s3").create_bucket(Bucket="b")
    with pytest.raises(Failed):
        session.client("iam").delete_user(UserName="bob")


def test_what_customers_may_enter(cloud):
    role = {"auth": "role", "account_id": "1234-5678-9012"}
    assert aws.clean(role, {}, False)[0]["role"] == aws.ROLE
    for config in ({"auth": "server"}, {"auth": "role", "account_id": "12"}, role | {"role": "arn:aws:iam::1:role/x"}, role | {"regions": "x"}):
        with pytest.raises(Problem):
            aws.clean(config, {}, False)
    with pytest.raises(Problem, match="belongs to the service"):
        aws.test(aws.clean(role, {}, False)[0], {}, "sf-x", False)
    # moto lets everybody assume every role, as a role without the external ID would
    with pytest.raises(Problem, match="without the external ID"):
        aws.test(aws.clean(role | {"account_id": "999999999999"}, {}, False)[0], {}, "sf-x", False)


@pytest.mark.parametrize("statement, wide", [
    ({"Effect": "Allow", "Principal": "*", "Action": "s3:*", "Resource": "*"}, True), ({"Effect": "Allow", "Principal": {"AWS": ["*"]}, "Action": "s3:*", "Resource": "*"}, True),
    ({"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::1:root"}, "Action": "s3:*", "Resource": "*"}, False), ({"Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": "*"}, False),
    ({"Effect": "Allow", "Principal": "*", "Action": "s3:*", "Resource": "*", "Condition": {"StringEquals": {"aws:PrincipalOrgID": "o-1"}}}, False),
    ({"Effect": "Allow", "Principal": "*", "Action": "s3:*", "Resource": "*", "Condition": {"Bool": {"aws:SecureTransport": "true"}}}, True)])
def test_public_policies(statement, wide):
    assert bool(public({"Statement": statement})) is wide


def test_full_admin():
    assert full_admin({"Statement": {"Effect": "Allow", "Action": ["*"], "Resource": "*"}})
    assert not full_admin({"Statement": [{"Effect": "Allow", "Action": "s3:*", "Resource": "*"}]})
