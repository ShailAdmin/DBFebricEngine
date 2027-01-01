"""Security services and settings of the clouds that have to be turned on. protection.py puts them together with others."""

from __future__ import annotations

from . import bad, check, good
from .aws_logging import trails
from .aws_network import balancers
from .azure import LOG, NET, each, props
from .azure import check as azure
from .gcp import NET as GNET
from .gcp import VM
from .gcp import check as gcp
from .gcp import each as gcp_each

AWS = "https://docs.aws.amazon.com/"


# ---- AWS ------------------------------------------------------------------------------
@check("org-trail", "One trail records all accounts of the organisation", "high", "Organisation", scope="organization", aws="",
       why="A trail of the organisation covers every account, also new ones, and the accounts cannot turn it off.",
       fix=["In the management account, open CloudTrail and create a trail, or edit the one you have.", "Choose Enable for all accounts in my organization, and keep Multi-region on.", "Send it to a bucket in a separate account that few people can change."],
       cli="aws organizations enable-aws-service-access --service-principal cloudtrail.amazonaws.com\naws cloudtrail create-trail --name organisation-trail --s3-bucket-name BUCKET --is-organization-trail --is-multi-region-trail --enable-log-file-validation\naws cloudtrail start-logging --name organisation-trail",
       link=AWS + "awscloudtrail/latest/userguide/creating-trail-organization.html")
def org_trail(p):
    wide = [t for t in trails(p) if t.get("IsOrganizationTrail") and t.get("IsMultiRegionTrail")]
    on = any(p.get("cloudtrail", "get_trail_status", region=t["HomeRegion"], Name=t["TrailARN"])["IsLogging"] for t in wide)
    yield good(p.account) if on else bad(p.account, "The trail of the organisation is turned off." if wide else "No trail covers all accounts and regions.")


@check("org-sign-in", "People sign in through IAM Identity Center", "medium", "Organisation", scope="organization",
       why="With one sign-in for all accounts, people get short-lived access instead of passwords and keys in each account, and somebody who leaves is locked out in one place.",
       fix=["In the management account, open IAM Identity Center in your main region and choose Enable.", "Connect your company directory, or add people there, and ask everybody for a second factor.", "Give groups access to accounts with permission sets, then remove the IAM users that nobody needs any more."],
       link=AWS + "singlesignon/latest/userguide/enable-identity-center.html")
def org_sign_in(p):
    for r in p.regions:  # it lives in one region
        try:
            if any(i.get("OwnerAccountId") in (None, p.account) for i in p.all("sso-admin", "list_instances", "Instances", region=r)):
                yield good(p.account)
                return
        except p.Failed as exc:
            if exc.code != "NotOffered":
                raise
    yield bad(p.account, "IAM Identity Center is not on for the organisation.")


PLANS = {"S3_DATA_EVENTS": "S3", "EKS_AUDIT_LOGS": "Kubernetes", "EBS_MALWARE_PROTECTION": "malware on servers", "RDS_LOGIN_EVENTS": "database sign-ins", "LAMBDA_NETWORK_LOGS": "functions"}


@check("guardduty-plans", "GuardDuty also watches what you use", "low", "Logging", aws="GuardDuty.5 GuardDuty.6 GuardDuty.8 GuardDuty.9 GuardDuty.10",
       why="Without its protection plans, GuardDuty only reads the basic logs. The plans also look at files in buckets, Kubernetes, malware on servers, database sign-ins and functions. Only plans for what runs in the region are asked for.",
       fix=["Open GuardDuty in this region, then Protection plans.", "Turn on the plans named here. GuardDuty shows the cost during the free trial, under Usage."], link=AWS + "guardduty/latest/ug/guardduty-features-activation-model.html")
def guardduty_plans(p):
    for d in p.all("guardduty", "list_detectors", "DetectorIds"):
        got = p.get("guardduty", "get_detector", DetectorId=d)
        if got["Status"] != "ENABLED":
            continue
        uses = {"S3_DATA_EVENTS": lambda: any(b["region"] == p.region for b in p.whole.buckets()), "EKS_AUDIT_LOGS": lambda: p.all("eks", "list_clusters", "clusters"), "EBS_MALWARE_PROTECTION": p.instances,
                "RDS_LOGIN_EVENTS": lambda: any("aurora" in x.get("Engine", "") or "postgres" in x.get("Engine", "") for x in p.all("rds", "describe_db_instances", "DBInstances")), "LAMBDA_NETWORK_LOGS": lambda: p.all("lambda", "list_functions", "Functions")}
        on = {f["Name"] for f in got.get("Features") or [] if f["Status"] == "ENABLED"}
        off = [PLANS[n] for n, used in uses.items() if n not in on and used()]
        yield bad(p.region, f"Off for {', '.join(off)}.") if off else good(p.region)


