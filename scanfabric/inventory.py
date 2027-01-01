"""What is there in every cloud account, and which tags it has.

AWS's tagging service knows the tags of everything that ever had one, but not what never had any. So the common kinds of
resources are listed one by one as well, and everything else is added when it has tags. Azure lists everything in one
call. Google Cloud calls its tags for resources labels, and each of its services is asked."""

from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from . import activity, plans, relations, usage
from .providers import Failed

log = logging.getLogger("scanfabric")
MOST = 50_000  # resources kept for each account


@dataclass(frozen=True)
class Item:
    rid: str                # what the cloud calls it, in full
    kind: str               # such as "EC2 instance"
    name: str
    region: str
    tags: dict[str, str] | None = None  # None until they are looked up
    here: bool = True       # whether this service can add tags to it
    use: usage.Use | None = None  # when it was last used
    created: float | None = None
    size: float | None = None  # in bytes, of what stores data
    size_note: str = ""
    act: Any = None         # activity.Act, where it is not known when it was last used


# ---- the tags that an organisation wants ---------------------------------------------
FIRST = ("Owner", "Environment", "Cost_Center", "Project", "Application_Name", "SR_Number", "map-migrated")  # for the company that runs this service, until it changes them
KEY = re.compile(r"[A-Za-z][\w .:=+@-]{0,62}")


def rules(store, org: dict) -> list[dict]:
    """[{key, values}], where values are the only ones allowed, or empty for any."""
    row = store.one("SELECT rules FROM tag_rules WHERE org_id=?", org["id"])
    if row:
        return json.loads(row["rules"])
    return [{"key": k, "values": []} for k in FIRST] if org["plan"] == plans.OWN else []


def as_label(text: str) -> str:
    """Google Cloud allows only small letters, digits, _ and - in labels."""
    return re.sub(r"[^\w-]", "_", text.strip().lower())[:63]


def have(tags: dict[str, str], key: str, cloud: str) -> tuple[str, str] | None:
    """The tag as it is on the resource. AWS tells Owner and owner apart, Azure does not, and Google only has owner."""
    if cloud == "aws":
        return (key, tags[key]) if key in tags else None
    want = as_label(key) if cloud == "gcp" else key.lower()
    return next(((k, v) for k, v in tags.items() if (k if cloud == "gcp" else k.lower()) == want), None)


def judge(tags: dict[str, str], wanted: list[dict], cloud: str) -> tuple[list[str], list[str]]:
    """(mandatory tags that are missing or empty, those with a value that is not allowed)"""
    missing, wrong = [], []
    for r in wanted:
        got = have(tags, r["key"], cloud)
        if not got or not got[1].strip():
            missing.append(r["key"])
        elif r["values"] and got[1] not in ([as_label(v) for v in r["values"]] if cloud == "gcp" else r["values"]):
            wrong.append(r["key"])
    return missing, wrong


# ---- AWS ----------------------------------------------------------------------------
# What this service may tag through AWS's tagging service, and the permission that each one needs for it.
AWS_TAGS = {"ec2": ["ec2:CreateTags"], "s3": ["s3:GetBucketTagging", "s3:PutBucketTagging", "s3:TagResource"], "rds": ["rds:AddTagsToResource"], "elasticloadbalancing": ["elasticloadbalancing:AddTags"],
            "lambda": ["lambda:TagResource"], "dynamodb": ["dynamodb:TagResource"], "ecs": ["ecs:TagResource"], "eks": ["eks:TagResource"], "ecr": ["ecr:TagResource"], "sns": ["sns:TagResource"],
            "sqs": ["sqs:TagQueue"], "kms": ["kms:TagResource"], "logs": ["logs:TagResource"], "secretsmanager": ["secretsmanager:TagResource"], "elasticfilesystem": ["elasticfilesystem:TagResource"],
            "elasticache": ["elasticache:AddTagsToResource"], "cloudwatch": ["cloudwatch:TagResource"], "acm": ["acm:AddTagsToCertificate"], "states": ["states:TagResource"],
            "kinesis": ["kinesis:AddTagsToStream", "kinesis:TagResource"], "cloudfront": ["cloudfront:TagResource"]}
