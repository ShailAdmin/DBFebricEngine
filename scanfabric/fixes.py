"""Fixes that an admin can run from the console, in AWS accounts only.

Only this and tagging.py can change anything, and both are kept small on purpose:
- It works with a role of its own, ScanFabricFix. The role that scans can still only read.
- Each account is off until an admin of the customer turns it on.
- A session may only make the one changing call of its fix. The session policy and the client both see to that.
- Only fixes that delete nothing, interrupt nothing and can be turned back are here. Everything else stays an instruction.
- Left out as well: fixes whose permission could do much more harm than the fix does good, such as rds:ModifyDBInstance,
  which can also change a password, and cloudtrail:UpdateTrail, which can also send the logs elsewhere."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from botocore.exceptions import BotoCoreError, ClientError

from . import aws
from .providers import Problem
from .savings import as_gp3, disk

ROLE = "ScanFabricFix"


@dataclass(frozen=True)
class Plan:
    operation: str              # as boto3 calls it
    params: dict[str, Any]
    before: str
    after: str


@dataclass(frozen=True)
class Fix:
    id: str
    service: str
    title: str
    operation: str              # as AWS calls it. The only change the session may make
    allow: tuple[str, ...]      # IAM actions for the change
    reads: tuple[str, ...]      # and for looking before and after
    undo: str
    note: str
    look: Callable[[Any, dict], Plan | None] = field(repr=False)  # None when there is nothing to fix any more


ALL: dict[str, Fix] = {}


def fix(id: str, service: str, operation: str, title: str, *, allow: str, reads: str, undo: str, note: str = ""):
    def add(look):
        ALL[id] = Fix(id, service, title, operation, tuple(allow.split()), tuple(reads.split()), undo, note, look)
        return look
    return add


@fix("ebs-default", "ec2", "EnableEbsEncryptionByDefault", "Encrypt new disks by default", allow="ec2:EnableEbsEncryptionByDefault", reads="ec2:GetEbsEncryptionByDefault",
     undo="In EC2, open Data protection and security under Account attributes, and turn it off.", note="Disks that exist already do not change. It costs nothing extra.")
def ebs_default(c, f):
    return None if c.get_ebs_encryption_by_default()["EbsEncryptionByDefault"] else Plan("enable_ebs_encryption_by_default", {}, "New disks are not encrypted unless somebody asks for it.", "Every new disk in this region is encrypted.")


@fix("ebs-block-public", "ec2", "EnableSnapshotBlockPublicAccess", "Block new public sharing of snapshots", allow="ec2:EnableSnapshotBlockPublicAccess", reads="ec2:GetSnapshotBlockPublicAccessState",
     undo="In EC2, open Data protection and security under Account attributes, and turn it off.", note="Snapshots that are public already stay public, so nobody loses access.")
def block_public(c, f):
    return Plan("enable_snapshot_block_public_access", {"State": "block-new-sharing"}, "Anyone who may share snapshots can make them public.", "No further snapshot in this region can be made public.") if c.get_snapshot_block_public_access_state()["State"] == "unblocked" else None


@fix("s3-bucket-block", "s3", "PutPublicAccessBlock", "Block public access to the bucket", allow="s3:PutBucketPublicAccessBlock", reads="s3:GetBucketPublicAccessBlock s3:GetBucketPolicyStatus s3:GetBucketAcl s3:GetBucketWebsite",
     undo="In S3, open the bucket, then Permissions, and edit Block public access.", note="It is only offered for buckets that are not public now, so no visitor loses access.")
def bucket_block(c, f):
    name, keys = f["name"], ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")

    def ask(call, *absent):
        try:
            return call(Bucket=name)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in absent:
                return {}
            raise
    now = ask(c.get_public_access_block, "NoSuchPublicAccessBlockConfiguration").get("PublicAccessBlockConfiguration") or {}
    if all(now.get(k) for k in keys):
        return None
    public = (ask(c.get_bucket_policy_status, "NoSuchBucketPolicy").get("PolicyStatus") or {}).get("IsPublic")
    open_to = [g for g in c.get_bucket_acl(Bucket=name)["Grants"] if g["Grantee"].get("URI", "").endswith(("/AllUsers", "/AuthenticatedUsers"))]
    if public or open_to or ask(c.get_bucket_website, "NoSuchWebsiteConfiguration"):
        raise Problem("This bucket is public or serves a website, so blocking it could take something offline. Follow the steps by hand after you checked who uses it.")
    on = [k for k in keys if now.get(k)]
    return Plan("put_public_access_block", {"Bucket": name, "PublicAccessBlockConfiguration": dict.fromkeys(keys, True)}, f"On: {', '.join(on) or 'none of the four settings'}.", "All four settings of Block public access are on.")


@fix("kms-rotation", "kms", "EnableKeyRotation", "Renew the key every year", allow="kms:EnableKeyRotation", reads="kms:GetKeyRotationStatus",
     undo="In KMS, open the key, then Key material and rotation, and turn it off.", note="Your data and applications do not notice. AWS charges about $1 a month more after the first and second rotation. The key's own policy has to allow it.")
def rotation(c, f):
    return None if c.get_key_rotation_status(KeyId=f["resource"])["KeyRotationEnabled"] else Plan("enable_key_rotation", {"KeyId": f["resource"]}, "The key is never renewed.", "KMS renews the key every year.")


@fix("dynamodb-recovery", "dynamodb", "UpdateContinuousBackups", "Turn on point-in-time recovery", allow="dynamodb:UpdateContinuousBackups", reads="dynamodb:DescribeContinuousBackups",
     undo="In DynamoDB, open the table, then Backups, and turn it off.", note="AWS charges for it by the size of the table, about $0.20 for each GB and month in us-east-1.")
def recovery(c, f):
    now = c.describe_continuous_backups(TableName=f["name"])["ContinuousBackupsDescription"].get("PointInTimeRecoveryDescription") or {}
    return None if now.get("PointInTimeRecoveryStatus") == "ENABLED" else Plan("update_continuous_backups", {"TableName": f["name"], "PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": True}}, "Point-in-time recovery is off.", "The table can be restored to any second of the last 35 days.")


@fix("dynamodb-deletion", "dynamodb", "UpdateTable", "Protect the table from deletion", allow="dynamodb:UpdateTable", reads="dynamodb:DescribeTable",
     undo="In DynamoDB, open the table, then Additional settings, and turn deletion protection off.", note="Programs that delete and create this table again will fail until it is off.")
def table_deletion(c, f):
    return None if c.describe_table(TableName=f["name"])["Table"].get("DeletionProtectionEnabled") else Plan("update_table", {"TableName": f["name"], "DeletionProtectionEnabled": True}, "Deletion protection is off.", "Deletion protection is on.")


@fix("elb-deletion", "elbv2", "ModifyLoadBalancerAttributes", "Protect the load balancer from deletion", allow="elasticloadbalancing:ModifyLoadBalancerAttributes", reads="elasticloadbalancing:DescribeLoadBalancerAttributes",
     undo="In EC2, open the load balancer, then Attributes, and turn deletion protection off.", note="Tools that delete this load balancer, such as CloudFormation or Terraform, will fail until it is off.")
def balancer_deletion(c, f):
    now = {a["Key"]: a["Value"] for a in c.describe_load_balancer_attributes(LoadBalancerArn=f["resource"])["Attributes"]}
    return None if now.get("deletion_protection.enabled") == "true" else Plan("modify_load_balancer_attributes", {"LoadBalancerArn": f["resource"], "Attributes": [{"Key": "deletion_protection.enabled", "Value": "true"}]}, "Deletion protection is off.", "Deletion protection is on.")


@fix("ecr-scan", "ecr", "PutImageScanningConfiguration", "Scan images when they are pushed", allow="ecr:PutImageScanningConfiguration", reads="ecr:DescribeRepositories",
     undo="In ECR, edit the repository and turn off scan on push.", note="Basic scanning costs nothing.")
def ecr_scan(c, f):
    now = c.describe_repositories(repositoryNames=[f["name"]])["repositories"][0]
    return None if now["imageScanningConfiguration"].get("scanOnPush") else Plan("put_image_scanning_configuration", {"repositoryName": f["name"], "imageScanningConfiguration": {"scanOnPush": True}}, "Images are not scanned.", "Every image is scanned when it is pushed.")


@fix("disk-gp2", "ec2", "ModifyVolume", "Change the disk from gp2 to gp3", allow="ec2:ModifyVolume", reads="ec2:DescribeVolumes",
     undo="In EC2, modify the volume and choose gp2 again, once this change is complete.", note="The disk stays usable and at least as fast. The change can take hours, and AWS allows four changes of a disk in 24 hours. On old server types AWS may refuse.")
def to_gp3(c, f):
    v = c.describe_volumes(VolumeIds=[f["resource"]])["Volumes"][0]
    if v["VolumeType"] != "gp2":
        return None
    to = as_gp3(v)
    return Plan("modify_volume", {"VolumeId": f["resource"], **to}, f"{v['Size']} GB gp2, about ${disk(v):.2f} a month.", f"{v['Size']} GB gp3 with {to['Iops']} IOPS and {to['Throughput']} MiB/s, about ${disk({**v, **to}):.2f} a month.")


ACTIONS = sorted({a for f in ALL.values() for a in f.allow + f.reads})


def _session(base, account: str, external_id: str, f: Fix | None):
    """A session that can look, and make the one change of this fix."""
    return _enter(base, account, external_id, [*f.allow, *f.reads] if f else ["sts:GetCallerIdentity"], f.operation if f else "")


def tag_session(base, account: str, external_id: str, actions: list[str]):
    """For tagging.py: a session that can look at tags and add some."""
    return _enter(base, account, external_id, actions, "TagResources")


def _enter(base, account: str, external_id: str, actions: list[str], operation: str):
    policy = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": actions, "Resource": "*"}]}, separators=(",", ":"))
    c = aws._client(base, "sts", aws.HOME).assume_role(RoleArn=f"arn:aws:iam::{account}:role/{ROLE}", RoleSessionName="scan-fabric-fix", ExternalId=external_id, DurationSeconds=900, Policy=policy)["Credentials"]
    return aws.changing_session(c, operation)


def words(exc: Exception) -> str:
    if isinstance(exc, ClientError):
        if exc.operation_name == "AssumeRole":
            return f"The role {ROLE} is missing in this account, because the stack was not updated with AllowFixes set to Yes, or it does not trust this service, or this service's own role may not use it yet."
        return f"AWS refused: {exc.response['Error'].get('Message') or exc.response['Error'].get('Code')}"[:400]
    return f"AWS could not be reached: {str(exc)[:200]}"


def ready(config: dict, secrets: dict, external_id: str, account: str) -> None:
    """Check that the role for fixes is there, and that nobody else can use it through this service."""
    try:
        base, _ = aws.enter(config, secrets, external_id)
        if aws.who(_session(base, account, external_id, None))["Account"] != account:
            raise Problem("AWS answered for another account.")
    except (ClientError, BotoCoreError) as exc:
        raise Problem(words(exc)) from None
    aws._refuse_open_role(base, {"account_id": account, "role": ROLE})


class Job:
    """One fix for one finding: look, show, run, look again."""

    def __init__(self, config: dict, secrets: dict, external_id: str, which: str, row: dict):
        self.fix, self.row = ALL[which], row
        self.region = row["region"] if row["region"] != "global" else aws.HOME
        try:
            base, _ = aws.enter(config, secrets, external_id)
            self.client = aws._client(_session(base, row["account"], external_id, self.fix), self.fix.service, self.region)
        except (ClientError, BotoCoreError) as exc:
            raise Problem(words(exc)) from None

    def look(self) -> Plan | None:
        try:
            return self.fix.look(self.client, self.row)
        except LookupError:
            raise Problem("AWS does not know this resource any more. Scan again.") from None
        except (ClientError, BotoCoreError) as exc:
            raise Problem(words(exc)) from None

    def shown(self, plan: Plan) -> dict:
        call = {"service": self.fix.service, "operation": self.fix.operation, "region": self.region, "parameters": plan.params}
        return {"title": self.fix.title, "before": plan.before, "after": plan.after, "undo": self.fix.undo, "note": self.fix.note, "call": call,
                "seal": hashlib.sha256(json.dumps([self.row["account"], call, plan.before], sort_keys=True).encode()).hexdigest()}

    def run(self, plan: Plan) -> bool:
        """Make the change. True when AWS already shows it."""
        try:
            getattr(self.client, plan.operation)(**plan.params)
        except (ClientError, BotoCoreError) as exc:
            raise Problem(words(exc)) from None
        for wait in (0, 1, 2, 3):
            time.sleep(wait)
            try:
                if self.look() is None:
                    return True
            except Problem:
                pass  # the change went through, only looking again did not
        return False
