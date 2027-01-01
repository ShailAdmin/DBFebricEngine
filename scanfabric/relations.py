"""When each resource was made, how large it is, and what it is connected with.

Everything comes from descriptions that the clouds give of the resources. An identifier of one resource in the description
of another is a connection, and a few kinds need a question of their own, such as which servers are behind a load balancer.
No traffic is looked at. Where only a security group says that one may reach the other, the connection says so."""

from __future__ import annotations

import logging
import re
import time
from collections import Counter, defaultdict
from dataclasses import replace
from typing import Any, Callable, Iterator, NamedTuple
from urllib.parse import quote, urlencode, urlsplit

from .providers import Failed
from .usage import ARM, stamp

log = logging.getLogger("scanfabric")
MOST = 300  # questions of one kind in one region
GB = 1024 ** 3
PLAIN, FLOW, MAY = 0, 1, 2  # belongs together; requests or data go from a to b; a may reach b, says a security group


class Link(NamedTuple):
    a: str
    b: str     # an identifier, or host:NAME until all regions are known
    what: str
    flow: int = PLAIN


class Web:
    """The connections of one place. Of two resources only one connection is kept, the one that says most."""

    def __init__(self):
        self.links: dict[frozenset, Link] = {}
        self.ends: dict[str, tuple[str, str, str]] = {}  # kind, name and region of what the inventory does not have
        self.hosts: dict[str, str] = {}
        self.errors: dict[str, str] = {}

    def add(self, a: str, b: str, what: str, flow: int = PLAIN) -> None:
        rank = {PLAIN: 0, MAY: 1, FLOW: 2}
        old = self.links.get(frozenset((a, b)))
        if a != b and (not old or rank[flow] > rank[old.flow]):
            self.links[frozenset((a, b))] = Link(a, b, what, flow)

    def part(self, name: str, go: Callable[[], None]) -> None:
        try:
            go()
        except Failed as exc:
            if exc.code != "NotOffered":
                self.errors[name] = str(exc)
        except Exception as exc:
            log.exception("connections of %s broke", name)
            self.errors[name] = f"This stopped with an error ({type(exc).__name__}). Please report it."


def strings(x: Any, skip: tuple[str, ...] = ("Tags", "TagList", "tags", "Description", "Environment")) -> Iterator[str]:
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for k, v in x.items():
            if k not in skip:
                yield from strings(v, skip)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from strings(v, skip)


def tail(rid: str) -> str:
    return rid.rsplit("/", 1)[-1].rsplit(":", 1)[-1]


# ---- AWS ------------------------------------------------------------------------------
# kind -> how its descriptions are listed (the same questions as in the inventory, so they are asked once), what identifies
# one, when it was made, and its size
Row = tuple[str, str, str, dict, str, str]
LISTS: dict[str, Row] = {
    "EBS volume": ("ec2", "describe_volumes", "Volumes", {}, "VolumeId", "CreateTime"), "EBS snapshot": ("ec2", "describe_snapshots", "Snapshots", {"OwnerIds": ["self"]}, "SnapshotId", "StartTime"),
    "EC2 image": ("ec2", "describe_images", "Images", {"Owners": ["self"]}, "ImageId", "CreationDate"), "NAT gateway": ("ec2", "describe_nat_gateways", "NatGateways", {}, "NatGatewayId", "CreateTime"),
    "VPC endpoint": ("ec2", "describe_vpc_endpoints", "VpcEndpoints", {}, "VpcEndpointId", "CreationTimestamp"), "VPC": ("ec2", "describe_vpcs", "Vpcs", {}, "VpcId", ""), "Subnet": ("ec2", "describe_subnets", "Subnets", {}, "SubnetId", ""),
    "Security group": ("ec2", "describe_security_groups", "SecurityGroups", {}, "GroupId", ""), "Load balancer": ("elbv2", "describe_load_balancers", "LoadBalancers", {}, "LoadBalancerArn", "CreatedTime"),
    "Target group": ("elbv2", "describe_target_groups", "TargetGroups", {}, "TargetGroupArn", ""), "RDS database": ("rds", "describe_db_instances", "DBInstances", {}, "DBInstanceArn", "InstanceCreateTime"),
    "RDS cluster": ("rds", "describe_db_clusters", "DBClusters", {}, "DBClusterArn", "ClusterCreateTime"), "Lambda function": ("lambda", "list_functions", "Functions", {}, "FunctionArn", ""),
    "ECR repository": ("ecr", "describe_repositories", "repositories", {}, "repositoryArn", "createdAt"), "Log group": ("logs", "describe_log_groups", "logGroups", {}, "arn", "creationTime"),
    "Secret": ("secretsmanager", "list_secrets", "SecretList", {}, "ARN", "CreatedDate"), "EFS file system": ("efs", "describe_file_systems", "FileSystems", {}, "FileSystemArn", "CreationTime"),
    "ElastiCache cluster": ("elasticache", "describe_cache_clusters", "CacheClusters", {}, "ARN", "CacheClusterCreateTime"), "Step Functions workflow": ("stepfunctions", "list_state_machines", "stateMachines", {}, "stateMachineArn", "creationDate"),
}
EC2_PATHS = {"EBS volume": "volume", "EBS snapshot": "snapshot", "EC2 image": "image", "NAT gateway": "natgateway", "VPC endpoint": "vpc-endpoint", "VPC": "vpc", "Subnet": "subnet", "Security group": "security-group"}
WORDS = {"VPC": "in the network", "Subnet": "in the subnet", "Security group": "protected by", "EBS volume": "uses the disk", "EBS snapshot": "made from", "EC2 image": "made from", "KMS key": "encrypted with", "Secret": "uses the secret",
         "Elastic IP": "uses the address", "EC2 instance": "belongs to", "Load balancer": "gets requests from", "Target group": "sends requests to", "NAT gateway": "goes out through"}


