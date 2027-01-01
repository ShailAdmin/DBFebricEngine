"""What the clouds' own security services found: GuardDuty, Inspector, Macie, IAM Access Analyzer and Security Hub in AWS,
Defender for Cloud in Azure, Security Command Center in Google Cloud.

These findings are copied at each scan and stay apart from the checks of this service, so they change no score. Security Hub
also collects the findings of the other AWS services. They are taken from the service itself, and from Security Hub only
when the service could not be asked."""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections import defaultdict
from typing import Any, Callable, NamedTuple

from botocore.exceptions import BotoCoreError, ClientError

from .checks import SEVERITIES
from .providers import Failed

log = logging.getLogger("scanfabric")
MOST = 500     # of one service in one place, the worst first
KEEP = 10_000  # of one account
GUARD, INSPECTOR, MACIE, ACCESS, HUB = "GuardDuty", "Inspector", "Macie", "IAM Access Analyzer", "Security Hub"
DEFENDER, ADVICE, CENTER = "Defender for Cloud alerts", "Defender for Cloud recommendations", "Security Command Center"
CLOUD = {GUARD: "aws", INSPECTOR: "aws", MACIE: "aws", ACCESS: "aws", HUB: "aws", DEFENDER: "azure", ADVICE: "azure", CENTER: "gcp"}


class Alert(NamedTuple):
    rid: str
    severity: str
    title: str
    detail: str = ""
    resource: str = ""
    name: str = ""
    fix: str = ""
    link: str = ""    # where the steps are, or the finding itself
    at: float | None = None
    kind: str = ""    # what kind of problem the service calls it


class Off(Exception):
    """The service is not turned on here."""


def stamp(v: Any) -> float | None:
    if isinstance(v, dt.datetime):
        return v.timestamp()
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def last(rid: str) -> str:
    return rid.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]


# ---- AWS ------------------------------------------------------------------------------
def some(p, service: str, operation: str, key: str, most: int = MOST, **kw: Any) -> list:
    """The first answers of a list that can be very long."""
    from .aws import words
    try:
        return list(p.client(service).get_paginator(operation).paginate(PaginationConfig={"MaxItems": most}, **kw).search(key))
    except (ClientError, BotoCoreError) as exc:
        raise words(exc) from None


def guardduty(p) -> list[Alert]:
    found = []
    detectors = p.all("guardduty", "list_detectors", "DetectorIds")
    if not any(p.get("guardduty", "get_detector", DetectorId=d)["Status"] == "ENABLED" for d in detectors):
        raise Off()
    for d in detectors:
        ids = some(p, "guardduty", "list_findings", "FindingIds[]", DetectorId=d, SortCriteria={"AttributeName": "severity", "OrderBy": "DESC"},
                   FindingCriteria={"Criterion": {"service.archived": {"Eq": ["false"]}, "accountId": {"Eq": [p.account]}}})
        for i in range(0, len(ids), 50):
            for f in p.get("guardduty", "get_findings", DetectorId=d, FindingIds=ids[i:i + 50])["Findings"]:
                n, r = float(f["Severity"]), f.get("Resource") or {}
                name = next((str(x) for x in ((r.get("InstanceDetails") or {}).get("InstanceId"), *(b.get("Name") for b in r.get("S3BucketDetails") or []), (r.get("EksClusterDetails") or {}).get("Name"), (r.get("LambdaDetails") or {}).get("FunctionName"),
                                              (r.get("RdsDbInstanceDetails") or {}).get("DbInstanceIdentifier"), (r.get("EcsClusterDetails") or {}).get("Name"), (r.get("AccessKeyDetails") or {}).get("UserName")) if x), r.get("ResourceType") or "")
                times = (f.get("Service") or {}).get("Count")
                found.append(Alert(f["Id"], "critical" if n >= 9 else "high" if n >= 7 else "medium" if n >= 4 else "low", f.get("Title") or f["Type"], (f.get("Description") or "") + (f" Seen {times:,} times." if times and times > 1 else ""), f.get("Arn", ""), name,
                                   "Find out first whether this was you. If not, follow the steps of AWS for this kind of finding.", "https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_remediate.html", stamp(f.get("UpdatedAt")), f["Type"]))
    return found


