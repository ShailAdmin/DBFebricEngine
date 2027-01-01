"""When each resource of the inventory was last used or last ran.

Clouds do not keep this for everything, and where they do, they keep it in different places: as a date on the resource,
as a state, or only as a metric. What they do not say is shown as not available, never guessed. In AWS the metrics are
asked with GetMetricStatistics, which counts towards the free API requests of CloudWatch."""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from collections import Counter
from dataclasses import replace
from typing import Any, Callable, NamedTuple
from urllib.parse import quote, urlencode

from .providers import Failed

log = logging.getLogger("scanfabric")
MOST, TOTAL = 300, 900  # lookups for one type, and for one region, because most of them are a request each
CLOUDWATCH, AZURE, GOOGLE = 455, 93, 42  # days that each keeps its metrics


class Use(NamedTuple):
    state: str               # now: in use. used: last used at. idle: not in use, since when is not known. never: no use found since at. "": not available
    at: float | None = None
    note: str = ""


def stamp(at: Any) -> float | None:
    if isinstance(at, str):
        try:
            at = dt.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", at))
        except ValueError:
            return None
    if not at:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)).timestamp()


def words(at: float | None) -> str:
    d = dt.datetime.fromtimestamp(at or 0, dt.timezone.utc)
    return f"{d.day} {d:%b %Y}"


def either(on: Any, yes: str, no: str) -> Use:
    return Use("now", None, yes) if on else Use("idle", None, no)


def found(at: float | None, days: int, note: str) -> Use:
    return Use("used", at, note) if at else Use("never", time.time() - days * 86400, "")


def fill(items: list, looks: dict[str, Callable[[Any], Use | None]], where: str) -> list:
    """Look up each item. One that cannot be looked up says why, and never stops the inventory."""
    asked, refused, out = Counter(), {}, []
    for x in items:
        look, use = looks.get(x.kind), Use("")
        if look:
            try:
                if x.kind in refused:
                    use = Use("", None, refused[x.kind])
                elif asked[x.kind] >= MOST or sum(asked.values()) >= TOTAL:
                    use = Use("", None, "Not looked up, because there are too many resources to ask about in one scan.")
                else:
                    asked[x.kind] += not getattr(look, "free", False)
                    use = look(x) or Use("")
            except Failed as exc:
                use = Use("", None, f"The cloud did not say: {exc}"[:300])
                if exc.denied and not getattr(look, "each", False):  # the next ones would be refused as well
                    refused[x.kind] = use.note
            except Exception as exc:
                log.exception("the last use of %s broke in %s", x.kind, where)
                refused[x.kind] = f"This stopped with an error ({type(exc).__name__}). Please report it."
                use = Use("", None, refused[x.kind])
        out.append(replace(x, use=use))
    return out


def free(look):
    """This asks nothing for each resource, because the answer came with a list."""
    look.free = True
    return look


def each(look):
    """A refusal is about this one resource, not about all of its type."""
    look.each = True
    return look


# ---- AWS ------------------------------------------------------------------------------
def active_day(p, space: str, metrics: str, dims: dict[str, str], statistic: str = "Sum") -> float | None:
    """The last day on which one of the metrics was above zero. With SampleCount, the last day with any data."""
    today = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    days = []
    for metric in metrics.split():
        got = p.get("cloudwatch", "get_metric_statistics", Namespace=space, MetricName=metric, Dimensions=[{"Name": k, "Value": v} for k, v in dims.items()],
                    StartTime=today - dt.timedelta(days=CLOUDWATCH - 1), EndTime=today + dt.timedelta(days=1), Period=86400, Statistics=[statistic])
        days += [stamp(x["Timestamp"]) for x in got.get("Datapoints") or [] if x[statistic] > 0]
    return max(days, default=None)


def metered(p, space: str, metrics: str, dimension: str, note: str, value=lambda x: x.rid.rsplit("/", 1)[-1], more: dict[str, str] | None = None):
    return lambda x: found(active_day(p, space, metrics, {dimension: value(x), **(more or {})}), CLOUDWATCH, note)


def server(i: dict) -> Use:
    if i["State"]["Name"] in ("running", "pending"):
        return Use("now", None, f"Running since {words(stamp(i.get('LaunchTime')))}" if i.get("LaunchTime") else "Running")
    when = re.search(r"\((\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) GMT\)", i.get("StateTransitionReason") or "")
    if when:
        return Use("used", stamp(when[1]), "Stopped since then")
    return Use("idle", None, f"Stopped. Last started on {words(stamp(i.get('LaunchTime')))}" if i.get("LaunchTime") else "Stopped")