NAMES = {("ec2", "instance"): "EC2 instance", ("ec2", "volume"): "EBS volume", ("ec2", "snapshot"): "EBS snapshot", ("ec2", "image"): "EC2 image", ("ec2", "elastic-ip"): "Elastic IP", ("ec2", "vpc"): "VPC",
         ("ec2", "subnet"): "Subnet", ("ec2", "security-group"): "Security group", ("ec2", "natgateway"): "NAT gateway", ("ec2", "vpc-endpoint"): "VPC endpoint", ("ec2", "internet-gateway"): "Internet gateway",
         ("ec2", "route-table"): "Route table", ("ec2", "network-interface"): "Network interface", ("ec2", "launch-template"): "Launch template", ("ec2", "key-pair"): "Key pair", ("s3", ""): "S3 bucket",
         ("rds", "db"): "RDS database", ("rds", "cluster"): "RDS cluster", ("rds", "snapshot"): "RDS snapshot", ("rds", "cluster-snapshot"): "RDS cluster snapshot", ("elasticloadbalancing", "loadbalancer"): "Load balancer",
         ("elasticloadbalancing", "targetgroup"): "Target group", ("lambda", "function"): "Lambda function", ("dynamodb", "table"): "DynamoDB table", ("ecs", "cluster"): "ECS cluster", ("eks", "cluster"): "EKS cluster",
         ("ecr", "repository"): "ECR repository", ("sns", ""): "SNS topic", ("sqs", ""): "SQS queue", ("kms", "key"): "KMS key", ("logs", "log-group"): "Log group", ("secretsmanager", "secret"): "Secret",
         ("elasticfilesystem", "file-system"): "EFS file system", ("elasticache", "cluster"): "ElastiCache cluster", ("elasticache", "replicationgroup"): "ElastiCache group", ("cloudwatch", "alarm"): "CloudWatch alarm",
         ("acm", "certificate"): "Certificate", ("states", "stateMachine"): "Step Functions workflow", ("kinesis", "stream"): "Kinesis stream", ("cloudfront", "distribution"): "CloudFront distribution",
         ("cloudformation", "stack"): "CloudFormation stack", ("route53", "hostedzone"): "Route 53 zone", ("apigateway", ""): "API Gateway"}


KEY_TYPES = {"keyTypes": ["RSA_1024", "RSA_2048", "RSA_3072", "RSA_4096", "EC_prime256v1", "EC_secp384r1", "EC_secp521r1"]}  # AWS only lists some certificates otherwise


def split_arn(arn: str) -> tuple[str, str, str]:
    """(service, type, name)"""
    parts = arn.split(":", 5)
    service, rest = parts[2], parts[5]
    if service in ("s3", "sns", "sqs", "apigateway"):
        return service, "", rest.strip("/").rsplit("/", 1)[-1]
    kind, _, name = re.sub(r"^([\w-]+):", r"\1/", rest, count=1).partition("/")
    return service, kind, name or kind


def aws_kind(service: str, kind: str) -> str:
    return NAMES.get((service, kind)) or f"{service} {kind}".strip()


