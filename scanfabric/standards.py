"""Where somebody stands against the well-known security standards, as far as a scan can tell.

Each check belongs to one or more topics, and each control of a standard to the topics that say something about it. The
names of the controls are ours and only say what a control is about: the texts of ISO, PCI and AICPA are protected.
Policies, training, suppliers and buildings are not seen by a scan, so no score here is a certification."""

from __future__ import annotations

from typing import NamedTuple

from .checks import ALL, SEVERITIES
from .engine import OPEN, WEIGHT, narrowed

TOPICS: dict[str, str] = {
    "mfa": "user-mfa root-mfa root-hardware-mfa az-mfa",
    "accounts": "unused-credentials root-use root-keys org-sign-in org-root-access az-guest-invites az-aks-accounts az-registry-admin gcp-private-accounts gcp-org-outsiders gcp-org-domains gcp-os-login srv-second-root srv-empty-passwords ec2-role",
    "passwords": "password-length password-reuse key-age bedrock-keys secret-rotation lambda-secrets ecs-secrets gcp-key-age gcp-org-key-creation srv-ssh-passwords srv-old-hashes srv-ssh-root srv-empty-passwords srv-sudo root-keys",
    "privilege": "admin-policy admin-access root-use user-policies cloudshell role-trust role-web-identity bedrock-role-trust org-guardrails access-analyzer az-global-admins az-owners az-custom-owner az-app-registrations az-root-access "
                 "gcp-basic-roles gcp-impersonation gcp-org-wide-roles gcp-org-admins gcp-org-default-grants gcp-vm-default-account srv-sudo srv-docker srv-ssh-root srv-second-root srv-file-rights ecs-privileged",
    "public": "s3-public s3-account-block s3-bucket-block s3-acl rds-public-snapshot ebs-public-snapshot ebs-block-public ami-block-public sqs-public sns-public kms-public secret-public lambda-public ecr-public api-open az-storage-public "
              "gcp-bucket-public gcp-bucket-uniform gcp-bigquery-public gcp-public-project gcp-org-public-buckets web-files web-listing web-cors",
    "network": "sg-admin-ipv4 sg-admin-ipv6 sg-cifs sg-risky sg-default nacl-admin rds-public redshift-public opensearch-private ec2-public-ip eks-public bedrock-endpoint az-storage-network az-vault-network az-nsg-admin az-nsg-risky "
               "az-sql-open az-sql-azure az-flexible-open az-cosmos-network az-aks-access gcp-firewall-admin gcp-firewall-risky gcp-default-network gcp-org-default-network gcp-vm-public-ip gcp-gke-access gcp-sql-open srv-open-ports srv-firewall srv-kernel-network",
    "rest": "rds-encryption docdb-encryption efs-encryption redshift-encryption cache-encryption opensearch-encryption sqs-encryption ebs-default ebs-encryption trail-key",
    "transit": "elb-https elb-tls cloudfront-https cloudfront-origin elb-headers certificates-ending s3-tls az-storage-https az-sql-tls az-redis-tls az-web-https az-web-config gcp-sql-tls srv-ssh-ciphers web-https web-certificate web-old-tls web-hsts web-mixed expired-certificates",
    "keys": "kms-rotation kms-deletion kms-public az-vault-purge trail-key gcp-key-age",
    "logs": "trail org-trail trail-logs s3-write-events s3-read-events s3-access-log flow-logs elb-logs cloudfront-logs api-logs eks-audit bedrock-logging bedrock-events bedrock-kb-logs az-activity-log az-sql-audit az-vault-logs az-flow-logs "
            "gcp-data-access-logs gcp-log-sink gcp-flow-logs gcp-org-logs srv-audit",
    "logsafe": "trail-validation trail-bucket-log trail-key s3-mfa-delete org-trail az-activity-log gcp-log-sink gcp-org-logs",
    "watch": "guardduty guardduty-plans security-hub org-service-admins az-defender az-activity-alerts az-security-contact alarm-*",
    "vulnerabilities": "inspector ecr-scan lambda-runtime rds-upgrades srv-updates srv-end-of-life srv-auto-updates srv-restart gcp-image-scan web-libraries",
    "malware": "guardduty guardduty-plans az-defender srv-mandatory-access",
    "config": "config ec2-managed az-policies org-guardrails org-policy-admin sg-default ec2-imdsv2 ec2-imds-default srv-kernel srv-kernel-network gcp-vm-shielded gcp-default-network s3-acl srv-docker ecs-privileged web-versions web-errors web-trace az-web-config bedrock-guardrail",
    "firewall": "elb-waf cloudfront-waf gcp-armor",
    "code": "web-xss web-sql web-redirect web-forms web-libraries web-integrity web-csp web-framing web-sniffing web-cookies web-cors web-errors",
    "backup": "backup-plan rds-backups dynamodb-recovery s3-versioning az-vm-backup az-vault-purge gcp-sql-backups gcp-disk-backup",
    "delete": "rds-deletion elb-deletion dynamodb-deletion s3-mfa-delete s3-versioning kms-deletion az-vault-purge",
    "available": "rds-multi-az",
    "data": "macie",
    "incident": "security-contact support-role az-security-contact",
    "time": "srv-time",
}


