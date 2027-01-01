"""The applications that run in the cloud accounts, and can be reached over the web.

Listing them only asks the cloud, and sends nothing to the applications. When somebody presses Check, an application
becomes a web application like any other, with the same checks from outside. Nobody has to prove that it is theirs with a
DNS record, because the cloud account says so. That is asked again before every check: an address that was given back can
belong to somebody else a minute later."""

from __future__ import annotations

import ipaddress
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

from . import inventory, providers, web
from .providers import Failed, Problem
from .usage import stamp

log = logging.getLogger("scanfabric")
WEB = (80, 443, 3000, 5000, 8000, 8008, 8080, 8081, 8088, 8090, 8100, 8443, 8888, 9000, 9090)
NOT_WEB = {20, 21, 22, 23, 25, 53, 110, 111, 135, 139, 143, 389, 445, 465, 587, 636, 993, 995, 1433, 1434, 1521, 2049, 2375, 2376, 2379, 2380, 3306, 3389, 5432, 5671, 5672, 5900, 5985, 5986, 6379, 6443, 9042, 9092, 9200, 9300, 11211, 27017, 50000}
SAFE = (443, 8443)


@dataclass(frozen=True)
class App:
    kind: str
    rid: str
    name: str
    url: str
    wide: bool = True           # reachable for everybody, or only for chosen addresses
    note: str = ""
    names: tuple[str, ...] = ()  # of its certificate. One of them may be the name that visitors use
    since: float | None = None
    since_note: str = "Created"  # or Running since, which the cloud only says of servers


def address(host: str, port: int, safe: bool | None = None) -> str:
    safe = port in SAFE if safe is None else safe
    return f"{'https' if safe else 'http'}://{host}{'' if port == (443 if safe else 80) else f':{port}'}/"


def main_ports(ports: set[int]) -> set[int]:
    """80 beside 443 is the same site, and the checks for 443 look at 80 too."""
    return ports - {80} if 443 in ports else ports


# ---- AWS ---------------------------------------------------------------------------------
def balancers(p) -> Iterator[App]:
    certificates = None
    for b in p.all("elbv2", "describe_load_balancers", "LoadBalancers"):
        if b.get("Scheme") != "internet-facing" or b["Type"] not in ("application", "network") or (b.get("State") or {}).get("Code") == "failed":
            continue
        ports: dict[int, dict] = {}
        for x in p.all("elbv2", "describe_listeners", "Listeners", LoadBalancerArn=b["LoadBalancerArn"]):
            if x["Protocol"] in ("HTTP", "HTTPS", "TLS") or x["Protocol"] == "TCP" and x["Port"] in WEB:
                ports[x["Port"]] = x
        for port in sorted(main_ports(set(ports))):
            x, names = ports[port], ()
            if x.get("Certificates"):
                if certificates is None:
                    try:
                        certificates = {c["CertificateArn"]: (c["DomainName"], *(c.get("SubjectAlternativeNameSummaries") or ())) for c in p.all("acm", "list_certificates", "CertificateSummaryList", Includes=inventory.KEY_TYPES)}
                    except Failed:  # then the address of the load balancer has to do
                        certificates = {}
                names = certificates.get(x["Certificates"][0]["CertificateArn"], ())
            yield App("Load balancer", b["LoadBalancerArn"], b["LoadBalancerName"], address(b["DNSName"].lower(), port, x["Protocol"] in ("HTTPS", "TLS") or port in SAFE), names=tuple(dict.fromkeys(n.lower() for n in names if "*" not in n)), since=stamp(b.get("CreatedTime")))