def _aws(p) -> dict[str, Callable[[], Iterator[tuple]]]:
    """kind -> what yields (ARN, name, tags when known) for everything of that kind in a region."""
    here = f"{p.region}:{p.account}"

    def named_by(x: dict) -> str:
        return next((t["Value"] for t in x.get("Tags") or [] if t["Key"] == "Name"), "")

    def ec2(kind: str, operation: str, key: str, own: str, keep=lambda x: True, **kw):
        def go():
            for x in p.all("ec2", operation, key, **kw):
                if keep(x):
                    yield f"arn:aws:ec2:{here}:{kind}/{x[own]}", named_by(x) or x.get("GroupName") or x[own], x.get("Tags") or []
        return go

    def plain(service: str, operation: str, key: str, arn: str, name: str, **kw):
        return lambda: ((x[arn].removesuffix(":*"), x.get(name) or split_arn(x[arn])[2], x.get("TagList")) for x in p.all(service, operation, key, **kw))

    def not_default(x: dict) -> bool:  # AWS makes a network in every region. Nobody tags those
        return x["VpcId"] not in {v["VpcId"] for v in p.all("ec2", "describe_vpcs", "Vpcs") if v.get("IsDefault")}

    def addresses():
        for a in p.get("ec2", "describe_addresses").get("Addresses") or []:
            if a.get("AllocationId"):
                yield f"arn:aws:ec2:{here}:elastic-ip/{a['AllocationId']}", a["PublicIp"], a.get("Tags") or []

    def queues():
        for url in p.all("sqs", "list_queues", "QueueUrls"):
            yield f"arn:aws:sqs:{here}:{url.rsplit('/', 1)[-1]}", url.rsplit("/", 1)[-1]

    def keys():
        for k in p.all("kms", "list_keys", "Keys"):
            try:
                about = p.get("kms", "describe_key", KeyId=k["KeyId"])["KeyMetadata"]
            except Failed:  # the key's own policy keeps us out
                continue
            if about["KeyManager"] == "CUSTOMER" and about["KeyState"] not in ("PendingDeletion", "PendingReplicaDeletion"):
                yield k["KeyArn"], about.get("Description") or k["KeyId"]
    named = lambda service, operation, key, kind: lambda: ((f"arn:aws:{service}:{here}:{kind}/{n}", n) for n in p.all(service, operation, key))  # noqa: E731
    out = {"EC2 instance": lambda: ((f"arn:aws:ec2:{here}:instance/{i['InstanceId']}", named_by(i) or i["InstanceId"], i.get("Tags") or []) for i in p.instances()),
           "EBS volume": ec2("volume", "describe_volumes", "Volumes", "VolumeId"), "EBS snapshot": ec2("snapshot", "describe_snapshots", "Snapshots", "SnapshotId", OwnerIds=["self"]),
           "EC2 image": ec2("image", "describe_images", "Images", "ImageId", Owners=["self"]), "Elastic IP": addresses, "VPC": ec2("vpc", "describe_vpcs", "Vpcs", "VpcId", lambda x: not x.get("IsDefault")),
           "Subnet": ec2("subnet", "describe_subnets", "Subnets", "SubnetId", not_default), "Security group": ec2("security-group", "describe_security_groups", "SecurityGroups", "GroupId", lambda x: x["GroupName"] != "default"),
           "NAT gateway": ec2("natgateway", "describe_nat_gateways", "NatGateways", "NatGatewayId", lambda x: x["State"] not in ("deleted", "deleting")), "VPC endpoint": ec2("vpc-endpoint", "describe_vpc_endpoints", "VpcEndpoints", "VpcEndpointId"),
           "Load balancer": plain("elbv2", "describe_load_balancers", "LoadBalancers", "LoadBalancerArn", "LoadBalancerName"), "Target group": plain("elbv2", "describe_target_groups", "TargetGroups", "TargetGroupArn", "TargetGroupName"),
           "RDS database": plain("rds", "describe_db_instances", "DBInstances", "DBInstanceArn", "DBInstanceIdentifier"), "RDS cluster": plain("rds", "describe_db_clusters", "DBClusters", "DBClusterArn", "DBClusterIdentifier"),
           "Lambda function": plain("lambda", "list_functions", "Functions", "FunctionArn", "FunctionName"), "DynamoDB table": named("dynamodb", "list_tables", "TableNames", "table"),
           "ECS cluster": lambda: ((a, split_arn(a)[2]) for a in p.all("ecs", "list_clusters", "clusterArns")), "EKS cluster": named("eks", "list_clusters", "clusters", "cluster"),
           "ECR repository": plain("ecr", "describe_repositories", "repositories", "repositoryArn", "repositoryName"), "SNS topic": plain("sns", "list_topics", "Topics", "TopicArn", "-"), "SQS queue": queues, "KMS key": keys,
           "Log group": plain("logs", "describe_log_groups", "logGroups", "arn", "logGroupName"), "Secret": plain("secretsmanager", "list_secrets", "SecretList", "ARN", "Name"),
           "EFS file system": plain("efs", "describe_file_systems", "FileSystems", "FileSystemArn", "Name"), "ElastiCache cluster": plain("elasticache", "describe_cache_clusters", "CacheClusters", "ARN", "CacheClusterId"),
           "CloudWatch alarm": plain("cloudwatch", "describe_alarms", "MetricAlarms", "AlarmArn", "AlarmName"), "Certificate": plain("acm", "list_certificates", "CertificateSummaryList", "CertificateArn", "DomainName", Includes=KEY_TYPES),
           "Step Functions workflow": plain("stepfunctions", "list_state_machines", "stateMachines", "stateMachineArn", "name"),
           "S3 bucket": lambda: ((b["arn"], b["Name"]) for b in p.whole.buckets() if b["region"] == p.region)}
    if p.region == "us-east-1":  # where AWS keeps what belongs to no region
        out["CloudFront distribution"] = lambda: ((d["ARN"], (d.get("Aliases") or {}).get("Items", [d["DomainName"]])[0] if (d.get("Aliases") or {}).get("Items") else d["DomainName"]) for d in p.whole.distributions())
    return out