def checks_of(topics: str) -> list[str]:
    out: dict[str, None] = {}
    for t in topics.split():
        for name in TOPICS[t].split():
            out.update(dict.fromkeys([i for i in ALL if i.startswith(name[:-1])] if name.endswith("*") else [name]))
    return list(out)


class Standard(NamedTuple):
    name: str
    version: str
    about: str
    unit: str      # what its parts are called
    total: int     # how many parts it has
    link: str
    parts: list[tuple[str, str, str]]  # number, our short name, topics


STANDARDS: dict[str, Standard] = {
    "iso27001": Standard("ISO 27001", "ISO/IEC 27001:2022, Annex A", "The best-known standard for managing information security, asked for by customers around the world.", "controls", 93, "https://www.iso.org/standard/27001", [
        ("A.5.9", "Knowing what you have", "config"), ("A.5.14", "Safe transfer of information", "transit"), ("A.5.15", "Rules for access", "privilege public"), ("A.5.16", "Managing identities", "accounts"),
        ("A.5.17", "Passwords and other proofs of identity", "passwords mfa"), ("A.5.18", "Giving and removing access", "privilege accounts"), ("A.5.23", "Safe use of cloud services", "config watch"), ("A.5.24", "Being ready for incidents", "incident"),
        ("A.5.25", "Judging security events", "watch"), ("A.5.28", "Keeping evidence", "logs logsafe"), ("A.5.30", "Continuity of systems", "backup available"), ("A.5.33", "Protecting records", "logsafe delete"), ("A.5.34", "Protecting personal data", "data public"),
        ("A.8.2", "Administrator rights", "privilege mfa"), ("A.8.3", "Limits on access to information", "public"), ("A.8.5", "Secure sign-in", "mfa passwords"), ("A.8.7", "Protection from malware", "malware"), ("A.8.8", "Known vulnerabilities", "vulnerabilities"),
        ("A.8.9", "Safe configuration", "config"), ("A.8.12", "Stopping data leaks", "data public"), ("A.8.13", "Backups", "backup"), ("A.8.14", "Spare systems", "available"), ("A.8.15", "Logs", "logs logsafe"), ("A.8.16", "Watching for attacks", "watch"),
        ("A.8.17", "Correct clocks", "time"), ("A.8.20", "Network security", "network"), ("A.8.21", "Security of network services", "network transit"), ("A.8.22", "Separate networks", "network"), ("A.8.24", "Encryption", "rest transit keys"),
        ("A.8.26", "Security of applications", "firewall code"), ("A.8.28", "Secure code", "code")]),
    "pci": Standard("PCI DSS", "PCI DSS 4.0.1", "For everybody who stores, processes or passes on card payments.", "requirements", 63, "https://www.pcisecuritystandards.org/document_library/", [
        ("1.2", "Firewalls are set up and looked after", "network"), ("1.3", "Limited access to card systems", "network"), ("1.4", "Control between inside and outside", "network public"), ("2.2", "Systems are set up safely", "config"),
        ("3.5", "Stored card numbers are protected", "rest"), ("3.6", "Encryption keys are protected", "keys"), ("3.7", "Keys are managed from start to end", "keys"), ("4.2", "Card data is encrypted on its way", "transit"),
        ("5.2", "Malware is stopped or found", "malware"), ("5.3", "Protection from malware stays on", "malware"), ("6.2", "Own software is written safely", "code"), ("6.3", "Vulnerabilities are found and closed", "vulnerabilities"), ("6.4", "Public web applications are protected", "firewall code"),
        ("7.2", "Access only for those who need it", "privilege"), ("7.3", "Access is enforced by a system", "privilege public"), ("8.2", "Everybody has an account of their own", "accounts"), ("8.3", "Strong sign-in", "passwords"), ("8.4", "Second factor", "mfa"), ("8.6", "Accounts of programs", "passwords"),
        ("10.2", "Logs are written", "logs"), ("10.3", "Logs are protected", "logsafe"), ("10.4", "Logs are looked at", "watch"), ("10.5", "Logs are kept", "logsafe"), ("10.6", "Clocks are right", "time"), ("10.7", "Failing protection is noticed", "watch"),
        ("11.3", "Regular scans for vulnerabilities", "vulnerabilities"), ("11.5", "Intruders and changes are noticed", "watch"), ("12.5", "The scope is known", "config"), ("12.10", "Ready for incidents", "incident watch")]),
    "nist": Standard("NIST CSF", "NIST Cybersecurity Framework 2.0", "The framework of the US government for managing cyber risk, used in many industries.", "outcomes", 106, "https://www.nist.gov/cyberframework", [
        ("ID.AM-02", "Knowing your software and services", "config"), ("ID.AM-07", "Knowing your data", "data"), ("ID.RA-01", "Finding vulnerabilities", "vulnerabilities"), ("PR.AA-01", "Managing identities and credentials", "accounts passwords"), ("PR.AA-03", "Proving who somebody is", "mfa passwords"),
        ("PR.AA-05", "Least privilege", "privilege public"), ("PR.DS-01", "Protecting stored data", "rest keys public"), ("PR.DS-02", "Protecting data on its way", "transit"), ("PR.DS-11", "Backups", "backup delete"), ("PR.PS-01", "Managing configuration", "config"),
        ("PR.PS-02", "Keeping software up to date", "vulnerabilities"), ("PR.PS-04", "Writing logs", "logs logsafe time"), ("PR.PS-05", "Stopping unwanted software", "malware"), ("PR.PS-06", "Developing securely", "code"), ("PR.IR-01", "Protecting networks", "network firewall"),
        ("PR.IR-03", "Staying available", "available backup"), ("DE.CM-01", "Watching networks", "watch"), ("DE.CM-03", "Watching what people do", "logs watch"), ("DE.CM-09", "Watching systems and data", "malware watch data"), ("DE.AE-02", "Looking into events", "watch"), ("DE.AE-03", "Putting information together", "logs"),
        ("DE.AE-06", "Telling the right people", "incident watch"), ("RS.MA-01", "Ready to respond", "incident")]),
    "soc2": Standard("SOC 2", "Trust Services Criteria 2017, for security, availability and confidentiality", "The report that customers in the United States ask service companies for.", "criteria", 38, "https://www.aicpa-cima.com/topic/audit-assurance/audit-and-assurance-greater-than-soc-2", [
        ("CC4.1", "Checking that protection works", "config"), ("CC6.1", "Protecting access to systems", "mfa passwords network rest keys"), ("CC6.2", "Adding and removing people", "accounts"), ("CC6.3", "Least privilege", "privilege"), ("CC6.6", "Protection from outside", "network public firewall"),
        ("CC6.7", "Protecting data that moves", "transit data"), ("CC6.8", "Stopping harmful software", "malware"), ("CC7.1", "Finding weak settings and vulnerabilities", "vulnerabilities config"), ("CC7.2", "Watching for attacks", "watch logs"), ("CC7.3", "Judging events", "watch"), ("CC7.4", "Responding to incidents", "incident"),
        ("CC7.5", "Recovering from incidents", "backup"), ("CC8.1", "Controlled changes", "config logs"), ("A1.2", "Backups and spare systems", "backup available"), ("C1.1", "Protecting confidential information", "rest data public")]),
    "hipaa": Standard("HIPAA", "HIPAA Security Rule, 45 CFR Part 164, Subpart C", "For health data in the United States. New rules are planned for 2027, and this follows the ones in force.", "standards", 22, "https://www.hhs.gov/hipaa/for-professionals/security/index.html", [
        ("164.308(a)(1)", "Managing risks", "vulnerabilities watch logs"), ("164.308(a)(3)", "Access of your staff", "accounts"), ("164.308(a)(4)", "Managing access to information", "privilege public"), ("164.308(a)(5)", "Malware, sign-ins and passwords", "malware passwords"), ("164.308(a)(6)", "Security incidents", "incident watch"),
        ("164.308(a)(7)", "Emergency plan and backups", "backup available"), ("164.308(a)(8)", "Regular evaluation", "config"), ("164.312(a)", "Access control and encryption", "accounts network rest keys"), ("164.312(b)", "Records of activity", "logs logsafe"), ("164.312(c)", "Protection from changes", "delete logsafe"),
        ("164.312(d)", "Proof of identity", "mfa passwords"), ("164.312(e)", "Protection on the way", "transit")]),
}