def servers(p) -> Iterator[App]:
    groups = {g["GroupId"]: g for g in p.all("ec2", "describe_security_groups", "SecurityGroups")}
    for i in p.instances():
        if i["State"]["Name"] != "running" or not i.get("PublicIpAddress"):
            continue
        everybody, some = set(), set()
        for g in {g["GroupId"] for g in i.get("SecurityGroups") or []}:
            for r in groups.get(g, {}).get("IpPermissions") or []:
                if r["IpProtocol"] not in ("-1", "tcp", "6"):
                    continue
                low, high = (0, 65535) if r["IpProtocol"] == "-1" or r.get("FromPort", -1) < 0 else (r["FromPort"], r["ToPort"])
                ports = {low} if low == high and low not in NOT_WEB else {n for n in WEB if low <= n <= high}
                sources = [x["CidrIp"] for x in r.get("IpRanges") or []] + [x["CidrIpv6"] for x in r.get("Ipv6Ranges") or []]
                if {"0.0.0.0/0", "::/0"} & set(sources):
                    everybody |= ports
                elif any(ipaddress.ip_network(c, strict=False).is_global for c in sources):
                    some |= ports
        name = next((t["Value"] for t in i.get("Tags") or [] if t["Key"] == "Name" and t["Value"]), i["InstanceId"])
        for port in sorted(main_ports(everybody | some)):
            yield App("Server", f"arn:aws:ec2:{p.region}:{p.account}:instance/{i['InstanceId']}", name if port in (80, 443) else f"{name}:{port}", address(i.get("PublicDnsName") or i["PublicIpAddress"], port), port in everybody, f"Port {port} is open in the security group", since=stamp(i.get("LaunchTime")), since_note="Running since")


def gateways(p) -> Iterator[App]:
    for a in p.all("apigateway", "get_rest_apis", "items"):
        if a.get("disableExecuteApiEndpoint") or "PRIVATE" in (a.get("endpointConfiguration") or {}).get("types", []):
            continue
        for s in p.get("apigateway", "get_stages", restApiId=a["id"]).get("item") or []:
            yield App("API", f"arn:aws:apigateway:{p.region}::/restapis/{a['id']}", f"{a['name']}/{s['stageName']}", f"https://{a['id']}.execute-api.{p.region}.amazonaws.com/{s['stageName']}/", since=stamp(s.get("createdDate") or a.get("createdDate")))
    for a in p.all("apigatewayv2", "get_apis", "Items"):
        if a["ProtocolType"] == "HTTP" and not a.get("DisableExecuteApiEndpoint"):
            yield App("API", f"arn:aws:apigateway:{p.region}::/apis/{a['ApiId']}", a["Name"], a["ApiEndpoint"].rstrip("/") + "/", since=stamp(a.get("CreatedDate")))


def functions(p) -> Iterator[App]:
    for f in p.all("lambda", "list_functions", "Functions"):
        for u in p.all("lambda", "list_function_url_configs", "FunctionUrlConfigs", FunctionName=f["FunctionName"]):
            yield App("Function", f["FunctionArn"], f["FunctionName"], u["FunctionUrl"], u["AuthType"] == "NONE", "" if u["AuthType"] == "NONE" else "Callers have to sign in with IAM", since=stamp(u.get("CreationTime")))


def runners(p) -> Iterator[App]:
    for s in p.all("apprunner", "list_services", "ServiceSummaryList"):
        if s["Status"] == "RUNNING" and s.get("ServiceUrl"):
            yield App("App Runner", s["ServiceArn"], s["ServiceName"], f"https://{s['ServiceUrl']}/", since=stamp(s.get("CreatedAt")))


def sites(p) -> Iterator[App]:
    for d in p.whole.distributions() if p.region == "us-east-1" else ():
        if d.get("Enabled"):  # CloudFront only takes a name of your own with a certificate for it, so the name is proven
            name = next((n for n in (d.get("Aliases") or {}).get("Items") or [] if "*" not in n), d["DomainName"])
            yield App("CloudFront", d["ARN"], name, f"https://{name}/")


# ---- Azure and Google Cloud ------------------------------------------------------------------
def made_in_azure(p) -> dict[str, float | None]:
    """The same question as in the inventory, so it is asked once."""
    try:
        return {r["id"].lower(): stamp(r.get("createdTime")) for r in p.pages(f"https://management.azure.com/subscriptions/{p.account}/resources?$expand=createdTime&api-version=2021-04-01", "value", lambda got, _: got.get("nextLink"))}
    except Failed:  # a date is not worth losing the list of applications
        return {}