def rows(p, kind: str) -> dict[str, dict]:
    """ARN -> description"""
    service, operation, key, kw, own, _ = LISTS[kind]
    return {(f"arn:aws:ec2:{p.region}:{p.account}:{EC2_PATHS[kind]}/{x[own]}" if kind in EC2_PATHS else x[own].removesuffix(":*")): x for x in p.all(service, operation, key, **kw)}


def servers(p) -> dict[str, dict]:
    return {f"arn:aws:ec2:{p.region}:{p.account}:instance/{i['InstanceId']}": i for i in p.instances()}


def made(i: dict):
    """A server's LaunchTime is its last start. Its first network card stays from the day it was made."""
    return min((c["Attachment"]["AttachTime"] for c in i.get("NetworkInterfaces") or [] if (c.get("Attachment") or {}).get("DeviceIndex") == 0 and c["Attachment"].get("AttachTime")), default=None)


def size_of(kind: str, x: dict) -> tuple[float | None, str]:
    if kind == "EBS volume":
        return x["Size"] * GB, "Disk size"
    if kind == "EBS snapshot":
        full = x.get("FullSnapshotSizeInBytes")
        return (full, "Data in the snapshot") if full else (x["VolumeSize"] * GB, "Size of the disk that it was made from")
    if kind == "EC2 image":
        return sum((b.get("Ebs") or {}).get("VolumeSize") or 0 for b in x.get("BlockDeviceMappings") or []) * GB or None, "Size of its disks"
    if kind in ("RDS database", "RDS cluster"):
        n = x.get("AllocatedStorage") or 0
        return (n * GB, "Storage that was ordered") if n > 1 else (None, "")  # Aurora grows by itself, and says 1
    if kind == "Log group":
        return x.get("storedBytes"), "Stored logs"
    if kind == "EFS file system":
        return (x.get("SizeInBytes") or {}).get("Value"), "Stored files"
    return None, ""


def bucket_sizes(p) -> dict[str, float]:
    """S3 reports the size of each bucket once a day, one value for each storage class."""
    import datetime as dt
    out: dict[str, float] = defaultdict(float)
    now = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    for m in p.all("cloudwatch", "list_metrics", "Metrics", Namespace="AWS/S3", MetricName="BucketSizeBytes")[:MOST * 2]:
        dims = {d["Name"]: d["Value"] for d in m["Dimensions"]}
        got = p.get("cloudwatch", "get_metric_statistics", Namespace="AWS/S3", MetricName="BucketSizeBytes", Dimensions=m["Dimensions"], StartTime=now - dt.timedelta(days=4), EndTime=now + dt.timedelta(days=1), Period=86400, Statistics=["Average"]).get("Datapoints") or []
        if got:
            out[dims["BucketName"]] += max(got, key=lambda d: d["Timestamp"])["Average"]
    return out


def each(items: list, looks: dict[str, Callable[[Any], tuple]], where: str) -> list:
    """Fill in (created, size, what the size is). What cannot be read stays empty, and never stops the inventory."""
    asked, off, out = Counter(), set(), []
    for x in items:
        look, got = looks.get(x.kind), (None, None, "")
        if look and x.kind not in off and (asked[x.kind] < MOST or not getattr(look, "asks", False)):
            asked[x.kind] += 1
            try:
                got = look(x)
            except Failed as exc:
                if exc.denied:
                    off.add(x.kind)
            except Exception:
                log.exception("creation date and size of %s broke in %s", x.kind, where)
                off.add(x.kind)
        out.append(replace(x, created=got[0], size=got[1], size_note=got[2] if got[1] is not None else ""))
    return out


