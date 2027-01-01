"""Applications that run in cloud accounts: finding them, proving whose they are, and checking them from outside."""

import http.server
import json
import threading
import time

import pytest

pytest.importorskip("moto")
import boto3
from test_scan_app import Desk  # noqa: F401
from test_scan_aws import cloud  # noqa: F401
from test_scan_clouds import GCP_KEY, SUB, Cloud
from test_scan_money import OWN, connect, desk, scan  # noqa: F401

from scanfabric import apps, azure, gcp, rest, web


@pytest.fixture
def site():
    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<title>Shop</title>")

        def log_message(self, *_):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()


def server(port, cidr="0.0.0.0/0"):
    ec2 = boto3.client("ec2")
    g = ec2.create_security_group(GroupName=f"g{port}{cidr[:3]}", Description="x")["GroupId"]
    ec2.authorize_security_group_ingress(GroupId=g, IpPermissions=[{"IpProtocol": "tcp", "FromPort": n, "ToPort": n, "IpRanges": [{"CidrIp": cidr}]} for n in (port, 22)])
    i = ec2.run_instances(ImageId="ami-12c6146b", MinCount=1, MaxCount=1, SecurityGroupIds=[g], TagSpecifications=[{"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": "shop"}]}])["Instances"][0]["InstanceId"]
    return i, ec2.describe_instances(InstanceIds=[i])["Reservations"][0]["Instances"][0]


def done(c, n=1):
    for _ in range(1200):
        got = c.get("/internal/applications").json()["apps"]
        if all(a["last"] and a["last"]["status"] not in ("queued", "running") for a in got if a["web_id"]):
            return got
        time.sleep(.05)
    raise AssertionError("the check did not finish")


def test_server(desk, site, monkeypatch):  # noqa: F811
    i, about = server(site)
    server(8080, "8.8.8.8/32")
    tid, boss = connect(desk), desk.boss
    real = web.socket.getaddrinfo
    monkeypatch.setattr(web.socket, "getaddrinfo", lambda host, *a, **kw: real("127.0.0.1", *a, **kw))
    scan(desk, tid)
    got = boss.get("/internal/applications").json()
    assert got["scanned"] and [(a["name"], a["kind"], a["wide"], a["web_id"]) for a in got["apps"]] == [(f"shop:{site}", "Server", 1, None), ("shop:8080", "Server", 0, None)], got
    assert not [e for e in got["errors"] if "stopped with an error" in e["error"]], got["errors"]
    first = got["apps"][0]
    assert str(site) in first["url"] and about["PublicDnsName"] in first["url"]
    assert boss.post("/internal/applications/check", json={"ids": [first["id"]]}).json()["started"] == 1
    a = done(boss)[0]
    assert a["last"]["status"] == "done", a["last"]
    assert a["summary"]["score"] is not None and a["summary"]["failed"]
    t = boss.get("/internal/platforms").json()
    site_ = next(p for p in t["platforms"] if p["kind"] == "web")
    assert site_["proof"] is None and t["used"]["apps"] == 1 and boss.post(f"/internal/platforms/{site_['id']}/prove").status_code == 400
    scan(desk, tid)  # the next scan of the account keeps the connection
    assert boss.get("/internal/applications").json()["apps"][0]["web_id"] == a["web_id"]
    # an address that was given back is not touched any more
    boto3.client("ec2").terminate_instances(InstanceIds=[i])
    assert boss.post("/internal/applications/check", json={"ids": [a["id"]]}).status_code == 200
    a = done(boss)[0]
    assert a["last"]["status"] == "failed" and "not there any more" in a["last"]["error"]
    boss.delete(f"/internal/platforms/{a['web_id']}")
    assert boss.get("/internal/applications").json()["apps"][0]["web_id"] is None


def test_customers_apart(desk):  # noqa: F811
    server(443)
    scan(desk, connect(desk))
    mine = desk.boss.get("/internal/applications").json()["apps"][0]["id"]
    org, ann = desk.customer("Acme")
    assert ann.get("/internal/applications").json()["apps"] == [] and ann.post("/internal/applications/check", json={"ids": [mine]}).status_code == 400
    desk.store.run("UPDATE users SET role='reader' WHERE org_id=?", org)
    assert ann.post("/internal/applications/check", json={"ids": [mine]}).status_code == 403
    # what somebody types in can never say that the cloud proved it
    assert set(web.clean({"url": "https://a.example.com", "app": {"x": 1}, "sure": True}, {}, False)[0]) == {"url", "host"}


class Fake:
    region, account, scopes = "us-east-1", OWN, ("region", "account")

    def __init__(self, **answers):
        self.answers, self.whole = answers, self

    def all(self, service, call, key="", **_):
        return self.answers.get(call, [])

    def get(self, service, call, **_):
        return self.answers.get(call, {})

    def distributions(self):
        return self.answers["sites"]