def inspector(p) -> list[Alert]:
    got = p.get("inspector2", "batch_get_account_status", accountIds=[p.account])["accounts"]
    if not any(s.get("status") == "ENABLED" for a in got for s in (a.get("resourceState") or {}).values()):
        raise Off()
    found = []
    for f in some(p, "inspector2", "list_findings", "findings[]", sortCriteria={"field": "SEVERITY", "sortOrder": "DESC"},
                  filterCriteria={"findingStatus": [{"comparison": "EQUALS", "value": "ACTIVE"}], "awsAccountId": [{"comparison": "EQUALS", "value": p.account}]}):
        level = {"CRITICAL": "critical", "HIGH": "high", "MEDIUM": "medium", "LOW": "low", "UNTRIAGED": "low"}.get(f["severity"])
        if level:
            r, how = (f.get("resources") or [{}])[0], (f.get("remediation") or {}).get("recommendation") or {}
            packages = (f.get("packageVulnerabilityDetails") or {}).get("vulnerablePackages") or []
            new = ", ".join(sorted({f"{x['name']} {x['fixedInVersion']}" for x in packages if x.get("fixedInVersion") and x["fixedInVersion"] != "NotAvailable"})[:6])
            text = how.get("text") if how.get("text") and how["text"] != "None Provided" else ""
            found.append(Alert(f["findingArn"], level, f.get("title") or f["type"], (f.get("description") or "")[:600] + (" There is a known way to attack it." if f.get("exploitAvailable") == "YES" else ""), r.get("id", ""), (r.get("tags") or {}).get("Name") or last(r.get("id", "")),
                               " ".join(x for x in (f"Update to {new}." if new else "", text) if x) or "There is no update yet. Limit who can reach it until there is one.", how.get("Url") or (f.get("packageVulnerabilityDetails") or {}).get("sourceUrl") or "", stamp(f.get("updatedAt") or f.get("lastObservedAt")), f["type"]))
    return found


def macie(p) -> list[Alert]:
    try:
        on = p.get("macie2", "get_macie_session").get("status") == "ENABLED"
    except p.Failed as exc:
        if "not enabled" not in str(exc):
            raise
        on = False
    if not on:
        raise Off()
    ids = some(p, "macie2", "list_findings", "findingIds[]", sortCriteria={"attributeName": "severity.score", "orderBy": "DESC"}, findingCriteria={"criterion": {"archived": {"eq": ["false"]}, "accountId": {"eq": [p.account]}}})
    found = []
    for i in range(0, len(ids), 50):
        for f in p.get("macie2", "get_findings", findingIds=ids[i:i + 50])["findings"]:
            r = f.get("resourcesAffected") or {}
            b, o = r.get("s3Bucket") or {}, r.get("s3Object") or {}
            found.append(Alert(f["id"], {"High": "high", "Medium": "medium"}.get((f.get("severity") or {}).get("description"), "low"), f.get("title") or f["type"], f.get("description") or "", b.get("arn", ""), o.get("path") or b.get("name", ""),
                               "Check whether this data belongs there and who can read it. Move it, or limit the access.", "https://docs.aws.amazon.com/macie/latest/user/findings-types.html", stamp(f.get("updatedAt")), f["type"]))
    return found


def access(p) -> list[Alert]:
    analyzers = [a for a in p.all("accessanalyzer", "list_analyzers", "analyzers") if a.get("status") == "ACTIVE" and a.get("type") in ("ACCOUNT", "ORGANIZATION")]
    if not analyzers:
        raise Off()
    found: dict[tuple, Alert] = {}
    for a in analyzers:
        for f in some(p, "accessanalyzer", "list_findings", "findings[]", analyzerArn=a["arn"], filter={"status": {"eq": ["ACTIVE"]}, "resourceOwnerAccount": {"eq": [p.account]}}):
            who = ", ".join((f.get("principal") or {}).values()) or "somebody outside"
            kind = f["resourceType"].removeprefix("AWS::").replace("::", " ")
            found.setdefault((f.get("resource"), who), Alert(f["id"], "high" if f.get("isPublic") else "low", f"{kind} can be used from outside", "Open to everybody." if f.get("isPublic") else f"Open to {who}.", f.get("resource", ""), last(f.get("resource", "")),
                             "If this access is meant to be, archive the finding in IAM Access Analyzer. If not, change the policy of the resource.", "https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-findings-remediate.html", stamp(f.get("updatedAt")), f["resourceType"]))
    return list(found.values())