def asks(look):
    look.asks = True
    return look


def aws_facts(p, items: list) -> list:
    def listed(kind: str):
        at = LISTS[kind][5]

        def look(x):
            r = rows(p, kind).get(x.rid) or {}
            when = r.get(at) if at else None
            return (when / 1000 if kind == "Log group" and when else stamp(when), *size_of(kind, r)) if r else (None, None, "")
        return look

    def table(x):
        t = p.get("dynamodb", "describe_table", TableName=x.name)["Table"]
        return stamp(t.get("CreationDateTime")), t.get("TableSizeBytes"), "Stored data, which AWS counts every six hours"

    def queue(x):
        url = next(u for u in p.all("sqs", "list_queues", "QueueUrls") if u.endswith("/" + tail(x.rid)))
        return float(p.queue(url)["CreatedTimestamp"]), None, ""
    sizes: dict[str, float] = {}

    def bucket(x):
        if "" not in sizes:
            sizes[""] = 0
            try:
                sizes.update(bucket_sizes(p))
            except Failed:
                pass
        b = next(b for b in p.whole.buckets() if b["Name"] == x.name)
        return stamp(b.get("made")), sizes.get(x.name), "Stored objects, which AWS counts once a day"
    plain = {k: listed(k) for k in LISTS}
    return each(items, {**plain, "EC2 instance": lambda x: (stamp(made(servers(p)[x.rid])), None, ""), "DynamoDB table": asks(table), "SQS queue": asks(queue), "S3 bucket": bucket,
                        "KMS key": asks(lambda x: (stamp(p.get("kms", "describe_key", KeyId=x.rid.rsplit("/", 1)[-1])["KeyMetadata"].get("CreationDate")), None, "")),
                        "EKS cluster": asks(lambda x: (stamp(p.get("eks", "describe_cluster", name=x.name)["cluster"].get("createdAt")), None, ""))}, f"{p.account} {p.region}")


ARN_OF_FUNCTION = re.compile(r"arn:aws:lambda:[\w-]+:\d+:function:[\w-]+")
BUCKET_HOST = re.compile(r"([a-z0-9][a-z0-9.-]+)\.s3(?:-website)?(?:[.-][a-z]{2}(?:-[a-z]+)+-\d)?\.amazonaws\.com")


def balancer_of(listener: str) -> str:
    return listener.replace(":listener/", ":loadbalancer/").rsplit("/", 1)[0]