def aws(p, items: list, keys: dict) -> list:
    own = lambda x: x.rid.rsplit("/", 1)[-1]  # noqa: E731
    table: dict[str, dict] = {}

    def by(name: str, make: Callable[[], dict]) -> dict:
        if name not in table:
            table[name] = make()
        return table[name]
    servers = lambda: by("servers", lambda: {i["InstanceId"]: i for i in p.instances()})  # noqa: E731
    cards = lambda: by("cards", lambda: {k: {c[k] if k != "Groups" else g["GroupId"] for c in p.all("ec2", "describe_network_interfaces", "NetworkInterfaces") for g in (c.get("Groups") or [] if k == "Groups" else [1]) if c.get(k)} for k in ("Groups", "SubnetId", "VpcId")})  # noqa: E731

    def volume(x) -> Use:
        v = by("volumes", lambda: {v["VolumeId"]: v for v in p.all("ec2", "describe_volumes", "Volumes")})[own(x)]
        uses = [server(servers()[a["InstanceId"]]) for a in v.get("Attachments") or [] if a.get("InstanceId") in servers()]
        if any(u.state == "now" for u in uses):
            return Use("now", None, "Attached to a running server")
        if uses:
            return uses[0]._replace(note="Attached to a server that is stopped")
        if v.get("Attachments"):
            return Use("now", None, "Attached")
        return found(active_day(p, "AWS/EBS", "VolumeReadOps VolumeWriteOps", {"VolumeId": own(x)}, "SampleCount"), CLOUDWATCH, "Last day it was attached to a running server")

    def image(x) -> Use:
        if own(x) in {i.get("ImageId") for i in servers().values() if i["State"]["Name"] == "running"}:
            return Use("now", None, "A running server was made from it")
        at = stamp(by("images", lambda: {i["ImageId"]: i for i in p.all("ec2", "describe_images", "Images", Owners=["self"])})[own(x)].get("LastLaunchedTime"))
        return Use("used", at, "Last time a server was started from it") if at else Use("never", None, "AWS has no record of a server started from it")

    def snapshot(x) -> Use:
        if own(x) in by("image copies", lambda: {b["Ebs"]["SnapshotId"]: 1 for i in p.all("ec2", "describe_images", "Images", Owners=["self"]) for b in i.get("BlockDeviceMappings") or [] if (b.get("Ebs") or {}).get("SnapshotId")}):
            return Use("now", None, "An image is made of it")
        at = max((stamp(v.get("CreateTime")) or 0 for v in p.all("ec2", "describe_volumes", "Volumes") if v.get("SnapshotId") == own(x)), default=0)
        return Use("used", at, "Last time a disk was made from it, of the disks that still exist") if at else Use("")

    def address(x) -> Use:
        a = by("addresses", lambda: {a.get("AllocationId"): a for a in p.get("ec2", "describe_addresses").get("Addresses") or []})[own(x)]
        return either(a.get("AssociationId"), "Attached", "Not attached to anything")

    def balancer(x) -> Use:
        name = x.rid.split(":loadbalancer/", 1)[-1]
        space, metric = ("AWS/ApplicationELB", "RequestCount") if name.startswith("app/") else ("AWS/NetworkELB", "NewFlowCount") if name.startswith("net/") else ("AWS/GatewayELB", "NewFlowCount")
        return found(active_day(p, space, metric, {"LoadBalancer": name}), CLOUDWATCH, "Last day with traffic")

    def target(x) -> Use | None:
        t = by("targets", lambda: {t["TargetGroupArn"]: t for t in p.all("elbv2", "describe_target_groups", "TargetGroups")})[x.rid]
        if not t.get("LoadBalancerArns"):
            return Use("idle", None, "Not used by any load balancer")
        lb = t["LoadBalancerArns"][0].split(":loadbalancer/", 1)[-1]
        if not lb.startswith("app/"):
            return None
        return found(active_day(p, "AWS/ApplicationELB", "RequestCount", {"TargetGroup": x.rid.rsplit(":", 1)[-1], "LoadBalancer": lb}), CLOUDWATCH, "Last day with a request")

    def kubernetes(x) -> Use:
        status = p.get("eks", "describe_cluster", name=x.name)["cluster"].get("status")
        return Use("now", None, "The cluster is running") if status in ("ACTIVE", "UPDATING") else Use("")

    def cluster(x) -> Use:
        got = p.get("ecs", "describe_clusters", clusters=[x.rid]).get("clusters") or [{}]
        n = got[0].get("runningTasksCount", 0)
        return either(n, f"{n} running {'task' if n == 1 else 'tasks'}", "No task is running")

    def repository(x) -> Use:
        pulls = [stamp(i["lastRecordedPullTime"]) for i in p.all("ecr", "describe_images", "imageDetails", repositoryName=x.name) if i.get("lastRecordedPullTime")]
        return Use("used", max(pulls), "Last time an image was pulled") if pulls else Use("never", None, "AWS has no record of a pull")

    def key(x) -> Use:
        got = p.get("kms", "get_key_last_usage", KeyId=x.rid)
        last = got.get("KeyLastUsage") or {}
        return Use("used", stamp(last["Timestamp"]), f"Last operation: {last.get('Operation', 'not known')}") if last.get("Timestamp") else Use("never", stamp(got.get("TrackingStartDate")), "")

    def log_group(x) -> Use:
        streams = p.get("logs", "describe_log_streams", logGroupName=x.name, orderBy="LastEventTime", descending=True, limit=1).get("logStreams") or []
        at = streams and (streams[0].get("lastEventTimestamp") or streams[0].get("lastIngestionTime"))
        return Use("used", at / 1000, "Last log entry") if at else Use("never", None, "It has no log entries")

    def secret(x) -> Use:
        at = stamp(by("secrets", lambda: {s["ARN"]: s for s in p.all("secretsmanager", "list_secrets", "SecretList")})[x.rid].get("LastAccessedDate"))
        return Use("used", at, "Last day it was read") if at else Use("never", None, "AWS has no record of it being read")

    def certificate(x) -> Use | None:
        c = by("certificates", lambda: {c["CertificateArn"]: c for c in p.all("acm", "list_certificates", "CertificateSummaryList", Includes=keys)})[x.rid]
        return None if c.get("InUse") is None else either(c["InUse"], "Used by another AWS service", "Not used by any AWS service")
    tail = lambda x: x.rid.rsplit(":", 1)[-1]  # noqa: E731
    return fill(items, {
        "EC2 instance": free(lambda x: server(servers()[own(x)])), "EBS volume": volume, "EC2 image": free(image), "EBS snapshot": free(snapshot), "EKS cluster": kubernetes, "Elastic IP": free(address),
        "Security group": free(lambda x: either(own(x) in cards()["Groups"], "Attached to a network interface", "Not attached to any network interface")),
        "Subnet": free(lambda x: either(own(x) in cards()["SubnetId"], "Something is connected to it", "Nothing is connected to it")),
        "VPC": free(lambda x: either(own(x) in cards()["VpcId"], "Something is connected to it", "Nothing is connected to it")),
        "NAT gateway": metered(p, "AWS/NATGateway", "BytesOutToDestination", "NatGatewayId", "Last day with traffic"), "Load balancer": balancer, "Target group": target,
        "RDS database": metered(p, "AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", "Last day with a connection", tail), "RDS cluster": metered(p, "AWS/RDS", "DatabaseConnections", "DBClusterIdentifier", "Last day with a connection", tail),
        "Lambda function": metered(p, "AWS/Lambda", "Invocations", "FunctionName", "Last day it ran", tail),
        "DynamoDB table": metered(p, "AWS/DynamoDB", "ConsumedReadCapacityUnits ConsumedWriteCapacityUnits", "TableName", "Last day it was read or written"),
        "ECS cluster": cluster, "ECR repository": repository, "SNS topic": metered(p, "AWS/SNS", "NumberOfMessagesPublished", "TopicName", "Last day with a message", tail),
        "SQS queue": metered(p, "AWS/SQS", "NumberOfMessagesSent NumberOfMessagesReceived", "QueueName", "Last day with a message", tail), "KMS key": each(key), "Log group": log_group, "Secret": free(secret),
        "EFS file system": metered(p, "AWS/EFS", "ClientConnections", "FileSystemId", "Last day with a connection"), "ElastiCache cluster": metered(p, "AWS/ElastiCache", "CacheHits CacheMisses", "CacheClusterId", "Last day it was read", tail),
        "Certificate": free(certificate), "Step Functions workflow": metered(p, "AWS/States", "ExecutionsStarted", "StateMachineArn", "Last day it ran", lambda x: x.rid),
        "CloudFront distribution": metered(p, "AWS/CloudFront", "Requests", "DistributionId", "Last day with a request", more={"Region": "Global"}),
    }, f"{p.account} {p.region}")


