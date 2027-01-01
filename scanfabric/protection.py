"""What each cloud offers to protect an account and has to be turned on, and where that is missing.

It looks at nothing by itself: everything comes from the last scans. Prices change, so the page says what makes a
service cost money, and links to the provider for the amount."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from typing import NamedTuple

from .checks import ALL, SEVERITIES
from .engine import OPEN, narrowed

FREE, STORE, PAID = "free", "storage", "paid"
GROUPS = ("Detect attacks", "Keep records", "Sign-in and access", "Protect data", "Network and websites", "Backups", "Whole organisation")
DETECT, RECORD, ACCESS, DATA, NET, BACKUP, ORG = GROUPS


class Measure(NamedTuple):
    provider: str
    group: str
    name: str          # of the service or setting
    checks: str        # the checks that say whether it is on. None: nobody can tell from outside, so look by hand
    cost: str
    price: str         # what makes it cost money
    link: str = ""     # the provider's prices
    hand: tuple[str, ...] = ()
    why: str = ""
    severity: str = ""


P = "https://aws.amazon.com/"
MEASURES = [
    Measure("aws", DETECT, "GuardDuty", "guardduty", PAID, "By the amount of logs it reads. The first 30 days are free in each region.", P + "guardduty/pricing/"),
    Measure("aws", DETECT, "GuardDuty protection plans", "guardduty-plans", PAID, "Each plan has its own price, by the amount it looks at.", P + "guardduty/pricing/"),
    Measure("aws", DETECT, "Security Hub", "security-hub", PAID, "For each resource or check. There is a free trial of 30 days. Its Essentials plan includes Inspector, so compare before you turn on both.", P + "security-hub/pricing/"),
    Measure("aws", DETECT, "Inspector", "inspector", PAID, "For each server, image and function that it scans. There is a free trial of 15 days.", P + "inspector/pricing/"),
    Measure("aws", DETECT, "Macie", "macie", PAID, "For each bucket, and by the amount of data that it searches.", P + "macie/pricing/"),
    Measure("aws", DETECT, "IAM Access Analyzer", "access-analyzer", FREE, "Finding access from outside is free. Finding unused access is charged."),
    Measure("aws", DETECT, "Image scanning in ECR", "ecr-scan", FREE, "Basic scanning is free. Enhanced scanning is part of Inspector and is charged."),
    Measure("aws", RECORD, "CloudTrail", "trail", STORE, "The first copy of management events is free. You pay for the bucket.", P + "cloudtrail/pricing/"),
    Measure("aws", RECORD, "Protection of the CloudTrail files", "trail-validation", FREE, "Free."),
    Measure("aws", RECORD, "CloudTrail data events for S3", "s3-write-events", PAID, "For each recorded event, which adds up for busy buckets.", P + "cloudtrail/pricing/"),
    Measure("aws", RECORD, "AWS Config", "config", PAID, "For each recorded change.", P + "config/pricing/"),
    Measure("aws", RECORD, "VPC flow logs", "flow-logs", PAID, "By the amount of logs, and for keeping them. S3 costs less than CloudWatch Logs.", P + "cloudwatch/pricing/"),
    Measure("aws", RECORD, "Kubernetes audit log", "eks-audit", PAID, "By the amount of logs in CloudWatch.", P + "cloudwatch/pricing/"),
    Measure("aws", RECORD, "Load balancer access logs", "elb-logs", STORE, "You pay for the bucket."),
    Measure("aws", ACCESS, "Second factor for the root user", "root-mfa", FREE, "Free."),
    Measure("aws", ACCESS, "Second factor for everybody", "user-mfa", FREE, "Free."),
    Measure("aws", ACCESS, "Security contact", "security-contact", FREE, "Free."),
    Measure("aws", DATA, "Block public access to buckets", "s3-account-block", FREE, "Free."),
    Measure("aws", DATA, "Encryption of new disks", "ebs-default", FREE, "Free with the key of AWS."),
    Measure("aws", DATA, "Block public disk snapshots", "ebs-block-public", FREE, "Free."),
    Measure("aws", DATA, "Block public server images", "ami-block-public", FREE, "Free."),
    Measure("aws", DATA, "IMDSv2 for new servers", "ec2-imds-default", FREE, "Free."),
    Measure("aws", DATA, "Systems Manager", "ec2-managed", FREE, "Managing EC2 servers is free. Some extra functions are charged."),
    Measure("aws", NET, "WAF for load balancers", "elb-waf", PAID, "For each web ACL, rule and request.", P + "waf/pricing/"),
    Measure("aws", NET, "WAF for CloudFront", "cloudfront-waf", PAID, "For each web ACL, rule and request.", P + "waf/pricing/"),
    Measure("aws", BACKUP, "AWS Backup", "backup-plan", PAID, "By the amount of data in the copies.", P + "backup/pricing/"),
    Measure("aws", BACKUP, "Backups of databases", "rds-backups", STORE, "Free up to the size of your databases in the region, then by the amount.", P + "rds/pricing/"),
    Measure("aws", ORG, "Trail for all accounts", "org-trail", STORE, "The first copy of management events is free. You pay for the bucket.", P + "cloudtrail/pricing/"),
    Measure("aws", ORG, "IAM Identity Center", "org-sign-in", FREE, "Free."),
    Measure("aws", ORG, "Central root access", "org-root-access", FREE, "Free."),
    Measure("aws", ORG, "Service control policies", "org-guardrails", FREE, "Free."),
    Measure("aws", ORG, "Delegated security account", "org-service-admins", FREE, "Free. The services that it runs are charged as usual."),

    Measure("azure", DETECT, "Defender for Cloud plans", "az-defender", PAID, "For each server, database, storage account and so on. The basic recommendations are free.", "https://azure.microsoft.com/pricing/details/defender-for-cloud/"),
    Measure("azure", DETECT, "Mail for security alerts", "az-security-contact", FREE, "Free."),
    Measure("azure", DETECT, "Azure Policy", "az-policies", FREE, "Free for resources in Azure."),
    Measure("azure", DETECT, "Alerts for changes to security rules", "az-activity-alerts", FREE, "Alerts on the activity log are free. Text messages and calls are charged."),
    Measure("azure", RECORD, "Keeping the activity log", "az-activity-log", STORE, "You pay for the storage account, or by the amount in Log Analytics.", "https://azure.microsoft.com/pricing/details/monitor/"),
    Measure("azure", RECORD, "Key vault logs", "az-vault-logs", STORE, "You pay for the storage account, or by the amount in Log Analytics.", "https://azure.microsoft.com/pricing/details/monitor/"),
    Measure("azure", RECORD, "SQL auditing", "az-sql-audit", STORE, "You pay for the storage account, or by the amount in Log Analytics.", "https://azure.microsoft.com/pricing/details/monitor/"),
    Measure("azure", RECORD, "Network flow logs", "az-flow-logs", PAID, "By the amount of logs, and for the storage account.", "https://azure.microsoft.com/pricing/details/network-watcher/"),
    Measure("azure", ACCESS, "Second factor for everybody", "az-mfa", FREE, "Security defaults are free. Conditional access needs Entra ID P1."),
    Measure("azure", DATA, "Purge protection of key vaults", "az-vault-purge", FREE, "Free."),
    Measure("azure", BACKUP, "Azure Backup", "az-vm-backup", PAID, "For each server, and by the amount of data in the copies.", "https://azure.microsoft.com/pricing/details/backup/"),

    Measure("gcp", DETECT, "Security Command Center", "", FREE, "The Standard tier is free. Premium and Enterprise are charged.", "https://cloud.google.com/security-command-center/pricing",
            ("Open Security Command Center, with your organisation or project chosen at the top.", "If it offers to activate, choose the Standard tier. Otherwise it is on.", "Look at Settings, then Tier details, to see which tier you have."),
            "It finds unsafe settings and signs of attacks in all projects. Google's interface does not tell this service reliably whether it is on, so look once yourself.", "high"),
    Measure("gcp", DETECT, "Image scanning in Artifact Registry", "gcp-image-scan", PAID, "For each new image.", "https://cloud.google.com/artifact-analysis/pricing"),
    Measure("gcp", RECORD, "Data Access audit logs", "gcp-data-access-logs", PAID, "By the amount of logs above the free amount of each project.", "https://cloud.google.com/stackdriver/pricing"),
    Measure("gcp", RECORD, "Keeping logs for longer", "gcp-log-sink", STORE, "You pay for the bucket."),
    Measure("gcp", RECORD, "VPC flow logs", "gcp-flow-logs", PAID, "By the amount of logs.", "https://cloud.google.com/vpc/network-pricing"),
    Measure("gcp", ACCESS, "OS Login", "gcp-os-login", FREE, "Free."),
    Measure("gcp", NET, "Cloud Armor", "gcp-armor", PAID, "For each policy, rule and request.", "https://cloud.google.com/armor/pricing"),
    Measure("gcp", BACKUP, "Snapshot schedules", "gcp-disk-backup", PAID, "By the amount of data in the snapshots.", "https://cloud.google.com/compute/disks-image-pricing"),
    Measure("gcp", BACKUP, "Backups of Cloud SQL", "gcp-sql-backups", PAID, "By the amount of data in the copies.", "https://cloud.google.com/sql/pricing"),
    Measure("gcp", ORG, "Logs of all projects in one place", "gcp-org-logs", STORE, "You pay for the bucket."),
    Measure("gcp", ORG, "Only your own people get access", "gcp-org-domains", FREE, "Free."),
    Measure("gcp", ORG, "No key files for service accounts", "gcp-org-key-creation", FREE, "Free."),
    Measure("gcp", ORG, "No rights for default service accounts", "gcp-org-default-grants", FREE, "Free."),
    Measure("gcp", ORG, "No public buckets", "gcp-org-public-buckets", FREE, "Free."),
    Measure("gcp", ORG, "No default network in new projects", "gcp-org-default-network", FREE, "Free."),
]
CLOUDS = ("aws", "azure", "gcp")
NAMES = {"aws": "Amazon Web Services", "azure": "Microsoft Azure", "gcp": "Google Cloud"}
OLD = 30  # days


def judge(rows: list[dict], n_open: int) -> tuple[str, str]:
    """on, part, off, accepted, unknown or none, with a word about where."""
    passed, failed = sum(r["passed"] for r in rows), sum(r["failed"] for r in rows)
    errors = [r["error"] for r in rows if r["error"]]
    if not passed and not failed:
        return ("unknown", errors[0]) if errors else ("none", "")
    what = "regions" if all(r["passed"] + r["failed"] <= 1 for r in rows) and len(rows) > 1 else "resources"
    if n_open:
        total = max(passed + failed, n_open)
        return ("part" if passed or failed > n_open else "off"), (f"Missing in {n_open:,} of {total:,} {what}" if total > 1 else "")
    return ("unknown", errors[0]) if errors else ("accepted", "Accepted by your organisation") if failed else ("on", "")


def together(states: list[str]) -> str:
    """One state for several accounts."""
    got = set(states) - {"none"}
    if not got:
        return "none"
    if got <= {"on", "accepted"}:
        return "on" if "on" in got else "accepted"
    if got & {"off", "part"}:
        return "part" if got & {"on", "accepted", "part"} else "off"
    return "unknown"


def review(store, org: int, target: int | None = None, account: str = "") -> dict:
    where, args = narrowed(org, target, account)
    with store.lock:
        results = [dict(r) for r in store.db.execute(f"SELECT target_id, account, account_name, region, check_id, passed, failed, error FROM results WHERE {where}", args)]
        wrong = {tuple(r)[:3]: r[3] for r in store.db.execute(f"SELECT target_id, account, check_id, count(*) FROM findings WHERE {where} AND {OPEN} GROUP BY target_id, account, check_id", args)}
    targets = {t["id"]: t for t in store.all("SELECT * FROM targets WHERE org_id=? AND kind IN ('aws','azure','gcp') ORDER BY name, id", org) if not target or t["id"] == target}
    by_check: dict[str, dict[tuple, list]] = defaultdict(lambda: defaultdict(list))
    names: dict[tuple, str] = {}
    for r in results:
        if r["target_id"] in targets:
            names[r["target_id"], r["account"]] = r["account_name"]
            by_check[r["check_id"]][r["target_id"], r["account"]].append(r)
    seen_org = {ALL[c].provider for c in by_check if c in ALL and ALL[c].scope == "organization"}
    here = {t["kind"] for t in targets.values() if any(k[0] == t["id"] for k in names)}

    out, boards = [], {k: {"target_id": k[0], "account": k[1], "name": n, "provider": targets[k[0]]["kind"], "groups": {g: [0, 0] for g in GROUPS}, "off": []} for k, n in names.items()}
    for m in MEASURES:
        if m.provider not in here:
            continue
        c = ALL.get(m.checks)
        row = {"id": m.checks or m.name, "check": m.checks or None, "provider": m.provider, "group": m.group, "name": m.name, "cost": m.cost, "price": m.price, "price_link": m.link, "severity": m.severity or c.severity,
               "why": m.why or c.why, "fix": list(m.hand or c.fix), "link": c.link if c else "", "command": setup_command(c) if c else "", "accounts": []}
        for k, rows in by_check.get(m.checks, {}).items() if c else ():
            state, note = judge(rows, wrong.get((*k, m.checks), 0))
            if state == "none":
                continue
            row["accounts"].append({"target_id": k[0], "account": k[1], "name": names[k], "state": state, "note": note})
            if state != "unknown":
                cell = boards[k]["groups"][m.group]
                cell[0] += state in ("on", "accepted")
                cell[1] += 1
                if state in ("off", "part"):
                    boards[k]["off"].append(m.name)
        row["accounts"].sort(key=lambda a: (("off", "part", "unknown", "accepted", "on").index(a["state"]), a["name"].lower()))
        if not c:
            row["state"] = "look"
        elif m.checks not in by_check:
            if account and c.scope == "organization":
                continue
            row["state"] = "org" if c.scope == "organization" and m.provider not in seen_org else "later"
        else:
            row["state"] = together([a["state"] for a in row["accounts"]])
        out.append(row)
    out.sort(key=lambda r: (GROUPS.index(r["group"]), SEVERITIES.index(r["severity"]), r["cost"] != FREE, r["name"]))
    known = [r for r in out if r["state"] in ("on", "accepted", "part", "off")]
    accounts = sorted(boards.values(), key=lambda b: (-len(b["off"]), b["name"].lower()))
    for b in accounts:
        b["groups"] = [{"group": g, "on": n[0], "all": n[1]} for g, n in b["groups"].items()]
    return {"measures": out, "on": sum(r["state"] in ("on", "accepted") for r in known), "all": len(known), "free": sum(r["cost"] == FREE for r in known if r["state"] in ("part", "off")), "groups": [g for g in GROUPS if any(r["group"] == g for r in out)],
            "accounts": accounts, "blind": blind(store, targets, results if not account else [], names)}


def blind(store, targets: dict[int, dict], results: list[dict], names: dict[tuple, str]) -> list[dict]:
    """What the scans do not see. A gap there looks like nothing at all, so it has to be said."""
    out = []

    def say(t: dict, text: str, how: str):
        out.append({"target_id": t["id"], "platform": t["name"], "provider": t["kind"], "text": text, "how": how})
    for t in targets.values():
        config, schedule = json.loads(t["config"]), json.loads(t["schedule"])
        done = store.one("SELECT * FROM scans WHERE target_id=? AND status='done' ORDER BY id DESC LIMIT 1", t["id"])
        last = store.one("SELECT * FROM scans WHERE target_id=? AND status IN ('done','failed') ORDER BY id DESC LIMIT 1", t["id"])
        if not done:
            say(t, "It was never scanned.", "Open the platform and press Scan now.")
        elif time.time() - done["finished"] > OLD * 86400:
            say(t, f"The last finished scan is {int((time.time() - done['finished']) // 86400)} days old.", "Press Scan now, and set a schedule.")
        if last and last["status"] == "failed":
            say(t, f"The last scan failed: {last['error']}", "Open the platform, press Edit and then Test.")
        for n in json.loads(last["notes"])[:10] if last else []:
            say(t, f"{n['name']} could not be scanned: {n['text']}", "Give this service access there, then scan again.")
        if schedule.get("every") not in ("day", "week"):
            say(t, "It is only scanned when somebody presses the button.", "Set a daily or weekly schedule on the platform.")
        if not config.get("whole"):
            what = {"aws": "account", "azure": "subscription", "gcp": "project"}[t["kind"]]
            say(t, f"Only one {what} is scanned. Settings of the whole organisation are not looked at.", "If you have more, press Edit and choose the whole organisation.")
        if config.get("leave_out"):
            say(t, f"Left out on purpose: {config['leave_out']}.", "Press Edit to take them in again.")
        if config.get("regions"):
            say(t, f"Only these regions are scanned: {config['regions']}. Attackers like the regions that nobody looks at.", "Press Edit and leave the field for regions empty.")
        failed = defaultdict(set)
        for r in results:
            if r["target_id"] == t["id"] and r["error"]:
                failed[r["error"]].add((r["account"], r["check_id"]))
        for error, where in sorted(failed.items(), key=lambda x: -len(x[1]))[:5]:
            checks, accounts = len({c for _, c in where}), {a for a, _ in where}
            who = names[t["id"], next(iter(accounts))] if len(accounts) == 1 else f"{len(accounts)} accounts"
            say(t, f"{checks} {'check' if checks == 1 else 'checks'} could not look in {who}: {error}", "Give the role or account of this service the permission that is named, then scan again.")
    return out


def setup_command(c) -> str:
    """The command of a check, with words in capitals where each place differs."""
    if not c.cli or c.id.startswith("alarm-") or "{resource}" in c.cli or "{name}" in c.cli:
        return ""  # the page of the finding has it with the right names filled in
    return c.cli.replace("{region}", "REGION").replace("{account}", "ACCOUNT").replace("{{", "{").replace("}}", "}")