def aws_links(p, items: list) -> Web:
    w, index, kinds, raw = Web(), {}, {}, {}
    for x in items:
        kinds[x.rid] = x.kind
        index[x.rid] = x.rid
        if x.rid.startswith("arn:aws:ec2:") or x.kind == "KMS key":
            index[tail(x.rid)] = x.rid
    for kind in LISTS:
        def read(kind=kind):
            raw[kind] = rows(p, kind)
            for rid, x in raw[kind].items():  # networks that AWS made are not in the inventory, but other things are in them
                if rid not in kinds:
                    kinds[rid], index[rid], index[tail(rid)] = kind, rid, rid
                    w.ends[rid] = kind, x.get("GroupName") or ("Default network" if x.get("IsDefault") else tail(rid)), p.region
        w.part(kind, read)
    raw["EC2 instance"] = {}
    w.part("EC2 instance", lambda: raw.update({"EC2 instance": servers(p)}))
    w.part("Elastic IP", lambda: raw.update({"Elastic IP": {f"arn:aws:ec2:{p.region}:{p.account}:elastic-ip/{a['AllocationId']}": a for a in p.get("ec2", "describe_addresses").get("Addresses") or [] if a.get("AllocationId")}}))
    w.part("EKS cluster", lambda: raw.update({"EKS cluster": {x.rid: p.get("eks", "describe_cluster", name=x.name)["cluster"] for x in items if x.kind == "EKS cluster"}}))

    for kind, described in raw.items():
        for rid, x in described.items():
            near = {index[s] for s in strings(x) if s in index} - {rid}
            subnets = any(kinds[t] == "Subnet" for t in near)
            for t in near:
                to = kinds[t]
                if to == "VPC" and (subnets or kind in ("Security group", "Target group")) or kind == "Elastic IP" and to != "EC2 instance" or kind == "Security group" and to == "Security group":
                    continue
                if (kind, to) == ("EC2 instance", "EBS volume"):
                    w.add(rid, t, "uses the disk", FLOW)
                elif (kind, to) == ("Target group", "Load balancer"):
                    w.add(t, rid, "sends requests to", FLOW)
                elif kind == "Elastic IP":
                    w.add(rid, t, "is the address of", FLOW)
                elif (kind, to) != ("EBS volume", "EC2 instance"):
                    w.add(rid, t, "copy of" if kind == "EBS snapshot" and to == "EBS volume" else WORDS.get(to, "connected with"))

    # Which servers use a security group, to see who may reach what
    holders: dict[str, set[str]] = defaultdict(set)
    for kind in ("EC2 instance", "Lambda function", "RDS database", "RDS cluster", "ElastiCache cluster"):
        for rid, x in raw.get(kind, {}).items():
            for s in strings(x):
                if s.startswith("sg-"):
                    holders[s].add(rid)
    cards: dict[str, str] = {}
    w.part("Network interfaces", lambda: cards.update({a["PrivateIpAddress"]: index[c["Attachment"]["InstanceId"]] for c in p.all("ec2", "describe_network_interfaces", "NetworkInterfaces") for a in c.get("PrivateIpAddresses") or [] if (c.get("Attachment") or {}).get("InstanceId") in index}))

    def containers():
        for cluster in [x.rid for x in items if x.kind == "ECS cluster"][:50]:
            names = p.all("ecs", "list_services", "serviceArns", cluster=cluster)[:MOST]
            for i in range(0, len(names), 10):
                for s in p.get("ecs", "describe_services", cluster=cluster, services=names[i:i + 10]).get("services") or []:
                    for b in s.get("loadBalancers") or []:
                        if b.get("targetGroupArn"):
                            w.add(b["targetGroupArn"], cluster, f"sends requests to the service {s['serviceName']}", FLOW)
                    for g in ((s.get("networkConfiguration") or {}).get("awsvpcConfiguration") or {}).get("securityGroups") or []:
                        holders[g].add(cluster)
    w.part("ECS services", containers)

    def targets():
        for rid in list(raw.get("Target group", {}))[:MOST]:
            for h in p.get("elbv2", "describe_target_health", TargetGroupArn=rid).get("TargetHealthDescriptions") or []:
                to, state = h["Target"]["Id"], (h.get("TargetHealth") or {}).get("State")
                at = index.get(to) or cards.get(to) or (to if to.startswith("arn:") else None)
                if at:
                    w.add(rid, at, "sends requests to" + (" (not healthy)" if state == "unhealthy" else ""), FLOW)
    w.part("Targets of load balancers", targets)

    def reach():
        for g, x in ((tail(r), x) for r, x in raw.get("Security group", {}).items()):
            for rule in x.get("IpPermissions") or []:
                low, high = (0, 65535) if rule["IpProtocol"] == "-1" else (rule.get("FromPort", 0), rule.get("ToPort", 65535))
                for source in {s["GroupId"] for s in rule.get("UserIdGroupPairs") or [] if s.get("GroupId")}:
                    for to in sorted(holders[g]):
                        kind = kinds.get(to, "")
                        if kind in ("Lambda function", "ECS cluster") or kind == "EC2 instance" and (source == g or low == high and low in (22, 3389)):
                            continue
                        d = raw[kind][to]
                        port = (d.get("Endpoint") or {}).get("Port") if kind == "RDS database" else d.get("Port") if kind == "RDS cluster" else None
                        if port and not low <= port <= high:
                            continue
                        for a in sorted(holders[source] - {to})[:200]:
                            if kinds.get(a) in ("EC2 instance", "Lambda function", "ECS cluster"):
                                w.add(a, to, "may reach, says a security group" + (f" (port {port or low})" if port or low == high else ""), MAY)
    w.part("Security groups", reach)

    for rid, x in raw.get("RDS cluster", {}).items():
        for m in x.get("DBClusterMembers") or []:
            to = next((r for r, d in raw.get("RDS database", {}).items() if d["DBInstanceIdentifier"] == m["DBInstanceIdentifier"]), None)
            if to:
                w.add(rid, to, "runs on", FLOW)
    for rid, x in raw["EC2 instance"].items():
        name = next((t["Value"] for t in x.get("Tags") or [] if t["Key"] == "aws:eks:cluster-name"), None)
        if name:
            w.add(f"arn:aws:eks:{p.region}:{p.account}:cluster/{name}", rid, "runs on", FLOW)

    def triggers():
        for m in p.all("lambda", "list_event_source_mappings", "EventSourceMappings"):
            if m.get("EventSourceArn") and m.get("FunctionArn"):
                w.add(m["EventSourceArn"].split("/stream/")[0], ARN_OF_FUNCTION.match(m["FunctionArn"])[0], "starts", FLOW)
    w.part("Lambda triggers", triggers)

    def subscriptions():
        for s in p.all("sns", "list_subscriptions", "Subscriptions"):
            if s["Protocol"] in ("sqs", "lambda"):
                w.add(s["TopicArn"], s["Endpoint"], "sends messages to", FLOW)
    w.part("SNS subscriptions", subscriptions)

    def notices():
        for b in [x for x in items if x.kind == "S3 bucket"][:MOST]:
            got = p.get("s3", "get_bucket_notification_configuration", Bucket=b.name)
            for key, arn in (("LambdaFunctionConfigurations", "LambdaFunctionArn"), ("QueueConfigurations", "QueueArn"), ("TopicConfigurations", "TopicArn")):
                for n in got.get(key) or []:
                    w.add(b.rid, n[arn], "reports new objects to", FLOW)
    w.part("S3 notifications", notices)

    def gateways():
        def goes(api: str, name: str, uris: list[str]) -> None:
            w.ends[api] = "API Gateway", name, p.region
            for u in uris:
                f = ARN_OF_FUNCTION.search(u)
                if f:
                    w.add(api, f[0], "starts", FLOW)
                elif ":listener/" in u:
                    w.add(api, balancer_of(u), "sends requests to", FLOW)
                elif u.startswith("http") and urlsplit(u).hostname:
                    w.add(api, f"host:{urlsplit(u).hostname}", "sends requests to", FLOW)
        for a in p.all("apigateway", "get_rest_apis", "items")[:MOST]:
            api = f"arn:aws:apigateway:{p.region}::/restapis/{a['id']}"
            w.hosts[f"{a['id']}.execute-api.{p.region}.amazonaws.com"] = api
            goes(api, a["name"], [i["uri"] for r in p.all("apigateway", "get_resources", "items", restApiId=a["id"], embed=["methods"]) for m in (r.get("resourceMethods") or {}).values() if (i := m.get("methodIntegration") or {}).get("uri")])
        for a in p.all("apigatewayv2", "get_apis", "Items")[:MOST]:
            api = f"arn:aws:apigateway:{p.region}::/apis/{a['ApiId']}"
            w.hosts[f"{a['ApiId']}.execute-api.{p.region}.amazonaws.com"] = api
            goes(api, a["Name"], [i["IntegrationUri"] for i in p.all("apigatewayv2", "get_integrations", "Items", ApiId=a["ApiId"]) if i.get("IntegrationUri")])
    w.part("API Gateway", gateways)

    for rid, x in raw.get("Load balancer", {}).items():
        w.hosts[x["DNSName"].lower()] = rid
    if p.region == "us-east-1":
        def sites():
            for d in p.whole.distributions():
                for o in (d.get("Origins") or {}).get("Items") or []:
                    b = BUCKET_HOST.fullmatch(o["DomainName"].lower())
                    w.add(d["ARN"], f"arn:aws:s3:::{b[1]}" if b else f"host:{o['DomainName'].lower()}", "gets its content from", FLOW)
        w.part("CloudFront origins", sites)

    # The settings of a function often name what it works with. Only the names of known resources are looked for, and no value is kept.
    names = {x.name: x.rid for x in items if x.kind in ("DynamoDB table", "S3 bucket") and len(x.name) > 5}
    names |= {s["Endpoint"]["Address"]: r for r, s in raw.get("RDS database", {}).items() if (s.get("Endpoint") or {}).get("Address")} | {s["Endpoint"]: r for r, s in raw.get("RDS cluster", {}).items() if s.get("Endpoint")}
    names |= {f"https://sqs.{p.region}.amazonaws.com/{p.account}/{x.name}": x.rid for x in items if x.kind == "SQS queue"} | {x.rid: x.rid for x in items if x.kind in ("SQS queue", "SNS topic", "DynamoDB table", "Secret")}
    for rid, x in raw.get("Lambda function", {}).items():
        for v in ((x.get("Environment") or {}).get("Variables") or {}).values():
            if v in names:
                w.add(rid, names[v], "names it in its settings", FLOW)
    return w


