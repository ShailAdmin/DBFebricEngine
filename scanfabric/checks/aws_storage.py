"""AWS: buckets, databases and other places that hold data."""

from __future__ import annotations

import json

from . import bad, check, good
from .policy import as_list, everybody, public, statements

A, D, M = "Storage", "Databases", "Messages and secrets"
S3 = "https://docs.aws.amazon.com/AmazonS3/latest/userguide/"
RDS = "https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/"


def bucket_get(p, b: dict, op: str, *absent: str, **kw) -> dict | None:
    """Ask about a bucket in its own region. None when that setting was never made."""
    try:
        return p.get("s3", op, region=b["region"], Bucket=b["Name"], **kw)
    except p.Failed as exc:
        if exc.code in absent:
            return None
        raise


def bucket_policy(p, b: dict):
    got = bucket_get(p, b, "get_bucket_policy", "NoSuchBucketPolicy")
    return json.loads(got["Policy"]) if got else {}


def blocks(c: dict | None) -> bool:
    return bool(c) and all(c.get(k) for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"))


def account_block(p) -> dict | None:
    try:
        return p.get("s3control", "get_public_access_block", AccountId=p.account)["PublicAccessBlockConfiguration"]
    except p.Failed as exc:
        if exc.code != "NoSuchPublicAccessBlockConfiguration":
            raise
        return None


@check("s3-account-block", "The account blocks public access to all buckets", "high", A, scope="account", cis="3.1.4", aws="S3.1",
       why="This one setting keeps every bucket private, also the ones somebody creates later.",
       fix=["Make sure no website or download is served straight from a bucket. Put CloudFront in front of those first.", "In S3, open Block Public Access settings for this account and turn on all four."],
       cli="aws s3control put-public-access-block --account-id {account} --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true",
       link=S3 + "configuring-block-public-access-account.html")
def s3_account(p):
    yield good(p.account) if blocks(account_block(p)) else bad(p.account, "Not all four settings are on for the account.")


@check("s3-bucket-block", "Every bucket blocks public access", "medium", A, scope="account", cis="3.1.4", aws="S3.8",
       why="A bucket without this setting becomes public as soon as somebody adds the wrong policy or access list.",
       fix=["In S3, open the bucket, then Permissions.", "Edit Block public access and turn on all four settings."],
       cli="aws s3api put-public-access-block --bucket {name} --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true",
       link=S3 + "access-control-block-public-access.html")
def s3_block(p):
    for b in p.buckets():
        got = bucket_get(p, b, "get_public_access_block", "NoSuchPublicAccessBlockConfiguration")
        yield good(b["arn"], b["Name"]) if blocks(got and got["PublicAccessBlockConfiguration"]) else bad(b["arn"], "Not all four settings are on for this bucket.", b["Name"])


@check("s3-public", "No bucket is public", "critical", A, scope="account", cis="2.21~", aws="S3.2 S3.3",
       why="Anybody on the internet can reach what is in a public bucket. This is how most cloud data leaks happen.",
       fix=["Look at what is in the bucket, and who needs it.", "Remove the policy statement or access list entry for everyone, and turn on Block public access.",
            "If the files are meant for the public, serve them through CloudFront with origin access control."],
       cli="aws s3api get-bucket-policy --bucket {name}\naws s3api get-bucket-acl --bucket {name}", link=S3 + "access-control-block-public-access.html")
def s3_public(p):
    whole = account_block(p) or {}
    for b in p.buckets():
        got = bucket_get(p, b, "get_public_access_block", "NoSuchPublicAccessBlockConfiguration")
        own = (got or {}).get("PublicAccessBlockConfiguration") or {}
        how = []
        if not (whole.get("RestrictPublicBuckets") or own.get("RestrictPublicBuckets")) and (acts := public(bucket_policy(p, b))):
            how.append(f"its policy allows everybody {', '.join(sorted(set(acts))[:4])}")
        if not (whole.get("IgnorePublicAcls") or own.get("IgnorePublicAcls")):
            for g in bucket_get(p, b, "get_bucket_acl")["Grants"]:
                if g["Grantee"].get("URI", "").endswith(("/global/AllUsers", "/global/AuthenticatedUsers")):
                    how.append(f"its access list gives everybody {g['Permission'].lower().replace('_', ' ')}")
        yield bad(b["arn"], "; ".join(how).capitalize() + ".", b["Name"]) if how else good(b["arn"], b["Name"])


@check("s3-tls", "Buckets refuse requests without encryption", "medium", A, scope="account", cis="3.1.1", aws="S3.5",
       why="Without this rule, a program that uses plain HTTP sends files and signatures in the clear.",
       fix=["In S3, open the bucket, then Permissions, and edit the bucket policy.", "Add a statement that denies s3:* to everybody when aws:SecureTransport is false, for the bucket and everything in it.",
            "Keep the statements that are already there."],
       link=S3 + "example-bucket-policies.html#example-bucket-policies-HTTP-HTTPS")
def s3_tls(p):
    for b in p.buckets():
        def denies(s):
            tests = {k.lower(): [str(v).lower() for v in as_list(vs)] for op, t in (s.get("Condition") or {}).items() if op.lower().startswith("bool") for k, vs in t.items()}
            return s.get("Effect") == "Deny" and everybody(s.get("Principal")) and tests.get("aws:securetransport") == ["false"] and any(a in ("*", "s3:*") for a in as_list(s.get("Action"))) \
                and any(str(r) in ("*", b["arn"] + "/*") for r in as_list(s.get("Resource")))
        yield good(b["arn"], b["Name"]) if any(denies(s) for s in statements(bucket_policy(p, b))) else bad(b["arn"], "The bucket policy does not refuse plain HTTP.", b["Name"])


@check("s3-mfa-delete", "Deleting versions for good needs a second factor", "low", A, scope="account", cis="3.1.2",
       why="With a stolen key an attacker can delete files and their old versions. MFA delete stops the second part.",
       fix=["Turn on versioning for the bucket.", "Only the root user can turn on MFA delete, and only with the command line. It gets in the way of lifecycle rules, so use it for buckets with records you must keep, and accept this finding for the others."],
       cli="aws s3api put-bucket-versioning --bucket {name} --versioning-configuration Status=Enabled,MFADelete=Enabled --mfa 'arn:aws:iam::{account}:mfa/root-account-mfa-device CODE'", link=S3 + "MultiFactorAuthenticationDelete.html")
def s3_mfa(p):
    for b in p.buckets():
        yield good(b["arn"], b["Name"]) if bucket_get(p, b, "get_bucket_versioning").get("MFADelete") == "Enabled" else bad(b["arn"], "MFA delete is off.", b["Name"])


@check("s3-versioning", "Buckets keep earlier versions of files", "low", A, scope="account",
       why="Versioning lets you bring back a file that was overwritten, deleted or encrypted by ransomware.",
       fix=["In S3, open the bucket, then Properties, and turn on Bucket Versioning.", "Add a lifecycle rule that removes old versions after a time you choose, to limit the cost."],
       cli="aws s3api put-bucket-versioning --bucket {name} --versioning-configuration Status=Enabled", link=S3 + "Versioning.html")
def s3_versions(p):
    for b in p.buckets():
        yield good(b["arn"], b["Name"]) if bucket_get(p, b, "get_bucket_versioning").get("Status") == "Enabled" else bad(b["arn"], "Versioning is off.", b["Name"])


@check("s3-access-log", "Buckets log who reads and writes them", "low", A, scope="account", aws="S3.9",
       why="After a leak, these logs are how you find out what was taken.",
       fix=["Choose a separate bucket for logs.", "In S3, open the bucket, then Properties, and turn on Server access logging."], link=S3 + "enable-server-access-logging.html")
def s3_logs(p):
    for b in p.buckets():
        yield good(b["arn"], b["Name"]) if bucket_get(p, b, "get_bucket_logging").get("LoggingEnabled") else bad(b["arn"], "Server access logging is off.", b["Name"])


@check("s3-acl", "Buckets do not use access lists", "low", A, scope="account", aws="S3.12",
       why="Access lists are an old, second way to give access beside policies, and they are easy to overlook.",
       fix=["In S3, open the bucket, then Permissions, and look at the access list. Move what is still needed into the bucket policy.", "Edit Object Ownership and choose ACLs disabled."],
       cli="aws s3api put-bucket-ownership-controls --bucket {name} --ownership-controls 'Rules=[{{ObjectOwnership=BucketOwnerEnforced}}]'", link=S3 + "about-object-ownership.html")
def s3_acl(p):
    for b in p.buckets():
        got = bucket_get(p, b, "get_bucket_ownership_controls", "OwnershipControlsNotFoundError")
        rules = got["OwnershipControls"]["Rules"] if got else []
        yield good(b["arn"], b["Name"]) if any(r["ObjectOwnership"] == "BucketOwnerEnforced" for r in rules) else bad(b["arn"], "Access lists are still in use.", b["Name"])


@check("macie", "Macie looks for personal data in buckets", "low", A, cis="3.1.3~", aws="Macie.1",
       why="Macie finds things like card numbers and passwords in files, so you know which buckets need care. It is a paid service. Only regions with buckets are checked.",
       fix=["Open Amazon Macie in this region and choose Get started.", "Look at the estimated cost, then turn on automated discovery."], cli="aws macie2 enable-macie --region {region}",
       link="https://docs.aws.amazon.com/macie/latest/user/getting-started.html")
def macie(p):
    if not any(b["region"] == p.region for b in p.whole.buckets()):
        return
    try:
        on = p.get("macie2", "get_macie_session").get("status") == "ENABLED"
    except p.Failed as exc:
        if "not enabled" not in str(exc):
            raise
        on = False
    yield good(p.region) if on else bad(p.region, "Macie is off in this region, which has buckets.")


# ---- relational databases -----------------------------------------------------
OTHERS = ("docdb", "neptune")


def instances(p) -> list[dict]:
    return [d for d in p.all("rds", "describe_db_instances", "DBInstances") if d["Engine"] not in OTHERS]


def clusters(p, *engines: str) -> list[dict]:
    return [c for c in p.all("rds", "describe_db_clusters", "DBClusters") if (c["Engine"] in engines if engines else c["Engine"] not in OTHERS)]


@check("rds-encryption", "Databases are encrypted", "high", D, cis="3.2.1", aws="RDS.3 RDS.27",
       why="Encryption protects the disks, snapshots and copies of the database. It cannot be turned on later for an existing one.",
       fix=["Take a snapshot of the database.", "Copy the snapshot and choose a KMS key for the copy.", "Restore a new database from the copy, move the applications to it, and delete the old one."],
       cli="aws rds copy-db-snapshot --region {region} --source-db-snapshot-identifier SNAPSHOT --target-db-snapshot-identifier SNAPSHOT-encrypted --kms-key-id alias/aws/rds", link=RDS + "Overview.Encryption.html")
def rds_encryption(p):
    for d in instances(p):
        yield good(d["DBInstanceArn"], d["DBInstanceIdentifier"]) if d["StorageEncrypted"] else bad(d["DBInstanceArn"], "The storage is not encrypted.", d["DBInstanceIdentifier"])
    for c in clusters(p):
        yield good(c["DBClusterArn"], c["DBClusterIdentifier"]) if c["StorageEncrypted"] else bad(c["DBClusterArn"], "The cluster's storage is not encrypted.", c["DBClusterIdentifier"])


@check("rds-upgrades", "Databases install minor updates by themselves", "medium", D, cis="3.2.2", aws="RDS.13",
       why="Minor versions bring security fixes for the database engine.",
       fix=["In RDS, choose the database and Modify.", "Under Maintenance, turn on auto minor version upgrade, and pick a quiet maintenance window."],
       cli="aws rds modify-db-instance --region {region} --db-instance-identifier {name} --auto-minor-version-upgrade --apply-immediately", link=RDS + "USER_UpgradeDBInstance.Upgrading.html")
def rds_upgrades(p):
    for d in instances(p):
        yield good(d["DBInstanceArn"], d["DBInstanceIdentifier"]) if d["AutoMinorVersionUpgrade"] else bad(d["DBInstanceArn"], "Automatic minor upgrades are off.", d["DBInstanceIdentifier"])


@check("rds-public", "Databases have no public address", "critical", D, cis="3.2.3", aws="RDS.2",
       why="A database with a public address is found and attacked with password guesses within hours.",
       fix=["Make sure the applications reach the database from inside the VPC, or through a VPN.", "In RDS, choose Modify, then Connectivity, and choose Not publicly accessible.", "Also check that its security group only lets those applications in."],
       cli="aws rds modify-db-instance --region {region} --db-instance-identifier {name} --no-publicly-accessible --apply-immediately", link=RDS + "USER_VPC.WorkingWithRDSInstanceinaVPC.html")
def rds_public(p):
    for d in instances(p):
        yield bad(d["DBInstanceArn"], "The database has a public address.", d["DBInstanceIdentifier"]) if d["PubliclyAccessible"] else good(d["DBInstanceArn"], d["DBInstanceIdentifier"])


@check("rds-multi-az", "Databases have a standby in another zone", "medium", D, cis="3.2.4", aws="RDS.5 RDS.15",
       why="Without a standby, trouble in one data centre or a maintenance restart takes the database offline. A standby roughly doubles the cost, so accept this finding for test databases.",
       fix=["In RDS, choose the database and Modify.", "Choose a Multi-AZ deployment, and apply it in a quiet hour. For Aurora, add a reader in another zone."],
       cli="aws rds modify-db-instance --region {region} --db-instance-identifier {name} --multi-az", link=RDS + "Concepts.MultiAZ.html")
def rds_multi(p):
    for d in instances(p):
        if not d.get("DBClusterIdentifier") and not d.get("ReadReplicaSourceDBInstanceIdentifier"):
            yield good(d["DBInstanceArn"], d["DBInstanceIdentifier"]) if d["MultiAZ"] else bad(d["DBInstanceArn"], "Runs in a single zone.", d["DBInstanceIdentifier"])
    for c in clusters(p):
        yield good(c["DBClusterArn"], c["DBClusterIdentifier"]) if c.get("MultiAZ") else bad(c["DBClusterArn"], "The cluster runs in a single zone.", c["DBClusterIdentifier"])


@check("rds-deletion", "Databases cannot be deleted by accident", "medium", D, cis="3.2.5", aws="RDS.7 RDS.8",
       why="With deletion protection on, somebody has to turn it off first, so a wrong click or script does not remove the database.",
       fix=["In RDS, choose the database and Modify.", "Turn on deletion protection."],
       cli="aws rds modify-db-instance --region {region} --db-instance-identifier {name} --deletion-protection --apply-immediately", link=RDS + "USER_DeleteInstance.html")
def rds_deletion(p):
    for d in instances(p):
        if not d.get("DBClusterIdentifier"):
            yield good(d["DBInstanceArn"], d["DBInstanceIdentifier"]) if d["DeletionProtection"] else bad(d["DBInstanceArn"], "Deletion protection is off.", d["DBInstanceIdentifier"])
    for c in clusters(p):
        yield good(c["DBClusterArn"], c["DBClusterIdentifier"]) if c["DeletionProtection"] else bad(c["DBClusterArn"], "Deletion protection of the cluster is off.", c["DBClusterIdentifier"])


@check("rds-backups", "Databases keep backups for at least 7 days", "high", D, aws="RDS.11 RDS.50",
       why="Automatic backups let you go back to any minute. With too few days, a mistake found after a long weekend cannot be undone.",
       fix=["In RDS, choose the database and Modify.", "Set the backup retention period to 7 days or more."],
       cli="aws rds modify-db-instance --region {region} --db-instance-identifier {name} --backup-retention-period 7 --apply-immediately", link=RDS + "USER_WorkingWithAutomatedBackups.html")
def rds_backups(p):
    for d in instances(p):
        if not d.get("DBClusterIdentifier") and not d.get("ReadReplicaSourceDBInstanceIdentifier"):
            n = d["BackupRetentionPeriod"]
            yield good(d["DBInstanceArn"], d["DBInstanceIdentifier"]) if n >= 7 else bad(d["DBInstanceArn"], f"Backups are kept for {n} days." if n else "Automatic backups are off.", d["DBInstanceIdentifier"])
    for c in clusters(p):
        n = c["BackupRetentionPeriod"]
        yield good(c["DBClusterArn"], c["DBClusterIdentifier"]) if n >= 7 else bad(c["DBClusterArn"], f"Backups are kept for {n} days.", c["DBClusterIdentifier"])


@check("rds-public-snapshot", "No database snapshot is public", "critical", D, aws="RDS.1",
       why="Anybody with an AWS account can restore a public snapshot and read the whole database.",
       fix=["In RDS, open Snapshots and the snapshot, then Actions and Share snapshot.", "Choose Private.", "Treat the passwords and personal data in it as leaked."],
       cli="aws rds modify-db-snapshot-attribute --region {region} --db-snapshot-identifier {name} --attribute-name restore --values-to-remove all", link=RDS + "USER_ShareSnapshot.html")
def rds_snapshots(p):
    mine = f":{p.account}:"
    for s in p.all("rds", "describe_db_snapshots", "DBSnapshots", SnapshotType="manual"):
        got = p.get("rds", "describe_db_snapshot_attributes", DBSnapshotIdentifier=s["DBSnapshotIdentifier"])["DBSnapshotAttributesResult"]["DBSnapshotAttributes"]
        open_ = any(a["AttributeName"] == "restore" and "all" in a["AttributeValues"] for a in got)
        yield bad(s["DBSnapshotArn"], "Every AWS account can restore this snapshot.", s["DBSnapshotIdentifier"]) if open_ else good(s["DBSnapshotArn"], s["DBSnapshotIdentifier"])
    for s in p.all("rds", "describe_db_cluster_snapshots", "DBClusterSnapshots", SnapshotType="manual"):
        if mine not in s["DBClusterSnapshotArn"]:
            continue
        got = p.get("rds", "describe_db_cluster_snapshot_attributes", DBClusterSnapshotIdentifier=s["DBClusterSnapshotIdentifier"])["DBClusterSnapshotAttributesResult"]["DBClusterSnapshotAttributes"]
        open_ = any(a["AttributeName"] == "restore" and "all" in a["AttributeValues"] for a in got)
        yield bad(s["DBClusterSnapshotArn"], "Every AWS account can restore this snapshot.", s["DBClusterSnapshotIdentifier"]) if open_ else good(s["DBClusterSnapshotArn"], s["DBClusterSnapshotIdentifier"])


# ---- other stores ---------------------------------------------------------------
@check("docdb-encryption", "DocumentDB and Neptune clusters are encrypted", "high", D, aws="DocumentDB.1 Neptune.1",
       why="Encryption protects the disks and snapshots, and can only be chosen when the cluster is created.",
       fix=["Take a snapshot of the cluster.", "Restore it as a new cluster with a KMS key, move the applications, and delete the old one."], link="https://docs.aws.amazon.com/documentdb/latest/developerguide/encryption-at-rest.html")
def docdb(p):
    for c in clusters(p, *OTHERS):
        yield good(c["DBClusterArn"], c["DBClusterIdentifier"]) if c["StorageEncrypted"] else bad(c["DBClusterArn"], "The cluster's storage is not encrypted.", c["DBClusterIdentifier"])


@check("efs-encryption", "Shared file systems are encrypted", "high", A, cis="3.3.1", aws="EFS.1 EFS.8",
       why="Encryption protects the files on AWS disks and in backups. It cannot be turned on later.",
       fix=["Create a new encrypted file system.", "Copy the files with AWS DataSync, change the mounts, and delete the old one."],
       cli="aws efs create-file-system --region {region} --encrypted --performance-mode generalPurpose", link="https://docs.aws.amazon.com/efs/latest/ug/encryption-at-rest.html")
def efs(p):
    for f in p.all("efs", "describe_file_systems", "FileSystems"):
        yield good(f["FileSystemArn"], f.get("Name") or f["FileSystemId"]) if f.get("Encrypted") else bad(f["FileSystemArn"], "The file system is not encrypted.", f.get("Name") or f["FileSystemId"])


def tables(p) -> list[dict]:
    return [p.get("dynamodb", "describe_table", TableName=n)["Table"] for n in p.all("dynamodb", "list_tables", "TableNames")]


@check("dynamodb-recovery", "DynamoDB tables can go back in time", "medium", D, aws="DynamoDB.2",
       why="Point-in-time recovery undoes a faulty program that deleted or overwrote records.",
       fix=["In DynamoDB, open the table, then Backups.", "Turn on point-in-time recovery."],
       cli="aws dynamodb update-continuous-backups --region {region} --table-name {name} --point-in-time-recovery-specification PointInTimeRecoveryEnabled=true",
       link="https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Point-in-time-recovery.html")
def dynamo_recovery(p):
    for t in tables(p):
        c = p.get("dynamodb", "describe_continuous_backups", TableName=t["TableName"])["ContinuousBackupsDescription"]
        on = (c.get("PointInTimeRecoveryDescription") or {}).get("PointInTimeRecoveryStatus") == "ENABLED"
        yield good(t["TableArn"], t["TableName"]) if on else bad(t["TableArn"], "Point-in-time recovery is off.", t["TableName"])


@check("dynamodb-deletion", "DynamoDB tables cannot be deleted by accident", "low", D, aws="DynamoDB.6",
       why="Deletion protection has to be turned off before a table can go, so a script cannot remove it by mistake.",
       fix=["In DynamoDB, open the table, then Additional settings.", "Turn on deletion protection."],
       cli="aws dynamodb update-table --region {region} --table-name {name} --deletion-protection-enabled", link="https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/WorkingWithTables.Basics.html")
def dynamo_deletion(p):
    for t in tables(p):
        yield good(t["TableArn"], t["TableName"]) if t.get("DeletionProtectionEnabled") else bad(t["TableArn"], "Deletion protection is off.", t["TableName"])


@check("redshift-public", "Redshift clusters have no public address", "critical", D, aws="Redshift.1",
       why="A data warehouse usually holds a copy of everything, and should not be reachable from the internet.",
       fix=["In Redshift, open the cluster, then Actions and Modify publicly accessible setting.", "Turn it off, and connect from inside the VPC or through a VPN."],
       cli="aws redshift modify-cluster --region {region} --cluster-identifier {name} --no-publicly-accessible", link="https://docs.aws.amazon.com/redshift/latest/mgmt/managing-clusters-vpc.html")
def redshift_public(p):
    for c in p.all("redshift", "describe_clusters", "Clusters"):
        arn = c.get("ClusterNamespaceArn") or c["ClusterIdentifier"]
        yield bad(arn, "The cluster has a public address.", c["ClusterIdentifier"]) if c["PubliclyAccessible"] else good(arn, c["ClusterIdentifier"])


@check("redshift-encryption", "Redshift clusters are encrypted", "high", D, aws="Redshift.10",
       why="Encryption protects the disks and snapshots of the data warehouse.",
       fix=["In Redshift, open the cluster, then Properties and Edit encryption.", "Choose a KMS key. The cluster stays readable while it is changed."],
       cli="aws redshift modify-cluster --region {region} --cluster-identifier {name} --encrypted", link="https://docs.aws.amazon.com/redshift/latest/mgmt/working-with-db-encryption.html")
def redshift_encryption(p):
    for c in p.all("redshift", "describe_clusters", "Clusters"):
        arn = c.get("ClusterNamespaceArn") or c["ClusterIdentifier"]
        yield good(arn, c["ClusterIdentifier"]) if c["Encrypted"] else bad(arn, "The cluster is not encrypted.", c["ClusterIdentifier"])


@check("cache-encryption", "Redis and Valkey caches are encrypted", "medium", D, aws="ElastiCache.4 ElastiCache.5",
       why="Caches often hold sessions and personal data. Encryption protects them on disk and on the network.",
       fix=["Encryption in transit can be turned on for newer engine versions with Modify. Change the applications to connect with TLS.", "For encryption at rest, make a backup and restore it as a new, encrypted cache."],
       link="https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/encryption.html")
def cache(p):
    for g in p.all("elasticache", "describe_replication_groups", "ReplicationGroups"):
        missing = [w for k, w in (("AtRestEncryptionEnabled", "at rest"), ("TransitEncryptionEnabled", "in transit")) if not g.get(k)]
        yield bad(g["ARN"], f"Not encrypted {' or '.join(missing)}.", g["ReplicationGroupId"]) if missing else good(g["ARN"], g["ReplicationGroupId"])


def domains(p) -> list[dict]:
    names = [d["DomainName"] for d in p.get("opensearch", "list_domain_names")["DomainNames"]]
    return [d for i in range(0, len(names), 5) for d in p.get("opensearch", "describe_domains", DomainNames=names[i:i + 5])["DomainStatusList"]]


@check("opensearch-private", "OpenSearch domains are inside a VPC", "critical", D, aws="Opensearch.2 ES.2",
       why="A domain with a public endpoint depends on its access policy alone. One wrong line there opens every index.",
       fix=["A public domain cannot be moved into a VPC. Create a new one with VPC access.", "Copy the indexes with a snapshot, change the applications, and delete the old domain."], link="https://docs.aws.amazon.com/opensearch-service/latest/developerguide/vpc.html")
def opensearch_private(p):
    for d in domains(p):
        yield good(d["ARN"], d["DomainName"]) if (d.get("VPCOptions") or {}).get("VPCId") else bad(d["ARN"], "The domain has a public endpoint.", d["DomainName"])


@check("opensearch-encryption", "OpenSearch domains are encrypted", "medium", D, aws="Opensearch.1 Opensearch.3",
       why="Encryption protects the indexes on disk and the traffic between the nodes.",
       fix=["In OpenSearch Service, open the domain and edit its security configuration.", "Turn on encryption at rest and node-to-node encryption. They cannot be turned off again."], link="https://docs.aws.amazon.com/opensearch-service/latest/developerguide/encryption-at-rest.html")
def opensearch_encryption(p):
    for d in domains(p):
        missing = [w for k, w in (("EncryptionAtRestOptions", "at rest"), ("NodeToNodeEncryptionOptions", "between the nodes")) if not (d.get(k) or {}).get("Enabled")]
        yield bad(d["ARN"], f"Not encrypted {' or '.join(missing)}.", d["DomainName"]) if missing else good(d["ARN"], d["DomainName"])


# ---- queues, topics, secrets and keys --------------------------------------------
@check("sqs-public", "No queue is open to everybody", "critical", M, cis="2.21~", aws="SQS.3",
       why="Anybody could read or delete the messages, or send false ones.",
       fix=["In SQS, open the queue, then Access policy.", "Name the accounts or services that need it, or add a condition on the source."],
       cli="aws sqs get-queue-attributes --region {region} --queue-url {resource} --attribute-names Policy", link="https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-security-best-practices.html")
def sqs_public(p):
    for url in p.all("sqs", "list_queues", "QueueUrls"):
        acts = public(p.queue(url).get("Policy") or "{}")
        yield bad(url, f"Its policy allows everybody {', '.join(acts[:3])}.", url.rsplit("/", 1)[1]) if acts else good(url, url.rsplit("/", 1)[1])


@check("sqs-encryption", "Queues are encrypted", "medium", M, aws="SQS.1",
       why="Messages can hold orders, names or tokens. New queues are encrypted by default, older ones may not be.",
       fix=["In SQS, open the queue and edit it.", "Turn on server-side encryption with an SQS or KMS key."],
       cli="aws sqs set-queue-attributes --region {region} --queue-url {resource} --attributes SqsManagedSseEnabled=true", link="https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-server-side-encryption.html")
def sqs_encryption(p):
    for url in p.all("sqs", "list_queues", "QueueUrls"):
        q = p.queue(url)
        yield good(url, url.rsplit("/", 1)[1]) if q.get("KmsMasterKeyId") or q.get("SqsManagedSseEnabled") == "true" else bad(url, "The queue is not encrypted.", url.rsplit("/", 1)[1])


@check("sns-public", "No topic is open to everybody", "critical", M, cis="2.21~", aws="SNS.4",
       why="Anybody could subscribe and read the messages, or publish false ones.",
       fix=["In SNS, open the topic, then Edit and Access policy.", "Name the accounts that need it, or add a condition on the source account."],
       cli="aws sns get-topic-attributes --region {region} --topic-arn {resource}", link="https://docs.aws.amazon.com/sns/latest/dg/sns-security-best-practices.html")
def sns_public(p):
    for t in p.all("sns", "list_topics", "Topics"):
        arn = t["TopicArn"]
        acts = public(p.get("sns", "get_topic_attributes", TopicArn=arn)["Attributes"].get("Policy") or "{}")
        yield bad(arn, f"Its policy allows everybody {', '.join(acts[:3])}.", arn.rsplit(":", 1)[1]) if acts else good(arn, arn.rsplit(":", 1)[1])


def own_keys(p) -> list[dict]:
    keys = [p.get("kms", "describe_key", KeyId=k["KeyId"])["KeyMetadata"] for k in p.all("kms", "list_keys", "Keys")]
    return [k for k in keys if k["KeyManager"] == "CUSTOMER"]


@check("kms-rotation", "Encryption keys are renewed every year", "medium", M, cis="4.6",
       why="Rotation limits how much data one key protects. KMS does it without any change to your applications or data.",
       fix=["In KMS, open the key, then Key material and rotation.", "Turn on automatic rotation."], cli="aws kms enable-key-rotation --region {region} --key-id {name}",
       link="https://docs.aws.amazon.com/kms/latest/developerguide/rotate-keys.html")
def kms_rotation(p):
    for k in own_keys(p):
        if k["KeyState"] == "Enabled" and k.get("KeySpec", "SYMMETRIC_DEFAULT") == "SYMMETRIC_DEFAULT" and k["Origin"] == "AWS_KMS" and not (k.get("MultiRegionConfiguration") or {}).get("MultiRegionKeyType") == "REPLICA":
            yield good(k["Arn"], k["KeyId"]) if p.get("kms", "get_key_rotation_status", KeyId=k["KeyId"])["KeyRotationEnabled"] else bad(k["Arn"], f"Rotation is off. Description: {k.get('Description') or 'none'}", k["KeyId"])


@check("kms-public", "No encryption key is open to everybody", "critical", M, cis="2.21~", aws="KMS.5",
       why="Anybody could use the key to decrypt data they got hold of.",
       fix=["In KMS, open the key, then Key policy.", "Name the accounts and roles that need the key."], cli="aws kms get-key-policy --region {region} --key-id {name} --policy-name default",
       link="https://docs.aws.amazon.com/kms/latest/developerguide/key-policies.html")
def kms_public(p):
    for k in own_keys(p):
        if k["KeyState"] != "PendingDeletion":
            acts = public(p.get("kms", "get_key_policy", KeyId=k["KeyId"], PolicyName="default")["Policy"])
            yield bad(k["Arn"], f"Its policy allows everybody {', '.join(acts[:3])}.", k["KeyId"]) if acts else good(k["Arn"], k["KeyId"])


@check("kms-deletion", "No encryption key is about to be deleted", "high", M, aws="KMS.3",
       why="When the key is gone, everything encrypted with it is lost for good, backups included.",
       fix=["Find out who asked for the deletion and whether anything still uses the key.", "If you are not sure, cancel the deletion and disable the key instead."], cli="aws kms cancel-key-deletion --region {region} --key-id {name}",
       link="https://docs.aws.amazon.com/kms/latest/developerguide/deleting-keys.html")
def kms_deletion(p):
    for k in own_keys(p):
        yield bad(k["Arn"], f"Will be deleted on {k['DeletionDate']:%d %b %Y}." if k.get("DeletionDate") else "Waits for deletion.", k["KeyId"]) if k["KeyState"] == "PendingDeletion" else good(k["Arn"], k["KeyId"])


@check("secret-rotation", "Secrets are changed automatically", "medium", M, aws="SecretsManager.1",
       why="A password that never changes keeps working for everybody who ever saw it.",
       fix=["In Secrets Manager, open the secret, then Rotation.", "Turn on automatic rotation. For database passwords, AWS has a ready-made function."], link="https://docs.aws.amazon.com/secretsmanager/latest/userguide/rotating-secrets.html")
def secret_rotation(p):
    for s in p.all("secretsmanager", "list_secrets", "SecretList"):
        if not s.get("OwningService"):
            yield good(s["ARN"], s["Name"]) if s.get("RotationEnabled") else bad(s["ARN"], "The secret does not rotate.", s["Name"])


@check("secret-public", "No secret is open to everybody", "critical", M, cis="2.21~",
       why="Anybody with an AWS account could read the password or key.",
       fix=["In Secrets Manager, open the secret, then Resource permissions.", "Name the accounts that need it, and change the secret's value, because it may have been read."],
       cli="aws secretsmanager get-resource-policy --region {region} --secret-id {resource}", link="https://docs.aws.amazon.com/secretsmanager/latest/userguide/auth-and-access_resource-policies.html")
def secret_public(p):
    for s in p.all("secretsmanager", "list_secrets", "SecretList"):
        acts = public(p.get("secretsmanager", "get_resource_policy", SecretId=s["ARN"]).get("ResourcePolicy") or "{}")
        yield bad(s["ARN"], "Its policy lets every AWS account in.", s["Name"]) if acts else good(s["ARN"], s["Name"])