def test_aws_kinds(monkeypatch):
    lb = {"LoadBalancerArn": "lb", "LoadBalancerName": "front", "DNSName": "Front-1.elb.amazonaws.com", "Scheme": "internet-facing", "Type": "application"}
    p = Fake(describe_load_balancers=[lb, {**lb, "Scheme": "internal"}], describe_listeners=[{"Protocol": "HTTP", "Port": 80}, {"Protocol": "HTTPS", "Port": 443, "Certificates": [{"CertificateArn": "c"}]}],
             list_certificates=[{"CertificateArn": "c", "DomainName": "*.example.com", "SubjectAlternativeNameSummaries": ["old.example.com", "shop.example.com"]}])
    a, = apps.balancers(p)
    assert a.url == "https://front-1.elb.amazonaws.com/" and a.names == ("old.example.com", "shop.example.com")
    where = {"front-1.elb.amazonaws.com": ["1.1.1.1"], "shop.example.com": ["1.1.1.1"], "old.example.com": ["9.9.9.9"]}
    monkeypatch.setattr(web, "addresses", lambda host, port, inside: where[host])
    assert apps.best(a, False) == {"url": "https://shop.example.com/", "host": "shop.example.com", "own_name": True}
    where["shop.example.com"] = ["9.9.9.9"]  # a name that leads elsewhere is not scanned
    assert apps.best(a, False) == {"url": a.url, "host": "front-1.elb.amazonaws.com", "own_name": False}
    site = {"ARN": "d", "Enabled": True, "DomainName": "d1.cloudfront.net", "Aliases": {"Items": ["*.x.com", "www.x.com"]}}
    assert [x.url for x in apps.sites(Fake(sites=[site, {**site, "Enabled": False}, {**site, "Aliases": {}}]))] == ["https://www.x.com/", "https://d1.cloudfront.net/"]
    api = Fake(get_apis=[{"ApiId": "a", "Name": "orders", "ProtocolType": "HTTP", "ApiEndpoint": "https://a.execute-api.us-east-1.amazonaws.com"}, {"ApiId": "b", "Name": "off", "ProtocolType": "HTTP", "ApiEndpoint": "https://b", "DisableExecuteApiEndpoint": True}],
               get_rest_apis=[{"id": "r", "name": "old"}], get_stages={"item": [{"stageName": "prod"}]})
    assert [x.url for x in apps.gateways(api)] == ["https://r.execute-api.us-east-1.amazonaws.com/prod/", "https://a.execute-api.us-east-1.amazonaws.com/"]
    f = Fake(list_functions=[{"FunctionArn": "f", "FunctionName": "f"}], list_function_url_configs=[{"FunctionUrl": "https://x.lambda-url.us-east-1.on.aws/", "AuthType": "AWS_IAM"}])
    assert next(apps.functions(f)).wide is False


def test_azure_and_google(monkeypatch):
    routes = [(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"Web/sites", {"value": [{"id": "s", "name": "shop", "kind": "app,linux", "properties": {"state": "Running", "defaultHostName": "Shop.azurewebsites.net"}}, {"id": "o", "name": "off", "properties": {"state": "Stopped", "defaultHostName": "x"}}]}),
              (r"containerApps", {"value": [{"id": "c", "name": "api", "properties": {"configuration": {"ingress": {"external": True, "fqdn": "api.azurecontainerapps.io"}}}}, {"id": "d", "name": "in", "properties": {"configuration": {"ingress": {"external": False, "fqdn": "y"}}}}]}),
              (r"namespaces/home-project/services", {"items": [{"metadata": {"name": "run", "annotations": {}}, "status": {"url": "https://run-1.a.run.app"}}, {"metadata": {"name": "in", "annotations": {"run.googleapis.com/ingress": "internal"}}, "status": {"url": "https://z"}}]}), (r"appengine", ({"error": {"code": 404, "message": "no"}}, 404))]
    monkeypatch.setattr(rest.requests, "request", Cloud(routes))
    found, errors = apps.examine(azure.AzurePlace(azure.tokens({"tenant": SUB, "client_id": SUB}, {"client_secret": "s"}), SUB, "Main", "global", ("account",)), "azure")
    assert [x.url for x in found] == ["https://shop.azurewebsites.net/", "https://api.azurecontainerapps.io/"] and not errors
    found, errors = apps.examine(gcp.GcpPlace(gcp.tokens({"key": GCP_KEY}), "home-project", "Home", "global", ("account",)), "gcp")
    assert [x.url for x in found] == ["https://run-1.a.run.app/"] and not errors, json.dumps(errors)


def test_azure_refusal_covers_both_kinds(monkeypatch):
    monkeypatch.setattr(rest.requests, "request", Cloud([(r"oauth2", {"access_token": "t", "expires_in": 3600}), (r"Web/sites", ({"error": {"code": "AuthorizationFailed", "message": "no"}}, 403)), (r"containerApps", {"value": []})]))
    found, errors = apps.examine(azure.AzurePlace(azure.tokens({"tenant": SUB, "client_id": SUB}, {"client_secret": "s"}), SUB, "Main", "global", ("account",)), "azure")
    assert not found and set(errors) == {"Web app", "Function app"}