# ---- Azure ------------------------------------------------------------------------------
AZURE = {"Compute/virtualMachines": "2024-07-01", "Compute/disks": "2024-03-02", "Network/networkInterfaces": "2024-05-01", "Network/publicIPAddresses": "2024-05-01", "Network/loadBalancers": "2024-05-01", "Network/applicationGateways": "2024-05-01",
         "Network/privateEndpoints": "2024-05-01", "Network/natGateways": "2024-05-01", "Web/sites": "2023-12-01", "App/containerApps": "2024-03-01"}
AZURE_FLOW = {("Network/publicIPAddresses", "Network/networkInterfaces"): "is the address of", ("Network/publicIPAddresses", "Network/loadBalancers"): "is the address of", ("Network/publicIPAddresses", "Network/applicationGateways"): "is the address of",
              ("Network/loadBalancers", "Network/networkInterfaces"): "sends requests to", ("Network/applicationGateways", "Network/networkInterfaces"): "sends requests to", ("Network/networkInterfaces", "Compute/virtualMachines"): "connects",
              ("Compute/virtualMachines", "Compute/disks"): "uses the disk"}
AZURE_WORDS = {"Network/virtualNetworks": "in the network", "Network/networkSecurityGroups": "protected by", "Web/serverFarms": "runs on the plan", "Web/serverfarms": "runs on the plan", "App/managedEnvironments": "runs in"}