# ---- Azure ------------------------------------------------------------------------------
ARM = "https://management.azure.com"
METERED = {"Storage/storageAccounts": ("Transactions", "Total", "Last day with a request"), "Web/sites": ("Requests", "Total", "Last day with a request"), "Sql/servers/databases": ("connection_successful", "Total", "Last day with a connection"),
           "KeyVault/vaults": ("ServiceApiHit", "Count", "Last day with a request"), "DocumentDB/databaseAccounts": ("TotalRequests", "Count", "Last day with a request"), "ServiceBus/namespaces": ("IncomingRequests", "Total", "Last day with a request"),
           "EventHub/namespaces": ("IncomingRequests", "Total", "Last day with a request"), "ContainerRegistry/registries": ("SuccessfulPullCount", "Total", "Last day an image was pulled"), "Logic/workflows": ("RunsStarted", "Total", "Last day it ran")}


def azure(p, items: list) -> list:
    table: dict[str, dict] = {}

    def about(x, path: str, version: str, more: str = "") -> dict:
        if path not in table:
            table[path] = {r["id"].lower(): r.get("properties") or {} for r in p.list(path, version, more)}
        return table[path].get(x.rid.lower()) or {}

    def last(x, metric: str, kind: str) -> float | None:
        now = dt.datetime.now(dt.timezone.utc)
        ask = {"metricnames": metric, "aggregation": kind, "timespan": f"{now - dt.timedelta(days=AZURE - 1):%Y-%m-%dT00:00:00Z}/{now:%Y-%m-%dT%H:00:00Z}"}
        for interval in ("P1D", "PT1H"):  # not every service adds its values up for a day
            try:
                got = p.ask(f"{ARM}{quote(x.rid)}/providers/Microsoft.Insights/metrics?" + urlencode({**ask, "interval": interval, "api-version": "2023-10-01"}))
                break
            except Failed as exc:
                if exc.denied or interval == "PT1H":
                    raise
        return max((stamp(d["timeStamp"]) for m in got.get("value") or [] for s in m.get("timeseries") or [] for d in s.get("data") or [] if (d.get(kind.lower()) or 0) > 0), default=None)

    def machine(x) -> Use:
        states = {s.get("code") for s in (about(x, "Microsoft.Compute/virtualMachines", "2024-07-01", "&statusOnly=true").get("instanceView") or {}).get("statuses") or []}
        if "PowerState/running" in states:
            return Use("now", None, "Running")
        return found(last(x, "Percentage CPU", "Maximum"), AZURE, "Last day it ran")

    def disk(x) -> Use | None:
        d = about(x, "Microsoft.Compute/disks", "2024-03-02")
        if d.get("diskState") == "Attached":
            return Use("now", None, "Attached to a running server")
        note = {"Reserved": "Attached to a server that is stopped", "Unattached": "Not attached to any server"}.get(d.get("diskState") or "")
        at = stamp(d.get("LastOwnershipUpdateTime"))
        return None if not note else Use("used", at, note) if at else Use("idle", None, note)
    looks = {k: (lambda x, k=k: found(last(x, *METERED[k][:2]), AZURE, METERED[k][2])) for k in METERED}
    return fill(items, {**looks, "Compute/virtualMachines": machine, "Compute/disks": free(disk),
                        "Network/publicIPAddresses": free(lambda x: either((a := about(x, "Microsoft.Network/publicIPAddresses", "2024-05-01")).get("ipConfiguration") or a.get("natGateway"), "Attached", "Not attached to anything")),
                        "Network/networkInterfaces": free(lambda x: either((a := about(x, "Microsoft.Network/networkInterfaces", "2024-05-01")).get("virtualMachine") or a.get("privateEndpoint"), "Attached", "Not attached to anything"))}, p.account)