def hub(p, asked: set[str]) -> list[Alert]:
    """`asked` are the services whose findings are here already."""
    try:
        p.get("securityhub", "describe_hub")
    except p.Failed as exc:
        if exc.code in ("InvalidAccessException", "ResourceNotFoundException"):
            raise Off() from None
        raise
    equal = lambda *v: [{"Value": x, "Comparison": "EQUALS"} for x in v]  # noqa: E731
    found: list[Alert] = []
    for label in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
        if len(found) >= MOST:
            break
        want = {"RecordState": equal("ACTIVE"), "WorkflowStatus": equal("NEW", "NOTIFIED"), "SeverityLabel": equal(label), "AwsAccountId": equal(p.account), "Region": equal(p.region)}
        if asked:
            want["ProductName"] = [{"Value": x, "Comparison": "NOT_EQUALS"} for x in sorted(asked)]
        for f in some(p, "securityhub", "get_findings", "Findings[]", MOST - len(found), Filters=want):
            r, how = (f.get("Resources") or [{}])[0], (f.get("Remediation") or {}).get("Recommendation") or {}
            product = f.get("ProductName") or HUB
            found.append(Alert(f["Id"], label.lower(), f["Title"], (f.get("Description") or "")[:600] + (f" Found by {product}." if product not in (HUB, "Security Hub CSPM") else ""), r.get("Id", ""), last(r.get("Id", "")), how.get("Text") or "", how.get("Url") or f.get("SourceUrl") or "",
                               stamp(f.get("UpdatedAt")), (f.get("Compliance") or {}).get("SecurityControlId") or (f.get("Types") or [""])[0]))
    return found


# ---- Azure and Google Cloud ------------------------------------------------------------
def defender(p) -> list[Alert]:
    found = []
    for a in p.list("Microsoft.Security/alerts", "2022-01-01"):
        x = a.get("properties") or {}
        if x.get("status") in ("Active", "InProgress") and x.get("severity") in ("High", "Medium", "Low"):
            rid = next((str(r["azureResourceId"]) for r in x.get("resourceIdentifiers") or [] if r.get("azureResourceId")), "")
            found.append(Alert(a["id"], x["severity"].lower(), x.get("alertDisplayName") or x.get("alertType") or "Alert", (x.get("description") or "")[:600], rid, x.get("compromisedEntity") or last(rid), " ".join(x.get("remediationSteps") or []),
                               x["alertUri"] if str(x.get("alertUri")).startswith("https://") else "", stamp(x.get("timeGeneratedUtc")), x.get("alertType") or ""))
    return found


def advice(p) -> list[Alert]:
    rows = [a for a in p.list("Microsoft.Security/assessments", "2020-01-01") if ((a.get("properties") or {}).get("status") or {}).get("code") == "Unhealthy"]
    about = {m["name"]: m.get("properties") or {} for m in p.list("Microsoft.Security/assessmentMetadata", "2020-01-01")} if rows else {}
    found = []
    for a in rows:
        x = a["properties"]
        m, rid = x.get("metadata") or about.get(a["name"]) or {}, str((x.get("resourceDetails") or {}).get("id") or (x.get("resourceDetails") or {}).get("Id") or "")
        link = str((x.get("links") or {}).get("azurePortalUri") or (x.get("links") or {}).get("azurePortal") or "")
        found.append(Alert(a["id"], str(m.get("severity") or "Medium").lower(), x.get("displayName") or m.get("displayName") or a["name"], plain(m.get("description") or ""), rid, last(rid), plain(m.get("remediationDescription") or ""),
                           link if link.startswith("https://") else f"https://{link}" if link else "", stamp((x.get("status") or {}).get("statusChangeDate")), ", ".join(m.get("categories") or [])))
    return found