def azure_facts(p, items: list) -> list:
    def disk(x):
        d = next((r.get("properties") or {} for r in p.list("Microsoft.Compute/disks", AZURE["Compute/disks"]) if r["id"].lower() == x.rid.lower()), {})
        return x.created, d.get("diskSizeGB") and d["diskSizeGB"] * GB, "Disk size"

    def metric(name: str, kind: str, note: str):
        def look(x):
            now = time.time()
            span = "/".join(time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime(t)) for t in (now - 2 * 86400, now))
            got = p.ask(f"{ARM}{quote(x.rid)}/providers/Microsoft.Insights/metrics?" + urlencode({"metricnames": name, "aggregation": kind, "timespan": span, "interval": "PT1H", "api-version": "2023-10-01"}))
            values = [d[kind.lower()] for m in got.get("value") or [] for s in m.get("timeseries") or [] for d in s.get("data") or [] if d.get(kind.lower()) is not None]
            return x.created, values[-1] if values else None, note
        return asks(look)

    def kept(x, look):  # a size that cannot be read must not hide the date
        try:
            return look(x)
        except Failed:
            return x.created, None, ""
    sized = {"Compute/disks": disk, "Storage/storageAccounts": metric("UsedCapacity", "Average", "Stored data"), "Sql/servers/databases": metric("storage", "Maximum", "Stored data")}
    return each(items, {**{x.kind: lambda x: (x.created, None, "") for x in items}, **{k: (asks if getattr(f, "asks", False) else lambda g: g)(lambda x, f=f: kept(x, f)) for k, f in sized.items()}}, p.account)


def azure_links(p, items: list) -> Web:
    w, index, kinds = Web(), {x.rid.lower(): x.rid for x in items}, {x.rid: x.kind for x in items}

    def known(s: str) -> str | None:
        parts = s.lower().split("/")
        while len(parts) > 8:  # an address of a part, such as a subnet, belongs to the whole
            if "/".join(parts) in index:
                return index["/".join(parts)]
            parts = parts[:-2]
        return index.get("/".join(parts))
    for path, version in AZURE.items():
        def read(path=path, version=version):
            for r in p.list(f"Microsoft.{path}", version):
                rid = index.get(r["id"].lower())
                if not rid:
                    continue
                about = r.get("properties") or {}
                for s in strings({**about, "managedBy": r.get("managedBy")}):
                    t = known(s) if s.lower().startswith("/subscriptions/") else None
                    if t and t != rid and kinds[t] != "Resource group":
                        a, b = (kinds[rid], kinds[t])
                        if (a, b) in AZURE_FLOW:
                            w.add(rid, t, AZURE_FLOW[a, b], FLOW)
                        elif (b, a) in AZURE_FLOW:
                            w.add(t, rid, AZURE_FLOW[b, a], FLOW)
                        elif a == "Network/privateEndpoints" and not b.startswith("Network/"):
                            w.add(rid, t, "leads to", FLOW)
                        else:
                            w.add(rid, t, AZURE_WORDS.get(b, "connected with"))
                if path == "Web/sites" and about.get("defaultHostName"):
                    w.hosts[about["defaultHostName"].lower()] = rid
                for pool in about.get("backendAddressPools") or [] if path == "Network/applicationGateways" else ():
                    for a in (pool.get("properties") or {}).get("backendAddresses") or []:
                        if a.get("fqdn"):
                            w.add(rid, f"host:{a['fqdn'].lower()}", "sends requests to", FLOW)
        w.part(path, read)
    for x in items:  # a database belongs to its server
        above = index.get("/".join(x.rid.lower().split("/")[:-2]))
        if above and kinds[above] != "Resource group":
            w.add(above, x.rid, "contains", FLOW if x.kind == "Sql/servers/databases" else PLAIN)
    return w