def web_apps(p) -> Iterator[App]:
    for s in p.list("Microsoft.Web/sites", "2023-12-01"):
        at = s["properties"]
        if at.get("state", "Running") == "Running" and at.get("defaultHostName"):
            yield App("Function app" if "functionapp" in (s.get("kind") or "") else "Web app", s["id"], s["name"], f"https://{at['defaultHostName'].lower()}/", at.get("publicNetworkAccess") != "Disabled", since=made_in_azure(p).get(s["id"].lower()))


def container_apps(p) -> Iterator[App]:
    for s in p.list("Microsoft.App/containerApps", "2024-03-01"):
        door = (s["properties"].get("configuration") or {}).get("ingress") or {}
        if door.get("external") and door.get("fqdn"):
            yield App("Container app", s["id"], s["name"], f"https://{door['fqdn'].lower()}/", not door.get("ipSecurityRestrictions"), since=made_in_azure(p).get(s["id"].lower()))


def cloud_run(p) -> Iterator[App]:
    for s in p.ask(f"https://run.googleapis.com/apis/serving.knative.dev/v1/namespaces/{p.account}/services").get("items") or []:
        url, door = (s.get("status") or {}).get("url"), (s["metadata"].get("annotations") or {}).get("run.googleapis.com/ingress", "all")
        if url and door == "all":
            yield App("Cloud Run", f"//run.googleapis.com/projects/{p.account}/services/{s['metadata']['name']}", s["metadata"]["name"], url.rstrip("/") + "/", since=stamp(s["metadata"].get("creationTimestamp")))


def app_engine(p) -> Iterator[App]:
    try:
        a = p.ask(f"https://appengine.googleapis.com/v1/apps/{p.account}")
    except Failed as exc:
        if exc.code == "404":  # the project has no App Engine application
            return
        raise
    if a.get("servingStatus") == "SERVING" and a.get("defaultHostname"):
        yield App("App Engine", f"//appengine.googleapis.com/apps/{p.account}", a["defaultHostname"], f"https://{a['defaultHostname']}/")


LISTS: dict[str, tuple[str, dict[str, Callable[[Any], Iterator[App]]]]] = {
    "aws": ("region", {"Load balancer": balancers, "Server": servers, "API": gateways, "Function": functions, "App Runner": runners, "CloudFront": sites}),
    "azure": ("account", {"Web app": web_apps, "Function app": web_apps, "Container app": container_apps}),
    "gcp": ("account", {"Cloud Run": cloud_run, "App Engine": app_engine}),
}


def examine(place, kind: str) -> tuple[list[App], dict[str, str]] | None:
    scope, lists = LISTS.get(kind, ("", {}))
    if scope not in place.scopes or kind == "gcp" and place.account.startswith("organizations/"):
        return None
    out, errors, done = [], {}, set()
    for what, ask in lists.items():
        if ask in done:
            continue
        done.add(ask)
        same = [w for w, other in lists.items() if other is ask]  # one answer can hold two kinds
        try:
            out += ask(place)
        except Failed as exc:
            if exc.code != "NotOffered":
                errors |= dict.fromkeys(same, str(exc))
        except Exception as exc:
            log.exception("listing applications (%s) broke in %s", what, place.region)
            errors |= dict.fromkeys(same, f"This stopped with an error ({type(exc).__name__}). Please report it.")
    return out, errors