@check("elb-waf", "Public load balancers have a web application firewall", "medium", "Websites and load balancers", aws="ELB.16",
       why="AWS WAF stops common attacks on websites, such as SQL injection, and floods of requests from one address.",
       fix=["Open AWS WAF in this region and create a web ACL with the AWS managed rules. Let it only count at first.", "Associate it with the load balancer.", "Look at what it would have blocked, then let it block."],
       cli="aws wafv2 associate-web-acl --region {region} --resource-arn {resource} --web-acl-arn WEB_ACL_ARN", link=AWS + "waf/latest/developerguide/web-acl-associating-aws-resource.html")
def elb_waf(p):
    for b in balancers(p, "application"):
        if b.get("Scheme") == "internet-facing":
            has = p.get("wafv2", "get_web_acl_for_resource", ResourceArn=b["LoadBalancerArn"]).get("WebACL")
            yield good(b["LoadBalancerArn"], b["LoadBalancerName"]) if has else bad(b["LoadBalancerArn"], "No web application firewall.", b["LoadBalancerName"])


@check("ec2-imds-default", "New servers only accept IMDSv2", "low", "Servers",
       why="With this setting, nobody can forget to close the old version of the metadata service on a new server. Servers that exist already do not change.",
       fix=["In EC2, open the dashboard of this region, then Data protection and security under Account attributes.", "Under IMDS defaults, choose V2 only."], cli="aws ec2 modify-instance-metadata-defaults --region {region} --http-tokens required",
       link=AWS + "AWSEC2/latest/UserGuide/configuring-IMDS-new-instances.html")
def imds_default(p):
    yield good(p.region) if (p.get("ec2", "get_instance_metadata_defaults").get("AccountLevel") or {}).get("HttpTokens") == "required" else bad(p.region, "New servers in this region may still accept the old version.")


@check("ami-block-public", "Sharing server images with everybody is blocked", "low", "Servers",
       why="With this setting, nobody can make an image public by mistake. Images often hold code and passwords.",
       fix=["In EC2, open the dashboard of this region, then Data protection and security under Account attributes.", "Turn on Block public access for AMIs."], cli="aws ec2 enable-image-block-public-access --region {region} --image-block-public-access-state block-new-sharing",
       link=AWS + "AWSEC2/latest/UserGuide/block-public-access-to-amis.html")
def ami_block(p):
    yield good(p.region) if p.get("ec2", "get_image_block_public_access_state").get("ImageBlockPublicAccessState") == "block-new-sharing" else bad(p.region, "Images in this region can be made public.")


@check("backup-plan", "AWS Backup makes copies by a plan", "medium", "Storage",
       why="A plan makes copies of disks, databases and file systems on its own, and a locked vault keeps them from an attacker. Only regions with servers or databases are checked. If you use another product, accept this finding and name it.",
       fix=["Open AWS Backup in this region and create a backup plan, for example from the template for daily backups.", "Assign resources to it, by tag or all of them.", "Restore one of them as a test."], link=AWS + "aws-backup/latest/devguide/creating-a-backup-plan.html")
def backup_plan(p):
    if p.instances() or p.all("rds", "describe_db_instances", "DBInstances"):
        yield good(p.region) if p.all("backup", "list_backup_plans", "BackupPlansList") else bad(p.region, "There is no backup plan in this region.")


# ---- Azure ------------------------------------------------------------------------------
def whole(p, text: str | None):
    return bad(f"/subscriptions/{p.account}", text, p.account_name) if text else good(f"/subscriptions/{p.account}", p.account_name)


@azure("security-contact", "Somebody gets the security alerts by mail", "medium", LOG, why="Defender for Cloud finds attacks and then has nobody to tell.",
       fix=["Open Microsoft Defender for Cloud, then Environment settings and the subscription.", "Open Email notifications, enter a mailbox that a team reads, and choose alerts of high severity or lower."], link="defender-for-cloud/configure-email-notifications")
def az_contact(p):
    on = [c for c in p.list("Microsoft.Security/securityContacts", "2023-12-01-preview") if props(c).get("isEnabled", True) and (props(c).get("emails") or (props(c).get("notificationsByRole") or {}).get("state") == "On")]
    yield whole(p, None if on else "No address is entered for security alerts.")


@azure("policies", "Azure Policy checks the subscription", "medium", LOG, why="A set of policies, such as the Microsoft cloud security benchmark, looks at every resource all the time and can stop unsafe ones from being made.",
       fix=["Open Microsoft Defender for Cloud, then Environment settings and the subscription.", "Open Security policies and turn on the Microsoft cloud security benchmark."], link="defender-for-cloud/concept-regulatory-compliance")
def az_policies(p):
    on = any("/policysetdefinitions/" in str(props(a).get("policyDefinitionId")).lower() for a in p.list("Microsoft.Authorization/policyAssignments", "2022-06-01"))
    yield whole(p, None if on else "No set of policies is assigned.")


@azure("vault-logs", "Key vaults log who uses them", "medium", LOG, why="After a break-in, this log is the only way to know which passwords and keys were read.",
       fix=["Open the key vault, then Diagnostic settings.", "Add a setting with the audit logs, and send it to Log Analytics or a storage account."], link="key-vault/general/howto-logging")