def aws_items(p) -> tuple[list[Item], dict[str, str]]:
    try:
        known = {x["ResourceARN"]: {t["Key"]: t["Value"] for t in x.get("Tags") or []} for x in p.all("resourcegroupstaggingapi", "get_resources", "ResourceTagMappingList")}
    except Failed as exc:  # without it nobody can tell what is missing
        return [], {"": str(exc)}
    out, errors, listed = [], {}, _aws(p)
    for kind, ask in listed.items():
        try:
            for arn, name, *own in ask():  # some services say the tags themselves, which is the surest
                tags = {t["Key"]: t["Value"] for t in own[0]} if own and own[0] is not None else known.get(arn, {})
                out.append(Item(arn, kind, name, p.region, tags, split_arn(arn)[0] in AWS_TAGS))
        except Failed as exc:
            if exc.code != "NotOffered":
                errors[kind] = str(exc)
        except Exception as exc:
            log.exception("inventory of %s broke in %s", kind, p.region)
            errors[kind] = f"This stopped with an error ({type(exc).__name__}). Please report it."
    for arn, tags in known.items():
        service, kind, name = split_arn(arn)
        # A kind that was listed above is complete. What is only here was deleted a short while ago, or is made by AWS.
        if tags and aws_kind(service, kind) not in listed:
            out.append(Item(arn, aws_kind(service, kind), name, p.region, tags, service in AWS_TAGS))
    return relations.aws_facts(p, activity.aws(p, usage.aws(p, out, KEY_TYPES))), errors


# ---- Azure ---------------------------------------------------------------------------
def azure_items(p) -> tuple[list[Item], dict[str, str]]:
    base = f"https://management.azure.com/subscriptions/{p.account}"
    following = lambda got, _: got.get("nextLink")  # noqa: E731
    try:
        able = {f"{ns['namespace']}/{t['resourceType']}".lower() for ns in p.pages(f"{base}/providers?api-version=2021-04-01", "value", following) for t in ns.get("resourceTypes") or [] if "SupportsTags" in (t.get("capabilities") or "")}
        listed = p.pages(f"{base}/resources?$expand=createdTime,changedTime&api-version=2021-04-01", "value", following)
        found = [Item(r["id"], r["type"].removeprefix("Microsoft."), r["name"], r.get("location") or "global", dict(r.get("tags") or {}), created=usage.stamp(r.get("createdTime"))) for r in listed if not able or r["type"].lower() in able]
        groups = [Item(r["id"], "Resource group", r["name"], r.get("location") or "global", dict(r.get("tags") or {})) for r in p.pages(f"{base}/resourcegroups?api-version=2021-04-01", "value", following)]
    except Failed as exc:
        return [], {"": str(exc)}
    return activity.azure(p, groups + relations.azure_facts(p, usage.azure(p, found)), {r["id"]: usage.stamp(r.get("changedTime")) for r in listed}), {}


# ---- Google Cloud ----------------------------------------------------------------------
def last(path: str | None) -> str:
    return (path or "global").rstrip("/").rsplit("/", 1)[-1]