def plain(text: str) -> str:
    """Microsoft sends these texts with HTML in them."""
    import html
    import re
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", text))).strip()[:900]


def center(p) -> list[Alert]:
    found = []
    for x in p.list(f"https://securitycenter.googleapis.com/v2/projects/{p.account}/sources/-/locations/global/findings?pageSize=1000&filter=state%3D%22ACTIVE%22%20AND%20NOT%20mute%3D%22MUTED%22", "listFindingsResults"):
        f, r = x["finding"], x.get("resource") or {}
        level = str(f.get("severity")).lower()
        if level in SEVERITIES:
            title = str(f.get("category") or "Finding")
            found.append(Alert(f["name"], level, title.replace("_", " ").capitalize() if title.isupper() else title, (f.get("description") or "")[:600], f.get("resourceName") or "", r.get("displayName") or last(f.get("resourceName") or ""), plain(f.get("nextSteps") or ""),
                               f["externalUri"] if str(f.get("externalUri")).startswith("https://") else "", stamp(f.get("eventTime")), str(f.get("findingClass") or "")))
    return found


# ---- each scan ------------------------------------------------------------------------
def examine(place, kind: str) -> dict[str, tuple[str, list[Alert], str]]:
    """Service -> (on, off or error, its findings with the worst first, why it could not be asked or what is left out)."""
    asks: dict[str, Callable] = {}
    if kind == "aws" and "region" in place.scopes:
        asks = {GUARD: guardduty, INSPECTOR: inspector, MACIE: macie, ACCESS: access}
    elif kind == "azure" and "account" in place.scopes:
        asks = {DEFENDER: defender, ADVICE: advice}
    elif kind == "gcp" and "account" in place.scopes:
        asks = {CENTER: center}
    out: dict[str, tuple[str, list[Alert], str]] = {}

    def one(service: str, ask: Callable[[], list[Alert]]) -> None:
        try:
            if kind == "aws" and not place.there({GUARD: "guardduty", INSPECTOR: "inspector2", MACIE: "macie2", ACCESS: "accessanalyzer", HUB: "securityhub"}[service], None):
                return
            found = sorted(ask(), key=lambda a: SEVERITIES.index(a.severity))
            out[service] = "on", found[:MOST], f"Only the {MOST} most serious findings are kept for each region." if len(found) >= MOST else ""
        except Off:
            out[service] = "off", [], ""
        except Failed as exc:
            out[service] = ("off", [], "") if exc.code == "NotOffered" else ("error", [], str(exc))
        except Exception as exc:
            log.exception("findings of %s broke in %s", service, place.region)
            out[service] = "error", [], f"This stopped with an error ({type(exc).__name__}). Please report it."
    for service, ask in asks.items():
        one(service, lambda ask=ask: ask(place))
    if GUARD in asks:
        one(HUB, lambda: hub(place, {s for s, (state, *_) in out.items() if state == "on"}))
    return out