# ---- Google Cloud --------------------------------------------------------------------------
def path_of(url: str) -> str:
    return url.split("/projects/", 1)[-1]


GCP_KINDS = {"instances": "VM instance", "disks": "Disk", "addresses": "IP address", "forwardingRules": "Forwarding rule", "targetHttpProxies": "HTTP proxy", "targetHttpsProxies": "HTTPS proxy", "urlMaps": "URL map", "backendServices": "Backend service",
             "instanceGroups": "Instance group", "targetPools": "Target pool", "subnetworks": "Subnet"}
GCP_FLOW = {("IP address", "Forwarding rule"), ("IP address", "VM instance"), ("Forwarding rule", "HTTP proxy"), ("Forwarding rule", "HTTPS proxy"), ("Forwarding rule", "Backend service"), ("Forwarding rule", "Target pool"), ("HTTP proxy", "URL map"),
            ("HTTPS proxy", "URL map"), ("URL map", "Backend service"), ("Backend service", "Instance group"), ("Target pool", "VM instance"), ("Instance group", "VM instance"), ("VM instance", "Disk")}


def gcp_facts(p, items: list) -> list:
    def compute(kind: str, size: str = "", unit: int = 1, note: str = ""):
        found: dict[str, dict] = {}

        def look(x):
            if not found:
                found[""] = {}
                every = p.list(f"https://compute.googleapis.com/compute/v1/projects/{p.account}/global/{kind}", "items") if kind in ("snapshots", "images") else p.compute(kind)
                found.update({path_of(r["selfLink"]): r for r in every})
            r = found.get(path_of(x.rid)) or {}
            return stamp(r.get("creationTimestamp")), float(r[size]) * unit if size and r.get(size) else None, note
        return look

    def buckets(x):
        b = next((b for b in p.list(f"https://storage.googleapis.com/storage/v1/b?project={p.account}&maxResults=500&projection=full", "items") if b["name"] == x.name), {})
        try:
            size = stored().get(x.name)
        except Failed:  # the Monitoring API may be off
            size = None
        return stamp(b.get("timeCreated")), size, "Stored objects, which Google counts once a day"

    def stored() -> dict[str, float]:
        def go():
            now = time.time()
            got = p.list(f"https://monitoring.googleapis.com/v3/projects/{p.account}/timeSeries?" + urlencode([
                ("filter", 'metric.type = "storage.googleapis.com/storage/total_bytes"'), *((f"interval.{k}", time.strftime("%Y-%m-%dT%H:00:00Z", time.gmtime(t))) for k, t in (("startTime", now - 3 * 86400), ("endTime", now))),
                ("aggregation.alignmentPeriod", "86400s"), ("aggregation.perSeriesAligner", "ALIGN_MEAN"), ("aggregation.crossSeriesReducer", "REDUCE_SUM"), ("aggregation.groupByFields", "resource.label.bucket_name")]), "timeSeries")
            return {s["resource"]["labels"]["bucket_name"]: float(next(iter(s["points"][0]["value"].values()))) for s in got if s.get("points")}  # the newest comes first
        return p.once("sizes of buckets", go)

    def sql(x):
        s = next((s for s in p.list(f"https://sqladmin.googleapis.com/v1/projects/{p.account}/instances", "items") if s["name"] == x.name), {})
        size = (s.get("settings") or {}).get("dataDiskSizeGb")
        return stamp(s.get("createTime")), float(size) * GB if size else None, "Disk size"

    def dataset(x):
        at = p.ask(f"https://bigquery.googleapis.com/bigquery/v2/projects/{p.account}/datasets/{x.name}").get("creationTime")
        return int(at) / 1000 if at else None, None, ""
    return each(items, {"VM instance": compute("instances"), "Disk": compute("disks", "sizeGb", GB, "Disk size"), "IP address": compute("addresses"), "Forwarding rule": compute("forwardingRules"),
                        "Snapshot": compute("snapshots", "storageBytes", 1, "Stored data"), "Image": compute("images", "archiveSizeBytes", 1, "Stored data"), "Bucket": buckets, "SQL instance": sql, "BigQuery dataset": asks(dataset),
                        "Kubernetes cluster": lambda x: (stamp(next((c.get("createTime") for c in p.ask(f"https://container.googleapis.com/v1/projects/{p.account}/locations/-/clusters").get("clusters") or [] if c["name"] == x.name), None)), None, "")}, p.account)