# ---- Google Cloud --------------------------------------------------------------------------
def gcp(p, items: list) -> list:
    table: dict[str, dict] = {}

    def by(name: str, make: Callable[[], dict]) -> dict:
        if name not in table:
            table[name] = make()
        return table[name]
    path = lambda url: url.split("/projects/", 1)[-1]  # noqa: E731
    things = lambda kind: by(kind, lambda: {path(x["selfLink"]): x for x in p.compute(kind)})  # noqa: E731

    def days(what: str, label: str) -> dict[str, float]:
        """name -> last day with use, in one request for the whole project"""
        now = dt.datetime.now(dt.timezone.utc)
        got = p.list(f"https://monitoring.googleapis.com/v3/projects/{p.account}/timeSeries?" + urlencode([
            ("filter", what), ("interval.startTime", f"{now - dt.timedelta(days=GOOGLE - 1):%Y-%m-%dT00:00:00Z}"), ("interval.endTime", f"{now:%Y-%m-%dT%H:00:00Z}"),
            ("aggregation.alignmentPeriod", "86400s"), ("aggregation.perSeriesAligner", "ALIGN_SUM"), ("aggregation.crossSeriesReducer", "REDUCE_SUM"), ("aggregation.groupByFields", f"resource.label.{label}")]), "timeSeries")
        out: dict[str, float] = {}
        for s in got:
            for point in s.get("points") or []:
                if float(next(iter((point.get("value") or {}).values()), 0) or 0) > 0:
                    name = s["resource"]["labels"][label]
                    out[name] = max(out.get(name, 0), stamp(point["interval"].get("startTime") or point["interval"]["endTime"]))
        return out

    def machine(v: dict) -> Use:
        if v.get("status") in ("RUNNING", "PROVISIONING", "STAGING"):
            return Use("now", None, f"Running since {words(stamp(v['lastStartTimestamp']))}" if v.get("lastStartTimestamp") else "Running")
        at = stamp(v.get("lastStopTimestamp") or v.get("lastSuspendedTimestamp"))
        return Use("used", at, "Stopped since then") if at else Use("idle", None, "Stopped")

    def disk(x) -> Use:
        d = things("disks")[path(x.rid)]
        uses = [machine(v) for u in d.get("users") or [] if (v := things("instances").get(path(u)))]
        if any(u.state == "now" for u in uses):
            return Use("now", None, "Attached to a running server")
        if uses:
            return uses[0]._replace(note="Attached to a server that is stopped")
        at = stamp(d.get("lastDetachTimestamp"))
        return Use("used", at, "Detached since then") if at else either(d.get("users"), "Attached", "Not attached to any server")

    def sql(x) -> Use:
        s = by("sql", lambda: {s["name"]: s for s in p.list(f"https://sqladmin.googleapis.com/v1/projects/{p.account}/instances", "items")})[x.name]
        if (s.get("settings") or {}).get("activationPolicy") == "NEVER":
            return Use("idle", None, "Stopped")
        return found(by("connections", lambda: days('metric.type = "cloudsql.googleapis.com/database/network/connections"', "database_id")).get(f"{p.account}:{x.name}"), GOOGLE, "Last day with a connection")

    def source(key: str):
        """Snapshots and images: when a disk that still exists was made from it."""
        def look(x) -> Use:
            at = max((stamp(d.get("creationTimestamp")) or 0 for d in things("disks").values() if d.get(key) and path(d[key]) == path(x.rid)), default=0)
            return Use("used", at, "Last time a disk was made from it, of the disks that still exist") if at else Use("")
        return look

    def kubernetes(x) -> Use:
        c = by("clusters", lambda: {c["name"]: c for c in p.ask(f"https://container.googleapis.com/v1/projects/{p.account}/locations/-/clusters").get("clusters") or []}).get(x.name) or {}
        return Use("now", None, "The cluster is running") if c.get("status") in ("RUNNING", "RECONCILING") else Use("")
    # Reading the settings of a bucket, as this service does, is no use of it. So only objects count.
    objects = 'metric.type = "storage.googleapis.com/api/request_count" AND metric.labels.method = one_of("ReadObject", "WriteObject")'
    messages = 'metric.type = "pubsub.googleapis.com/topic/send_request_count"'
    return fill(items, {
        "VM instance": free(lambda x: machine(things("instances")[path(x.rid)])), "Disk": free(disk),
        "IP address": free(lambda x: either(things("addresses")[path(x.rid)].get("status") == "IN_USE", "In use", "Not attached to anything")), "SQL instance": free(sql), "Snapshot": free(source("sourceSnapshot")), "Image": free(source("sourceImage")), "Kubernetes cluster": free(kubernetes),
        "Bucket": free(lambda x: found(by("buckets", lambda: days(objects, "bucket_name")).get(x.name), GOOGLE, "Last day an object was read or written")),
        "Pub/Sub topic": free(lambda x: found(by("topics", lambda: days(messages, "topic_id")).get(x.name), GOOGLE, "Last day with a message")),
    }, p.account)