def review(store, org: int, target: int | None = None, account: str = "", only: str = "") -> list[dict]:
    """Each standard with its score. With `only`, that standard with each part and its checks."""
    where, args = narrowed(org, target, account)
    with store.lock:
        wrong = {r[0]: (r[1], r[2]) for r in store.db.execute(f"SELECT check_id, count(*), min(severity) FROM findings WHERE {where} AND {OPEN} GROUP BY check_id", args)}
        looked = {r["check_id"]: dict(r) for r in store.db.execute(f"SELECT check_id, sum(passed+failed) AS n, sum(error IS NOT NULL) AS errors FROM results WHERE {where} GROUP BY check_id", args)}
    out = []
    for key, s in STANDARDS.items():
        if only and key != only:
            continue
        parts, used = [], {}
        for number, name, topics in s.parts:
            ids = [i for i in checks_of(topics) if i in looked]
            known = [i for i in ids if looked[i]["n"] or i in wrong]
            used.update(dict.fromkeys(known))
            bad = [i for i in known if i in wrong]
            state = "open" if bad else "fine" if known else "unknown" if any(looked[i]["errors"] for i in ids) else "nothing"
            weights = [WEIGHT[ALL[i].severity] for i in known]
            left = sum(w * (1 - min(1, wrong.get(i, (0,))[0] / max(looked[i]["n"], wrong.get(i, (0,))[0], 1))) for i, w in zip(known, weights))
            part = {"number": number, "name": name, "state": state, "score": round(100 * left / sum(weights)) if known else None, "good": len(known) - len(bad), "all": len(known), "open": sum(wrong[i][0] for i in bad)}
            if only:
                part["checks"] = sorted(({"id": i, "title": ALL[i].title, "provider": ALL[i].provider, "severity": SEVERITIES[wrong[i][1]] if i in wrong else ALL[i].severity, "open": wrong.get(i, (0,))[0]} for i in known), key=lambda c: (not c["open"], SEVERITIES.index(c["severity"]), c["title"]))
            parts.append(part)
        scores = [p["score"] for p in parts if p["score"] is not None]  # each part counts the same, as it does for an auditor
        row = {"id": key, "name": s.name, "version": s.version, "about": s.about, "unit": s.unit, "link": s.link, "total": s.total, "covered": len(s.parts), "score": round(sum(scores) / len(scores)) if scores else None,
               "fine": sum(p["state"] == "fine" for p in parts), "open": sum(p["state"] == "open" for p in parts), "other": sum(p["state"] in ("unknown", "nothing") for p in parts)}
        if only:
            count = {i: sum(any(c["id"] == i for c in p["checks"]) for p in parts) for i in used}
            row["parts"] = parts
            row["first"] = sorted(({"id": i, "title": ALL[i].title, "provider": ALL[i].provider, "severity": SEVERITIES[wrong[i][1]], "open": wrong[i][0], "parts": count[i]} for i in used if i in wrong), key=lambda c: (SEVERITIES.index(c["severity"]), -c["parts"], c["title"]))[:8]
        out.append(row)
    return out