def gcp_items(p) -> tuple[list[Item], dict[str, str]]:
    compute, project = f"https://compute.googleapis.com/compute/v1/projects/{p.account}", p.account

    def machine(kind: str, rows: list[dict]) -> list[Item]:
        return [Item(x["selfLink"].replace("//www.googleapis.com/", "//compute.googleapis.com/"), kind, x["name"], last(x.get("zone") or x.get("region")), x.get("labels") or {}) for x in rows]

    asks = {
        "VM instance": lambda: machine("VM instance", p.compute("instances")), "Disk": lambda: machine("Disk", p.compute("disks")), "IP address": lambda: machine("IP address", p.compute("addresses")),
        "Forwarding rule": lambda: machine("Forwarding rule", p.compute("forwardingRules")), "Snapshot": lambda: machine("Snapshot", p.list(f"{compute}/global/snapshots", "items")), "Image": lambda: machine("Image", p.list(f"{compute}/global/images", "items")),
        "Bucket": lambda: [Item(f"//storage.googleapis.com/{b['name']}", "Bucket", b["name"], (b.get("location") or "global").lower(), b.get("labels") or {}) for b in p.list(f"https://storage.googleapis.com/storage/v1/b?project={project}&maxResults=500&projection=full", "items")],
        "BigQuery dataset": lambda: [Item(f"//bigquery.googleapis.com/projects/{project}/datasets/{d['datasetReference']['datasetId']}", "BigQuery dataset", d["datasetReference"]["datasetId"], (d.get("location") or "global").lower(), d.get("labels") or {}) for d in p.list(f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}/datasets?maxResults=500", "datasets")],
        "SQL instance": lambda: [Item(f"//sqladmin.googleapis.com/projects/{project}/instances/{x['name']}", "SQL instance", x["name"], x.get("region") or "global", (x.get("settings") or {}).get("userLabels") or {}, False) for x in p.list(f"https://sqladmin.googleapis.com/v1/projects/{project}/instances", "items")],
        "Kubernetes cluster": lambda: [Item(f"//container.googleapis.com/projects/{project}/locations/{x.get('location')}/clusters/{x['name']}", "Kubernetes cluster", x["name"], x.get("location") or "global", x.get("resourceLabels") or {}, False) for x in p.ask(f"https://container.googleapis.com/v1/projects/{project}/locations/-/clusters").get("clusters") or []],
        "Pub/Sub topic": lambda: [Item(f"//pubsub.googleapis.com/{x['name']}", "Pub/Sub topic", last(x["name"]), "global", x.get("labels") or {}, False) for x in p.list(f"https://pubsub.googleapis.com/v1/projects/{project}/topics?pageSize=500", "topics")],
    }
    out, errors = [], {}
    for kind, ask in asks.items():
        try:
            out += ask()
        except Failed as exc:
            if exc.code != "NotOffered":
                errors[kind] = str(exc)
        except Exception as exc:
            log.exception("inventory of %s broke in %s", kind, project)
            errors[kind] = f"This stopped with an error ({type(exc).__name__}). Please report it."
    return relations.gcp_facts(p, activity.gcp(p, usage.gcp(p, out))), errors


# ---- keeping -----------------------------------------------------------------------------
def examine(place, kind: str) -> tuple[list[Item], dict[str, str]] | None:
    """What is in a place, and which kinds could not be listed ("" for all of them). None where there is nothing to list."""
    look, scope = {"aws": (aws_items, "region"), "azure": (azure_items, "account"), "gcp": (gcp_items, "account")}.get(kind, (None, ""))
    if not look or scope not in place.scopes:
        return None
    try:
        return look(place)
    except Exception as exc:
        log.exception("inventory broke in %s %s", place.account, place.region)
        return [], {"": f"This stopped with an error ({type(exc).__name__}). Please report it."}


def save(store, sid: int, target: dict, account: str, name: str, results: dict[str, tuple[list[Item], dict[str, str]] | None]) -> None:
    now, tid, org = time.time(), target["id"], target["org_id"]
    left = MOST
    with store.together():
        db = store.db
        old = {r["rid"]: r["first_seen"] for r in db.execute("SELECT rid, first_seen FROM resources WHERE target_id=? AND account=?", (tid, account))}
        db.execute("DELETE FROM resource_errors WHERE target_id=? AND account=?", (tid, account))
        for region, got in results.items():
            if got is None:
                continue
            found, errors = got
            for kind, error in errors.items():  # what was there before stays, because nobody looked
                db.execute("INSERT INTO resource_errors(org_id, target_id, account, account_name, region, kind, error) VALUES (?,?,?,?,?,?,?)", (org, tid, account, name, region, kind, error))
                place, args = ("", []) if target["kind"] != "aws" else (" AND region=?", [region])
                db.execute(f"UPDATE resources SET scan_id=? WHERE target_id=? AND account=?{place}" + (" AND kind=?" if kind else ""), (sid, tid, account, *args, *([kind] if kind else [])))
            db.executemany("INSERT OR REPLACE INTO resources(org_id, target_id, cloud, account, account_name, region, kind, rid, name, tags, here, first_seen, scan_id, used_state, used_at, used_note, created, size, size_note, act_at, act_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           [(org, tid, target["kind"], account, name, x.region, x.kind, x.rid, x.name[:300], json.dumps(x.tags or {}, sort_keys=True), int(x.here), old.get(x.rid, now), sid, *(x.use or ("", None, "")), x.created, x.size, x.size_note, *(x.act or (None, ""))) for x in found[:left]])
            if len(found) > left:
                db.execute("INSERT INTO resource_errors(org_id, target_id, account, account_name, region, kind, error) VALUES (?,?,?,?,?,'',?)", (org, tid, account, name, region, f"Only the first {MOST:,} resources of this account are kept."))
            left = max(0, left - len(found))
        db.execute("DELETE FROM resources WHERE target_id=? AND account=? AND scan_id<>?", (tid, account, sid))


def rows(store, org: dict, target: int | None = None, account: str = "", kind: str = "", text: str = "") -> list[dict]:
    """Resources with their tags, and what is missing."""
    where, args = "org_id=?", [org["id"]]
    for column, value in (("target_id", target), ("account", account), ("kind", kind)):
        if value:
            where, args = f"{where} AND {column}=?", [*args, value]
    wanted, out = rules(store, org), []
    for r in store.all(f"SELECT id, target_id, cloud, account, account_name, region, kind, rid, name, tags, here, used_state, used_at, used_note, act_at, act_note, created, size, size_note FROM resources WHERE {where} ORDER BY account_name, kind, name, id", *args):
        if text and text.lower() not in (r["name"] + " " + r["rid"] + " " + r["tags"]).lower():
            continue
        r["tags"] = json.loads(r["tags"])
        r["missing"], r["wrong"] = judge(r["tags"], wanted, r["cloud"])
        out.append(r)
    return out


def facts(store, org: int, found: list[dict]) -> dict[int, dict]:
    """finding id -> what the inventory knows about its resource. Checks name it in full, or only by the last part."""
    there: dict[tuple, dict[str, dict]] = {}
    for at in {(f["target_id"], f["account"]) for f in found}:
        want, mine = {f["resource"] for f in found if (f["target_id"], f["account"]) == at}, {}
        for r in store.all("SELECT rid, kind, created, size, size_note FROM resources WHERE org_id=? AND target_id=? AND account=?", org, *at):
            for name in (r["rid"], r["rid"].rsplit("/", 1)[-1], r["rid"].rsplit(":", 1)[-1]):
                if name in want:
                    mine.setdefault(name, []).append(r)
        there[at] = {name: rows[0] for name, rows in mine.items() if len({r["rid"] for r in rows}) == 1}  # a name that two resources have says nothing
    return {f["id"]: {"target_id": f["target_id"], **r} for f in found if (r := there[f["target_id"], f["account"]].get(f["resource"]))}


def unused(r: dict, want: str) -> bool:
    """Whether a resource fits a choice: now, idle, unknown, or a number of days without use."""
    if want in ("now", "idle"):
        return r["used_state"] == want if want == "now" else r["used_state"] in ("idle", "never")
    if want == "unknown":
        return not r["used_state"]
    return r["used_state"] == "never" and not r["used_at"] or r["used_state"] in ("used", "never") and bool(r["used_at"]) and r["used_at"] < time.time() - int(want) * 86400


def own_tags(tags: dict[str, str]) -> dict[str, str]:
    """Without those that the clouds set themselves."""
    return {k: v for k, v in tags.items() if not k.lower().startswith(("aws:", "goog-", "hidden-"))}


def overview(found: list[dict], wanted: list[dict]) -> dict[str, Any]:
    by_key, wrong, kinds, accounts, keys = Counter(), Counter(), {}, {}, {}
    tagged = complete = count = 0
    for r in found:
        own = own_tags(r["tags"])
        tagged += bool(own)
        count += len(own)
        complete += not r["missing"] and not r["wrong"]
        by_key.update(r["missing"])
        wrong.update(r["wrong"])
        for group, k, name in ((kinds, (r["cloud"], r["kind"]), r["kind"]), (accounts, (r["target_id"], r["account"]), r["account_name"])):
            g = group.setdefault(k, {"name": name, "n": 0, "missing": 0, "untagged": 0})
            g["n"] += 1
            g["missing"] += bool(r["missing"])
            g["untagged"] += not own
        for k, v in own.items():
            keys.setdefault(k, Counter())[v] += 1
    most = lambda g: -g["n"]  # noqa: E731
    return {"resources": len(found), "tagged": tagged, "attached": count, "complete": complete, "missing": sum(bool(r["missing"]) for r in found), "by_hand": sum(bool(r["missing"]) and not r["here"] for r in found),
            "rules": [{**r, "missing": by_key[r["key"]], "wrong": wrong[r["key"]]} for r in wanted],
            "kinds": sorted(({"cloud": c, **g} for (c, _), g in kinds.items()), key=most), "accounts": sorted(({"target_id": t, "account": a, **g} for (t, a), g in accounts.items()), key=most),
            "keys": [{"key": k, "n": sum(c.values()), "values": len(c), "examples": [v for v, _ in c.most_common(3)]} for k, c in sorted(keys.items(), key=lambda kv: -sum(kv[1].values()))[:40]]}