def gcp_links(p, items: list) -> Web:
    w, raw = Web(), {}
    index, kinds = {path_of(x.rid): x.rid for x in items if "/compute/v1/" in x.rid}, {x.rid: x.kind for x in items}
    for part, kind in GCP_KINDS.items():
        def read(part=part, kind=kind):
            for x in p.compute(part):
                at = path_of(x["selfLink"])
                rid = index.setdefault(at, x["selfLink"].replace("//www.googleapis.com/", "//compute.googleapis.com/"))
                raw[rid] = x
                if rid not in kinds:
                    kinds[rid] = kind
                    w.ends[rid] = kind, x["name"], (x.get("zone") or x.get("region") or "global").rsplit("/", 1)[-1]
        w.part(kind, read)
    groups = {(k.split("/zones/")[-1] if "/zones/" in k else k.split("/regions/")[-1]).replace("/instanceGroups/", "/"): rid for k, rid in index.items() if "/instanceGroups/" in k}
    for rid, x in raw.items():
        a = kinds[rid]
        for s in strings(x, ("labels", "description", "metadata", "selfLink", "tags")):
            t = index.get(path_of(s)) if "/projects/" in s else None
            if not t or t == rid:
                continue
            b = kinds[t]
            if (a, b) in GCP_FLOW:
                w.add(rid, t, "uses the disk" if b == "Disk" else "is the address of" if a == "IP address" else "sends requests to", FLOW)
            elif (b, a) not in GCP_FLOW:
                w.add(rid, t, {"Subnet": "in the subnet", "Snapshot": "made from", "Image": "made from", "Disk": "copy of"}.get(b, "connected with"))
        for m in (x.get("metadata") or {}).get("items") or [] if a == "VM instance" else ():
            if m.get("key") == "created-by" and "/instanceGroupManagers/" in (m.get("value") or ""):
                g = groups.get(re.split(r"/(?:zones|regions)/", m["value"])[-1].replace("/instanceGroupManagers/", "/"))
                if g:
                    w.add(g, rid, "sends requests to", FLOW)

    def run():
        for s in p.ask(f"https://run.googleapis.com/apis/serving.knative.dev/v1/namespaces/{p.account}/services").get("items") or []:
            rid = f"//run.googleapis.com/projects/{p.account}/services/{s['metadata']['name']}"
            notes = (((s.get("spec") or {}).get("template") or {}).get("metadata") or {}).get("annotations") or {}
            w.ends[rid] = "Cloud Run", s["metadata"]["name"], "global"
            for c in filter(None, (notes.get("run.googleapis.com/cloudsql-instances") or "").split(",")):
                project, _, name = c.strip().split(":")[-3:]
                w.add(rid, f"//sqladmin.googleapis.com/projects/{project}/instances/{name}", "uses the database", FLOW)
    w.part("Cloud Run", run)
    return w


# ---- keeping -----------------------------------------------------------------------------
def examine(place, kind: str, got: tuple[list, dict] | None) -> Web | None:
    """The connections of what the inventory found in a place."""
    look = {"aws": aws_links, "azure": azure_links, "gcp": gcp_links}.get(kind)
    if not look or got is None:
        return None
    try:
        return look(place, got[0])
    except Exception as exc:
        log.exception("connections broke in %s %s", place.account, place.region)
        w = Web()
        w.errors["Connections"] = f"This stopped with an error ({type(exc).__name__}). Please report it."
        return w


def save(store, target: dict, account: str, results: dict[str, Web | None]) -> None:
    found = {r: w for r, w in results.items() if w is not None}
    org, tid = target["org_id"], target["id"]
    hosts = {h: rid for w in found.values() for h, rid in w.hosts.items()}
    links: dict[tuple, Link] = {}
    for w in found.values():
        for x in w.links.values():
            b = hosts.get(x.b[5:], x.b) if x.b.startswith("host:") else x.b
            links[x.a, b] = x._replace(b=b)
    with store.together():
        for table in ("resource_links", "link_ends", "link_errors"):
            store.db.execute(f"DELETE FROM {table} WHERE target_id=? AND account=?", (tid, account))
        store.db.executemany("INSERT INTO resource_links(org_id, target_id, account, a, b, what, flow) VALUES (?,?,?,?,?,?,?)", [(org, tid, account, *x) for x in links.values()])
        store.db.executemany("INSERT INTO link_ends(org_id, target_id, account, rid, kind, name, region) VALUES (?,?,?,?,?,?,?)", [(org, tid, account, rid, *end) for w in found.values() for rid, end in w.ends.items()])
        store.db.executemany("INSERT INTO link_errors(org_id, target_id, account, region, kind, error) VALUES (?,?,?,?,?,?)", [(org, tid, account, region, kind, error) for region, w in found.items() for kind, error in w.errors.items()])