def save(store, sid: int, target: dict, account: str, name: str, results: dict[str, tuple[list[App], dict[str, str]] | None]) -> None:
    now, tid, org = time.time(), target["id"], target["org_id"]
    with store.together():
        db = store.db
        old = {(r["rid"], r["url"]): r for r in db.execute("SELECT * FROM applications WHERE target_id=? AND account=?", (tid, account))}
        db.execute("DELETE FROM application_errors WHERE target_id=? AND account=?", (tid, account))
        for region, got in results.items():
            for kind, error in (got[1] if got else {}).items():  # what was there before stays, because nobody looked
                db.execute("INSERT INTO application_errors(org_id, target_id, account, region, kind, error) VALUES (?,?,?,?,?,?)", (org, tid, account, region, kind, error))
                db.execute("UPDATE applications SET scan_id=? WHERE target_id=? AND account=? AND region=? AND kind=?", (sid, tid, account, region, kind))
            for a in got[0] if got else ():
                was = old.get((a.rid, a.url))
                db.execute("INSERT OR REPLACE INTO applications(id, org_id, target_id, cloud, account, account_name, region, kind, rid, name, url, wide, note, names, first_seen, scan_id, web_id, since, since_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (was and was["id"], org, tid, target["kind"], account, name, region, a.kind, a.rid, a.name[:300], a.url, int(a.wide), a.note, json.dumps(a.names), was["first_seen"] if was else now, sid, was and was["web_id"], a.since, a.since_note))
        db.execute("DELETE FROM applications WHERE target_id=? AND account=? AND scan_id<>?", (tid, account, sid))


# ---- checking one ------------------------------------------------------------------------------
def as_target(a: dict) -> dict:
    """The settings of the web application that stands for this one."""
    return {"url": a["url"], "host": urlsplit(a["url"]).hostname, "app": {k: a[k] for k in ("target_id", "account", "region", "kind", "rid", "url")}}


def prove(store, org: dict, config: dict, own: bool) -> dict:
    """Ask the cloud whether the application is still there, and find the best address for it. A Problem if it is gone."""
    want = config["app"]
    t = store.one("SELECT * FROM targets WHERE id=? AND org_id=?", want["target_id"], org["id"])
    if not t:
        raise Problem("The cloud account that this application runs in is not connected any more.")
    found = providers.module(t["kind"]).places(json.loads(t["config"]), store.unseal(t["secrets"]), org["external_id"], org["plan"] == "own")
    enter = next((e for account, _, e in found if account == want["account"]), None)
    if not enter:
        raise Problem("The cloud account that this application runs in is not part of the platform any more.")
    places = enter()
    scope, lists = LISTS[t["kind"]]
    place = next((p for p in places if p.region == want["region"] and scope in p.scopes), None)
    try:
        now = [a for a in lists[want["kind"]](place) if a.rid == want["rid"] and a.url == want["url"]] if place else []
    except Failed as exc:
        raise Problem(f"The cloud could not be asked whether this application is still yours: {exc}") from None
    finally:
        for p in places:
            p.close()
    if not now:
        raise Problem("This application is not there any more, or got another address. Scan the cloud account again to update the list.")
    return {**config, **best(now[0], own)}


def best(a: App, own: bool) -> dict:
    """The name that visitors use, when it leads to the same place. And https, where the port alone does not tell."""
    u = urlsplit(a.url)
    port = u.port or (443 if u.scheme == "https" else 80)
    url, own_name = a.url, a.kind not in ("Load balancer", "Server")
    if a.names:
        here = set(web.addresses(u.hostname or "", port, own))
        for name in a.names[:10]:
            try:
                if here & set(web.addresses(name, port, own)):
                    url, own_name = address(name, port, u.scheme == "https"), True
                    break
            except Failed:
                continue
    if u.scheme == "http" and port != 80:
        try:
            web.fetch(address(u.hostname or "", port, True), own, "HEAD")
            url = address(u.hostname or "", port, True)
        except Failed:
            pass
    return {"url": url, "host": urlsplit(url).hostname, "own_name": own_name}


def rows(store, org: int, target: int | None = None, account: str = "") -> list[dict]:
    where, args = "a.org_id=?", [org]
    for column, value in (("target_id", target), ("account", account)):
        if value:
            where, args = f"{where} AND a.{column}=?", [*args, value]
    return store.all(f"SELECT a.id, a.target_id, a.cloud, a.account, a.account_name, a.region, a.kind, a.rid, a.name, a.url, a.wide, a.note, a.since, a.since_note, a.first_seen, t.id AS web_id FROM applications a LEFT JOIN targets t ON t.id=a.web_id AND t.org_id=a.org_id AND t.kind='web' WHERE {where} "
                     "ORDER BY a.account_name, a.name, a.url", *args)