def az_vault_logs(p):
    def wrong(v):
        on = [s for s in p.under_all(v["id"], "providers/Microsoft.Insights/diagnosticSettings", "2021-05-01-preview") if any(x.get("enabled") for x in props(s).get("logs") or [])]
        return not on and "No diagnostic setting keeps its logs."
    yield from each(p.list("Microsoft.KeyVault/vaults", "2023-07-01"), wrong)


@azure("flow-logs", "Networks keep a record of their traffic", "medium", NET, why="Flow logs show who talked to whom. Without them, you cannot tell where an attacker went.",
       fix=["Open Network Watcher, then Flow logs, and choose Create.", "Choose Virtual network as the type, then the network and a storage account. Microsoft retires the older logs of network security groups in 2027."], link="network-watcher/vnet-flow-logs-overview")
def az_flow_logs(p):
    logged = {str(props(f).get("targetResourceId")).lower() for w in p.list("Microsoft.Network/networkWatchers", "2024-05-01") for f in p.under_all(w["id"], "flowLogs", "2024-05-01") if props(f).get("enabled")}

    def wrong(v):
        own, subnets = v["id"].lower(), props(v).get("subnets") or []
        if own in logged:
            return None
        seen = [s for s in subnets if str(s.get("id")).lower() in logged or str((props(s).get("networkSecurityGroup") or {}).get("id")).lower() in logged]
        return None if subnets and len(seen) == len(subnets) else f"Only {len(seen)} of {len(subnets)} subnets have flow logs." if seen else "Flow logs are off."
    yield from each(p.list("Microsoft.Network/virtualNetworks", "2024-05-01"), wrong)


@azure("vm-backup", "Azure Backup makes copies of servers", "medium", LOG, why="Without a copy, ransomware or a mistake destroys the server for good. If you use another product, accept this finding and name it.",
       fix=["Open the virtual machine, then Backup.", "Choose or create a Recovery Services vault and a policy, and turn it on.", "Restore one server as a test."], link="backup/backup-azure-vms-first-look-arm")
def az_backup(p):
    machines = p.list("Microsoft.Compute/virtualMachines", "2024-07-01")
    if machines:
        kept = {str(props(i).get(k)).lower() for v in p.list("Microsoft.RecoveryServices/vaults", "2024-04-01") for i in p.under_all(v["id"], "backupProtectedItems", "2024-10-01")
                if props(i).get("protectionState") not in ("ProtectionStopped", "ProtectionError") for k in ("sourceResourceId", "virtualMachineId")}
        yield from each(machines, lambda v: v["id"].lower() not in kept and "Azure Backup does not copy this server.")


# ---- Google Cloud --------------------------------------------------------------------------
@gcp("image-scan", "Container images are scanned for vulnerabilities", "medium", VM, why="Most holes in a container come from old packages in its image. Only projects that use Artifact Registry are checked.",
     fix=["Open Artifact Registry, then Settings.", "Turn on vulnerability scanning. It is charged for each new image."], cli="gcloud services enable containerscanning.googleapis.com --project {account}", link="artifact-analysis/docs/enable-automatic-scanning")
def image_scan(p):
    on = {(s.get("config") or {}).get("name") or s["name"].rsplit("/", 1)[-1] for s in p.list(f"https://serviceusage.googleapis.com/v1/projects/{p.account}/services?filter=state:ENABLED&pageSize=200", "services")}
    if "artifactregistry.googleapis.com" in on:
        yield good(p.account, p.account_name) if "containerscanning.googleapis.com" in on else bad(p.account, "Vulnerability scanning is off.", p.account_name)


@gcp("armor", "Public load balancers have a web application firewall", "medium", GNET, why="Cloud Armor stops common attacks on websites, such as SQL injection, and floods of requests.",
     fix=["Open Network security, then Cloud Armor policies, and create a policy with the preconfigured rules. Use preview mode at first.", "Attach it to the backend service named here."],
     cli="gcloud compute backend-services update {name} --project {account} --security-policy POLICY --global", link="armor/docs/configure-security-policies")
def armor(p):
    for b in p.compute("backendServices"):
        if str(b.get("loadBalancingScheme")).startswith("EXTERNAL") and b.get("protocol") in ("HTTP", "HTTPS", "HTTP2"):
            yield good(b["selfLink"], b["name"]) if b.get("securityPolicy") else bad(b["selfLink"], "No Cloud Armor policy.", b["name"])


@gcp("disk-backup", "Disks of servers have a snapshot schedule", "medium", VM, why="Without a copy, ransomware or a mistake destroys the server for good. If you use another product, such as Backup and DR, accept this finding and name it.",
     fix=["Open Compute Engine, then Snapshots, and create a snapshot schedule.", "Edit the disk and choose the schedule.", "Restore one disk as a test."], link="compute/docs/disks/scheduled-snapshots")
def disk_backup(p):
    yield from gcp_each((d for d in p.compute("disks") if d.get("users")), lambda d: not any("/resourcePolicies/" in r for r in d.get("resourcePolicies") or []) and "No snapshot schedule.")