def save(store, sid: int, target: dict, account: str, name: str, results: dict[str, dict]) -> None:
    now, tid, org, left = time.time(), target["id"], target["org_id"], KEEP
    with store.together():
        db = store.db
        old = {r["rid"]: r["first_seen"] for r in db.execute("SELECT rid, first_seen FROM alerts WHERE target_id=? AND account=?", (tid, account))}
        db.execute("DELETE FROM alert_sources WHERE target_id=? AND account=?", (tid, account))
        for region, services in results.items():
            for service, (state, found, note) in services.items():
                db.execute("INSERT INTO alert_sources(org_id, target_id, account, account_name, region, service, state, note) VALUES (?,?,?,?,?,?,?,?)", (org, tid, account, name, region, service, state, note))
                if state == "error":  # what was found before stays, because nobody looked
                    db.execute("UPDATE alerts SET scan_id=? WHERE target_id=? AND account=? AND region=? AND service=?", (sid, tid, account, region, service))
                    continue
                db.executemany("INSERT OR REPLACE INTO alerts(org_id, target_id, account, account_name, region, service, rid, severity, title, kind, detail, resource, name, fix, link, at, first_seen, scan_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               [(org, tid, account, name, region, service, a.rid, SEVERITIES.index(a.severity), a.title[:300], a.kind, a.detail, a.resource, a.name[:300], a.fix, a.link if a.link.startswith("https://") else "", a.at, old.get(a.rid, now), sid) for a in found[:left]])
                left = max(0, left - len(found))
        db.execute("DELETE FROM alerts WHERE target_id=? AND account=? AND scan_id<>?", (tid, account, sid))


# ---- what the console shows --------------------------------------------------------------
def _where(org: int, target: int | None, account: str, service: str = "", level: str = "", text: str = "") -> tuple[str, list]:
    where, args = "org_id=?", [org]
    for column, value in (("target_id", target), ("account", account), ("service", service)):
        if value:
            where, args = f"{where} AND {column}=?", [*args, value]
    if level in SEVERITIES:
        where, args = where + " AND severity=?", [*args, SEVERITIES.index(level)]
    if text:
        where, args = where + " AND (instr(lower(title), ?) OR instr(lower(name), ?) OR instr(lower(resource), ?))", [*args, *[text.lower()] * 3]
    return where, args


def services(store, org: int, target: int | None = None, account: str = "") -> list[dict]:
    """Each service that fits the connected clouds: where it is on, and what it has found."""
    where, args = _where(org, target, account)
    out: dict[str, dict] = {}
    notes: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for r in store.all(f"SELECT account, account_name, region, service, state, note FROM alert_sources WHERE {where}", *args):
        s = out.setdefault(r["service"], {"service": r["service"], "provider": CLOUD[r["service"]], "on": 0, "off": 0, "error": 0, "levels": dict.fromkeys(SEVERITIES, 0), "notes": []})
        s[r["state"]] += 1
        if r["note"]:
            notes[r["service"]][r["note"]].add(f"{r['account_name']}{', ' + r['region'] if r['region'] != 'global' else ''}")
    for r in store.all(f"SELECT service, severity, count(*) AS n FROM alerts WHERE {where} GROUP BY service, severity", *args):
        if r["service"] in out:
            out[r["service"]]["levels"][SEVERITIES[r["severity"]]] = r["n"]
    for service, texts in notes.items():
        out[service]["notes"] = [{"text": t, "where": sorted(w)[:5], "n": len(w)} for t, w in sorted(texts.items(), key=lambda x: -len(x[1]))[:5]]
    return sorted(out.values(), key=lambda s: list(CLOUD).index(s["service"]))


def groups(store, org: int, target: int | None, account: str, service: str, level: str, text: str, most: int = 200) -> dict:
    """The same problem in many places is one line."""
    where, args = _where(org, target, account, service, level, text)
    rows = store.all(f"SELECT min(id) AS id, service, title, min(severity) AS severity, count(*) AS n, count(DISTINCT target_id || ' ' || account) AS accounts, max(at) AS at, min(name) AS example FROM alerts WHERE {where} "
                     f"GROUP BY service, title ORDER BY severity, n DESC, title LIMIT {most + 1}", *args)
    return {"rows": [{**dict(r), "severity": SEVERITIES[r["severity"]]} for r in rows[:most]], "more": len(rows) > most, "n": store.one(f"SELECT count(*) AS n FROM alerts WHERE {where}", *args)["n"]}


def group(store, org: int, id: int, target: int | None, account: str) -> dict | None:
    """One line of the list, with each place where it was found. The id is one of them."""
    one = store.one("SELECT * FROM alerts WHERE id=? AND org_id=?", id, org)
    if not one:
        return None
    where, args = _where(org, target, account, one["service"])
    rows = store.all(f"SELECT id, target_id, account, account_name, region, severity, detail, resource, name, fix, link, at, first_seen FROM alerts WHERE {where} AND title=? ORDER BY severity, account_name, name LIMIT 200", *args, one["title"])
    n = store.one(f"SELECT count(*) AS n FROM alerts WHERE {where} AND title=?", *args, one["title"])["n"]
    return {"service": one["service"], "provider": CLOUD[one["service"]], "title": one["title"], "kind": one["kind"], "severity": SEVERITIES[min([r["severity"] for r in rows] or [one["severity"]])], "n": n, "found": [{**dict(r), "severity": SEVERITIES[r["severity"]]} for r in rows]}
