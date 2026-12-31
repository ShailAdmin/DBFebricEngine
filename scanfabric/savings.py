"""What costs money without being used, and what could cost less.

Kept apart from the security checks, so that it never changes a security score. Amounts are estimates per month before
tax. Ours use the list prices of us-east-1, because a customer's own prices are not known here. Those from AWS's Cost
Optimization Hub and from Azure Advisor include the customer's discounts. Nothing here asks the Cost Explorer API, which
AWS bills for every request."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from .providers import Failed

log = logging.getLogger("scanfabric")
GB = {"gp2": .10, "gp3": .08, "io1": .125, "io2": .125, "st1": .045, "sc1": .015, "standard": .05}  # USD for a GB and month
IOPS = {"gp3": .005, "io1": .065, "io2": .065}
MONTH = 730  # hours
ADDRESS, BALANCER, NAT, LOGS = .005 * MONTH, .0225 * MONTH, .045 * MONTH, .03
MOST = 400  # servers and databases per region whose use is looked up, because each one is a request to CloudWatch


@dataclass(frozen=True)
class Saving:
    resource: str
    name: str
    detail: str
    monthly: float | None = None  # None when it cannot be estimated honestly
    currency: str = "USD"
    options: tuple[str, ...] = ()  # what can be done with this very resource, the simplest first


@dataclass(frozen=True)
class Saver:
    id: str
    provider: str
    title: str
    why: str
    fix: tuple[str, ...]
    scope: str
    run: Callable[[Any], Iterator[Saving]] = field(repr=False)
    link: str = ""


ALL: dict[str, Saver] = {}


def saver(id: str, title: str, *, why: str, fix: list[str], link: str, scope: str = "region", provider: str = "aws"):
    def add(run):
        assert id not in ALL
        ALL[id] = Saver(id, provider, title, why, tuple(fix), scope, run, link)
        return run
    return add


def label(x: dict, own: str) -> str:
    return next((t["Value"] for t in x.get("Tags") or [] if t["Key"] == "Name" and t["Value"]), own)


def disk(v: dict) -> float:
    """What a volume costs in a month."""
    kind, size, iops, speed = v["VolumeType"], v["Size"], v.get("Iops") or 0, v.get("Throughput") or 0
    more = max(0, iops - 3000) * IOPS["gp3"] + max(0, speed - 125) * .04 if kind == "gp3" else iops * IOPS.get(kind, 0)
    return size * GB.get(kind, .08) + more


def as_gp3(v: dict) -> dict:
    """The gp3 settings that are at least as fast as a gp2 volume of this size."""
    return {"VolumeType": "gp3", "Iops": max(3000, min(16000, 3 * v["Size"])), "Throughput": 250 if v["Size"] > 170 else 125}


SIZES = ("nano", "micro", "small", "medium", "large", "xlarge", "2xlarge", "4xlarge", "8xlarge", "12xlarge", "16xlarge", "24xlarge")
NEWER = {"t1": ("t3", "t3a"), "t2": ("t3", "t3a"), "m1": ("m5", "m5a"), "m3": ("m5", "m5a"), "m4": ("m5", "m5a"), "c1": ("c5", "c5a"), "c3": ("c5", "c5a"), "c4": ("c5", "c5a"), "m2": ("r5", "r5a"), "r3": ("r5", "r5a"), "r4": ("r5", "r5a")}


def offered(p) -> set[str]:
    """The server types that AWS offers in this region."""
    return {x["InstanceType"] for x in p.all("ec2", "describe_instance_type_offerings", "InstanceTypeOfferings")}


def smaller(p, kind: str) -> str | None:
    family, size = kind.split(".", 1)
    below = SIZES[:SIZES.index(size)] if size in SIZES else ()
    there = offered(p) if below else set()
    return next((f"{family}.{s}" for s in reversed(below) if f"{family}.{s}" in there), None)


def usd(n: float) -> str:
    return f"${n:,.2f}"


def ways_to_drop(volumes: list[dict], drop: str, keep: str) -> tuple[str, ...]:
    """A snapshot costs at most .05 for each GB, so what is left of the saving is at least this."""
    full = sum(map(disk, volumes))
    rest = full - .05 * sum(v["Size"] for v in volumes)
    return (f"{keep}: saves at least {usd(rest)} a month.",) * (rest > 0) + (f"{drop}: saves {usd(full)} a month.",)


def peak(p, space: str, metric: str, name: str, value: str, statistic: str = "Maximum", days: int = 14) -> float | None:
    """The highest daily value of a metric. None when there is not enough data to say anything."""
    now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    got = p.get("cloudwatch", "get_metric_statistics", Namespace=space, MetricName=metric, Dimensions=[{"Name": name, "Value": value}], StartTime=now - dt.timedelta(days=days), EndTime=now, Period=86400, Statistics=[statistic])
    points = [x[statistic] for x in got.get("Datapoints") or []]
    return max(points) if len(points) >= days - 2 else None


def old(at, days: int) -> bool:
    return bool(at) and dt.datetime.now(dt.timezone.utc) - at > dt.timedelta(days=days)


EC2 = "https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/"
EBS = "https://docs.aws.amazon.com/ebs/latest/userguide/"


# ---- AWS ---------------------------------------------------------------------------
@saver("hub", "AWS's own recommendations", scope="account", why="AWS compares what you pay with what you use, and knows your discounts. It covers smaller servers, idle resources, Savings Plans and reservations.",
       fix=["Open the recommendation in Billing and Cost Management, under Cost Optimization Hub, to see what it is based on.", "Try a smaller size on a test system first. Changing the size of a server restarts it.", "Savings Plans and reservations are a commitment for one or three years. Buy them last, when the rest is cleaned up."],
       link="https://docs.aws.amazon.com/cost-management/latest/userguide/cost-optimization-hub.html")
def hub(p):
    try:
        on = [x for x in p.all("cost-optimization-hub", "list_enrollment_statuses", "items") if x.get("status") == "Active"]
        found = p.all("cost-optimization-hub", "list_recommendations", "items", filter={"accountIds": [p.account]}) if on else []
    except Failed as exc:
        if exc.denied and "not enrolled" in str(exc).lower():
            on, found = [], []
        else:
            raise
    if not on:
        yield Saving(p.account, "Cost Optimization Hub", "It is off. Turn it on in Billing and Cost Management, under Cost Optimization Hub. In an organisation, do that in the management account and include all member accounts. The first recommendations come within a day.")
    words = {"PurchaseSavingsPlans": "Buy a Savings Plan", "PurchaseReservedInstances": "Buy a reservation", "MigrateToGraviton": "Move to Graviton", "Rightsize": "Choose a smaller size", "ScaleIn": "Run fewer"}
    for r in found:
        if r.get("accountId", p.account) != p.account or not r.get("estimatedMonthlySavings"):
            continue
        what, to = r.get("currentResourceSummary") or r.get("currentResourceType", ""), r.get("recommendedResourceSummary")
        action = words.get(r.get("actionType", ""), r.get("actionType", ""))
        effort = f" Effort: {r['implementationEffort']}." if r.get("implementationEffort") else ""
        yield Saving(r.get("resourceId") or r["recommendationId"], r.get("resourceId") or action, f"{action}: {what}{f' to {to}' if to else ''}.{' Needs a restart.' if r.get('restartNeeded') else ''}{effort} Region {r.get('region') or 'any'}.",
                     round(r["estimatedMonthlySavings"], 2), r.get("currencyCode") or "USD")


@saver("disk-unattached", "Disks that no server uses", why="A disk costs the same whether or not a server uses it. They are usually left behind when a server is deleted.",
       fix=["Find out from its tags and snapshots what the disk was for.", "Take a snapshot if you may need the data. It costs less than the disk.", "Delete the disk. That cannot be undone."], link=EBS + "ebs-deleting-volume.html")
def unattached(p):
    for v in p.all("ec2", "describe_volumes", "Volumes"):
        if v["State"] == "available":
            yield Saving(v["VolumeId"], label(v, v["VolumeId"]), f"{v['Size']} GB {v['VolumeType']}, not attached to a server.", round(disk(v), 2),
                         options=ways_to_drop([v], "Delete it without a copy", "Take a snapshot, then delete it"))


@saver("disk-gp2", "Disks of the older type gp2", why="gp3 is the successor of gp2. It costs less for each GB and can be just as fast. The change happens while the server runs.",
       fix=["In EC2, open the volume and choose Modify.", "Choose gp3, and keep at least the speed it has now.", "The change takes from minutes to hours. The disk stays usable."], link=EBS + "general-purpose.html")
def gp2(p):
    for v in p.all("ec2", "describe_volumes", "Volumes"):
        if v["State"] == "in-use" and v["VolumeType"] == "gp2":
            less = disk(v) - disk({**v, **as_gp3(v)})
            if less > 0:
                yield Saving(v["VolumeId"], label(v, v["VolumeId"]), f"{v['Size']} GB gp2. The amount is for gp3 at the same speed.", round(less, 2), options=(
                    f"gp3 at the same speed, with {as_gp3(v)['Iops']:,} IOPS and {as_gp3(v)['Throughput']} MiB/s: saves {usd(less)} a month.",
                    *([f"gp3 at its basic speed, with 3,000 IOPS and 125 MiB/s: saves {usd(v['Size'] * .02)} a month. Check first that the disk does not need more."] if v["Size"] > 170 else [])))


@saver("address-unused", "Public addresses that nothing uses", why="AWS charges for every public IPv4 address, also for reserved ones that are not in use.",
       fix=["Check that no DNS record or firewall rule of a partner names the address.", "In EC2, under Elastic IPs, release it. You usually cannot get the same address back."], link=EC2 + "elastic-ip-addresses-eip.html")
def addresses(p):
    for a in p.get("ec2", "describe_addresses").get("Addresses") or []:
        if not a.get("AssociationId") and not a.get("InstanceId"):
            yield Saving(a.get("AllocationId") or a["PublicIp"], label(a, a["PublicIp"]), f"{a['PublicIp']} is reserved and not in use.", round(ADDRESS, 2), options=(f"Release it: saves {usd(ADDRESS)} a month.",))


@saver("server-stopped", "Servers that have been off for over 30 days", why="A stopped server costs nothing itself, but its disks do.",
       fix=["Ask the owner whether it is still needed.", "Make an image of it, which costs less than the disks.", "Terminate the server and delete its disks. That cannot be undone."], link=EC2 + "Stop_Start.html")
def stopped(p):
    disks = None
    for i in p.instances():
        at = re.search(r"\((\d{4}-\d\d-\d\d)", i.get("StateTransitionReason") or "")
        if i["State"]["Name"] == "stopped" and at and old(dt.datetime.fromisoformat(at[1] + "T00:00:00+00:00"), 30):
            disks = disks if disks is not None else {v["VolumeId"]: v for v in p.all("ec2", "describe_volumes", "Volumes")}
            own = [disks[m["Ebs"]["VolumeId"]] for m in i.get("BlockDeviceMappings") or [] if m.get("Ebs", {}).get("VolumeId") in disks]
            yield Saving(i["InstanceId"], label(i, i["InstanceId"]), f"{i['InstanceType']}, off since {at[1]}. Its {len(own)} disk{'s have' if len(own) != 1 else ' has'} {sum(v['Size'] for v in own)} GB.", round(sum(map(disk, own)), 2) if own else None,
                         options=ways_to_drop(own, "Terminate it and delete its disks", "Make an image, then terminate it and delete its disks") if own else ("Terminate it.",))


@saver("server-idle", "Servers that do next to nothing", why="The processor never went above 5 % in the last 14 days, so the server may not be needed, or is far too large.",
       fix=["Ask the owner what it is for. Some servers are quiet and still important, such as a VPN or a standby.", "Stop it when it is only used at times, or choose a smaller type. Both interrupt it.", "Cost Optimization Hub gives the exact amount for your prices."], link=EC2 + "ec2-instance-resize.html")
def idle(p):
    for i in [i for i in p.instances() if i["State"]["Name"] == "running" and old(i.get("LaunchTime"), 15)][:MOST]:
        top = peak(p, "AWS/EC2", "CPUUtilization", "InstanceId", i["InstanceId"])
        if top is not None and top < 5:
            less = smaller(p, i["InstanceType"])
            yield Saving(i["InstanceId"], label(i, i["InstanceId"]), f"{i['InstanceType']}. The processor peaked at {top:.1f} % in 14 days.", options=(
                "Stop it, if nobody misses it. Then only its disks cost money.",
                "Stop it at night and at weekends, with Instance Scheduler on AWS. Twelve hours on five days is about a third of the time.",
                *([f"Change it to {less}, which AWS offers in {p.region}. It has less memory, and AWS does not measure how much is used, so check that first."] if less else [])))


@saver("server-old", "Servers of an older generation", why="AWS usually asks less for the newer types, and they are faster.",
       fix=["Check that the operating system has drivers for the AWS Nitro System (ENA and NVMe). Current Linux and Windows images have them.", "Take a snapshot, and try it on a test system first.", "Stop the server, change its type and start it. That interrupts it for a few minutes, and it gets another public address unless it has an Elastic IP."], link="https://aws.amazon.com/ec2/previous-generation/")
def older(p):
    for i in p.instances():
        family, size = i["InstanceType"].split(".", 1)
        if i["State"]["Name"] == "running" and family in NEWER:
            fits = [f"{f}.{size}" for f in NEWER[family] if f"{f}.{size}" in offered(p)]
            if fits:
                yield Saving(i["InstanceId"], label(i, i["InstanceId"]), f"{i['InstanceType']}, running.", options=tuple(f"Change it to {x}, which AWS offers in {p.region}{', with AMD processors' if x.split('.')[0].endswith('a') else ''}." for x in fits))


@saver("balancer-empty", "Load balancers with nothing behind them", why="A load balancer is billed by the hour, also when it has no server to send visitors to.",
       fix=["Check that no DNS record points to it.", "In EC2, under Load Balancers, delete it."], link="https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-delete.html")
def balancers(p):
    groups: dict[str, list[str]] = {}
    for g in p.all("elbv2", "describe_target_groups", "TargetGroups"):
        for b in g.get("LoadBalancerArns") or []:
            groups.setdefault(b, []).append(g["TargetGroupArn"])
    for b in p.all("elbv2", "describe_load_balancers", "LoadBalancers"):
        mine = groups.get(b["LoadBalancerArn"], [])
        if b["Type"] in ("application", "network") and mine and old(b.get("CreatedTime"), 7) and not any(p.get("elbv2", "describe_target_health", TargetGroupArn=g).get("TargetHealthDescriptions") for g in mine):
            yield Saving(b["LoadBalancerArn"], b["LoadBalancerName"], "None of its target groups has a target.", round(BALANCER, 2), options=(f"Delete it: saves {usd(BALANCER)} a month.", "Keep it, and register the servers it is meant for."))


@saver("nat-idle", "NAT gateways without traffic", why="A NAT gateway is billed by the hour, whether or not anything goes through it.",
       fix=["Check that no route table needs it for rare work, such as monthly updates.", "In VPC, under NAT gateways, delete it, then release its Elastic IP."], link="https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-working-with.html")
def nats(p):
    for n in p.all("ec2", "describe_nat_gateways", "NatGateways"):
        if n["State"] == "available" and old(n.get("CreateTime"), 15) and peak(p, "AWS/NATGateway", "BytesOutToDestination", "NatGatewayId", n["NatGatewayId"], "Sum") == 0:
            yield Saving(n["NatGatewayId"], label(n, n["NatGatewayId"]), "Nothing went through it in 14 days.", round(NAT, 2), options=(f"Delete it: saves {usd(NAT)} a month.",))


@saver("database-idle", "Databases that nobody connects to", why="A database is billed by the hour, also without a single connection.",
       fix=["Ask the owner, because some databases are only used once a month or a quarter.", "Take a final snapshot, which keeps the data for less.", "Delete the database. RDS can also stop it, but starts it again after seven days."], link="https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_DeleteInstance.html")
def databases(p):
    for d in p.all("rds", "describe_db_instances", "DBInstances")[:MOST]:
        if d["DBInstanceStatus"] == "available" and old(d.get("InstanceCreateTime"), 15) and peak(p, "AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", d["DBInstanceIdentifier"]) == 0:
            yield Saving(d["DBInstanceArn"], d["DBInstanceIdentifier"], f"{d['Engine']} on {d['DBInstanceClass']}. No connection in 14 days.", options=(
                "Take a final snapshot and delete it. The snapshot can be restored at any time.",
                *(["Stop it. RDS starts it again after seven days, so this is for a short break."] if not d["Engine"].startswith("aurora") and not d.get("ReadReplicaDBInstanceIdentifiers") and not d.get("ReadReplicaSourceDBInstanceIdentifier") else [])))


@saver("snapshots-old", "Disk snapshots older than a year", why="Every snapshot is billed for the data that only it holds. Nobody notices old ones.",
       fix=["Check how long your company has to keep backups.", "Delete the ones beyond that, or move them to the snapshot archive.", "Let Data Lifecycle Manager delete new ones by itself."], link=EBS + "ebs-deleting-snapshot.html")
def snapshots(p):
    used = {m["Ebs"]["SnapshotId"] for i in p.all("ec2", "describe_images", "Images", Owners=["self"]) for m in i.get("BlockDeviceMappings") or [] if (m.get("Ebs") or {}).get("SnapshotId")}
    found = [s for s in p.all("ec2", "describe_snapshots", "Snapshots", OwnerIds=["self"]) if s["SnapshotId"] not in used and old(s.get("StartTime"), 365)]
    if found:
        size = sum(s["VolumeSize"] for s in found)
        yield Saving(p.region, f"{len(found)} snapshot{'s' if len(found) != 1 else ''}", f"They come from {size:,} GB of disks, and no image uses them. They cost at most about ${size * .05:,.0f} a month, and often much less, because only changed data is stored.")


@saver("logs-forever", "Logs that are kept forever", why="CloudWatch keeps logs without an end date, and bills for them every month.",
       fix=["Decide how long you need these logs. Your security rules may ask for a year.", "In CloudWatch, open the log group and set its retention. Older logs are then deleted, which cannot be undone.", "Export them to S3 first if you want to keep them for less."], link="https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/Working-with-log-groups-and-streams.html")
def logs(p):
    for g in p.all("logs", "describe_log_groups", "logGroups"):
        size = (g.get("storedBytes") or 0) / 1e9
        if not g.get("retentionInDays") and size >= 5:
            yield Saving(g["arn"], g["logGroupName"], f"{size:,.0f} GB, which cost about ${size * LOGS:,.2f} a month to keep.", options=("Keep a year: enough for most security rules.", "Keep 90 days: for applications whose logs nobody looks at later.", "Export old logs to S3, then set the retention."))


# ---- Azure and Google Cloud ----------------------------------------------------------
@saver("az-advisor", "Azure Advisor's own recommendations", provider="azure", scope="account", why="Azure compares what you pay with what you use.",
       fix=["In the Azure portal, open Advisor, then Cost, and read what the recommendation is based on.", "Try a smaller size on a test system first.", "Buy reservations last, when the rest is cleaned up."], link="https://learn.microsoft.com/azure/advisor/advisor-cost-recommendations")
def advisor(p):
    for r in p.list("Microsoft.Advisor/recommendations", "2023-01-01", "&$filter=Category eq 'Cost'"):
        x = r.get("properties") or {}
        if x.get("category") != "Cost":
            continue
        more, text = x.get("extendedProperties") or {}, x.get("shortDescription") or {}
        try:
            monthly = round(float(more["annualSavingsAmount"]) / 12, 2)
        except (KeyError, TypeError, ValueError):
            monthly = None
        yield Saving(str((x.get("resourceMetadata") or {}).get("resourceId") or r["id"]) + "#" + str(x.get("recommendationTypeId") or ""), x.get("impactedValue") or "Subscription", text.get("solution") or text.get("problem") or "See Azure Advisor.", monthly, str(more.get("savingsCurrency") or "USD"))


@saver("az-disk", "Disks that no server uses", provider="azure", scope="account", why="A managed disk costs the same whether or not a virtual machine uses it.",
       fix=["Find out from its tags what the disk was for.", "Take a snapshot if you may need the data.", "Delete the disk. That cannot be undone."], link="https://learn.microsoft.com/azure/virtual-machines/disks-find-unattached-portal")
def az_disks(p):
    for d in p.list("Microsoft.Compute/disks", "2023-10-02"):
        x = d.get("properties") or {}
        if x.get("diskState") == "Unattached":
            yield Saving(d["id"], d["name"], f"{x.get('diskSizeGB', '?')} GB {(d.get('sku') or {}).get('name', '')}, not attached to a virtual machine.")


@saver("gcp-disk", "Disks that no server uses", provider="gcp", scope="account", why="A persistent disk costs the same whether or not a virtual machine uses it.",
       fix=["Find out from its labels what the disk was for.", "Take a snapshot if you may need the data.", "Delete the disk. That cannot be undone."], link="https://cloud.google.com/compute/docs/disks/delete-disks")
def gcp_disks(p):
    for d in p.compute("disks"):
        if not d.get("users"):
            yield Saving(d["selfLink"], d["name"], f"{d.get('sizeGb', '?')} GB, not attached to a virtual machine.")


@saver("gcp-address", "Public addresses that nothing uses", provider="gcp", scope="account", why="Google charges for reserved addresses that are not in use.",
       fix=["Check that no DNS record names the address.", "In VPC network, under IP addresses, release it. You usually cannot get it back."], link="https://cloud.google.com/vpc/docs/reserve-static-external-ip-address")
def gcp_addresses(p):
    for a in p.compute("addresses"):
        if a.get("status") == "RESERVED" and a.get("addressType", "EXTERNAL") == "EXTERNAL":
            yield Saving(a["selfLink"], a["name"], f"{a.get('address')} is reserved and not in use.")


# ---- looking and keeping ----------------------------------------------------------------
def examine(place, kind: str) -> dict[str, tuple[list[Saving], str | None]]:
    out = {}
    for s in ALL.values():
        if s.provider != kind or s.scope not in place.scopes:
            continue
        try:
            out[s.id] = list(s.run(place)), None
        except Failed as exc:
            if exc.code != "NotOffered":
                out[s.id] = [], str(exc)
        except Exception as exc:
            log.exception("saver %s broke in %s", s.id, place.region)
            out[s.id] = [], f"This stopped with an error ({type(exc).__name__}). Please report it."
    return out


def save(store, sid: int, target: dict, account: str, name: str, results: dict[str, dict]) -> None:
    now, tid, org = time.time(), target["id"], target["org_id"]
    with store.together():
        db = store.db
        db.execute("DELETE FROM saving_errors WHERE target_id=? AND account=?", (tid, account))
        for region, savers in results.items():
            for which, (found, error) in savers.items():
                if error is not None:  # nobody looked, so what was found before stays
                    db.execute("INSERT INTO saving_errors(org_id, target_id, account, account_name, region, saver, error) VALUES (?,?,?,?,?,?,?)", (org, tid, account, name, region, which, error))
                    db.execute("UPDATE savings SET scan_id=? WHERE target_id=? AND account=? AND region=? AND saver=?", (sid, tid, account, region, which))
                for x in found:
                    key = hashlib.sha256("\n".join((account, region, which, x.resource)).encode()).hexdigest()[:32]
                    done = db.execute("UPDATE savings SET last_seen=?, scan_id=?, name=?, account_name=?, detail=?, options=?, monthly=?, currency=? WHERE target_id=? AND key=?", (now, sid, x.name, name, x.detail, json.dumps(x.options), x.monthly, x.currency, tid, key))
                    if not done.rowcount:
                        db.execute("INSERT INTO savings(org_id, target_id, key, account, account_name, region, saver, resource, name, detail, options, monthly, currency, first_seen, last_seen, scan_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                   (org, tid, key, account, name, region, which, x.resource, x.name, x.detail, json.dumps(x.options), x.monthly, x.currency, now, now, sid))
        db.execute("DELETE FROM savings WHERE target_id=? AND account=? AND scan_id<>?", (tid, account, sid))


def rows(store, org: int, target: int | None = None, account: str = "", dismissed: bool = False) -> list[dict]:
    where, args = "org_id=?", [org]
    for column, value in (("target_id", target), ("account", account)):
        if value:
            where, args = f"{where} AND {column}=?", [*args, value]
    found = store.all(f"SELECT * FROM savings WHERE {where} AND dismissed IS {'NOT ' if dismissed else ''}NULL ORDER BY monthly IS NULL, monthly DESC, name", *args)
    return [r for r in found if r["saver"] in ALL]


def total(found: list[dict]) -> dict[str, float]:
    """Currency -> amount. When two recommendations are about the same thing, only the larger one counts."""
    best: dict[tuple, float] = {}
    for r in found:
        if r["monthly"]:
            k = r["currency"], r["target_id"], r["account"], r["resource"].split("#")[0].lower()
            best[k] = max(best.get(k, 0), r["monthly"])
    out: dict[str, float] = {}
    for (currency, *_), amount in best.items():
        out[currency] = round(out.get(currency, 0) + amount, 2)
    return out


def as_csv(found: list[dict], cell: Callable[[object], str]) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Recommendation", "Account", "Account name", "Region", "Resource", "Name", "Detail", "Options", "Saving per month", "Currency", "What to do", "Documentation"])
    for r in found:
        s = ALL[r["saver"]]
        w.writerow([cell(x) for x in (s.title, r["account"], r["account_name"], r["region"], r["resource"], r["name"], r["detail"], " ".join(json.loads(r["options"])), "" if r["monthly"] is None else r["monthly"], r["currency"] if r["monthly"] is not None else "", " ".join(f"{i}. {x}" for i, x in enumerate(s.fix, 1)), s.link)])
    return "\ufeff" + out.getvalue()
