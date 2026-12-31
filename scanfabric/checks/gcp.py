"""Google Cloud."""

from __future__ import annotations

import datetime as dt

from . import bad, good
from . import check as _check

ID, ST, NET, DB, VM, LOG = "Identity and access", "Storage and data", "Network", "Databases", "Servers and containers", "Logging"
G = "https://cloud.google.com/"
RISKY = {1433: "SQL Server", 3306: "MySQL", 5432: "PostgreSQL", 6379: "Redis", 9200: "Elasticsearch", 27017: "MongoDB", 445: "file sharing", 23: "Telnet", 21: "FTP", 11211: "Memcached"}
EVERYBODY = {"allUsers", "allAuthenticatedUsers"}


def check(id, title, severity, area, *, link="", scope="account", **kw):
    return _check("gcp-" + id, title, severity, area, provider="gcp", scope=scope, link=G + link, **kw)


def each(rows, wrong, name="name"):
    for x in rows:
        text = wrong(x)
        who = str(x.get("selfLink") or x.get("name") or x.get("id"))
        yield bad(who, text, x.get(name) or who) if text else good(who, x.get(name) or who)


# ---- identity ----------------------------------------------------------------------
@check("public-project", "Nobody outside has a role in the project", "critical", ID, why="allUsers means everybody on the internet, and allAuthenticatedUsers means everybody with a Google account.",
       fix=["Open IAM and admin, then IAM.", "Remove the roles of allUsers and allAuthenticatedUsers."], cli="gcloud projects get-iam-policy {account}", link="iam/docs/overview")
def public_project(p):
    hit = [f"{b['role']} to {m}" for b in p.policy().get("bindings") or [] for m in b.get("members") or [] if m in EVERYBODY]
    yield bad(p.account, f"Gives {', '.join(hit[:4])}.", p.account_name) if hit else good(p.account)


@check("basic-roles", "Programs do not have the Owner or Editor role", "high", ID, why="These old roles allow almost everything. A stolen key of such a service account is a stolen project.",
       fix=["Open IAM and look at what the service account really uses, under Security insights.", "Give it only those roles, then remove Owner or Editor."], link="iam/docs/recommender-overview")
def basic_roles(p):
    rows: dict[str, list[str]] = {}
    for b in p.policy().get("bindings") or []:
        for m in b.get("members") or []:
            if m.startswith("serviceAccount:") and not m.endswith("@cloudservices.gserviceaccount.com"):
                rows.setdefault(m.removeprefix("serviceAccount:"), []).append(b["role"])
    for who, roles in rows.items():
        wide = [r.removeprefix("roles/") for r in roles if r in ("roles/owner", "roles/editor")]
        yield bad(who, f"Has the {' and '.join(wide)} role.") if wide else good(who)


@check("private-accounts", "People use company accounts", "medium", ID, why="A private Gmail account keeps its access when somebody leaves, and follows none of your sign-in rules.",
       fix=["Give the person access with their company account.", "Remove the private account in IAM."], link="resource-manager/docs/organization-policy/restricting-domains")
def private(p):
    hit = sorted({m.split(":", 1)[1] for b in p.policy().get("bindings") or [] for m in b.get("members") or [] if m.startswith("user:") and m.endswith(("@gmail.com", "@googlemail.com"))})
    yield bad(p.account, f"Have access: {', '.join(hit[:5])}.", p.account_name) if hit else good(p.account)


@check("impersonation", "Nobody can act as every service account", "medium", ID, why="Given on the whole project, these roles let somebody borrow the rights of the strongest service account in it.",
       fix=["Remove the role on the project.", "Give it on the one service account that is needed."], link="iam/docs/service-account-permissions")
def impersonation(p):
    hit = sorted({m for b in p.policy().get("bindings") or [] if b["role"] in ("roles/iam.serviceAccountUser", "roles/iam.serviceAccountTokenCreator") for m in b.get("members") or []})
    yield bad(p.account, f"Given on the whole project to {', '.join(hit[:4])}.", p.account_name) if hit else good(p.account)


@check("key-age", "Service account keys are replaced every 90 days", "medium", ID, why="Key files end up in laptops, code and backups. The best key is none at all.",
       fix=["Attach the service account to the server or function instead, or use workload identity federation.", "If you need a key, create a new one, change the program, and delete the old one."], link="iam/docs/best-practices-for-managing-service-account-keys")
def key_age(p):
    now = dt.datetime.now(dt.timezone.utc)
    for a in p.list(f"https://iam.googleapis.com/v1/projects/{p.account}/serviceAccounts?pageSize=100", "accounts"):
        for k in p.ask(f"https://iam.googleapis.com/v1/{a['name']}/keys?keyTypes=USER_MANAGED").get("keys") or []:
            if not k.get("disabled"):
                n = (now - dt.datetime.fromisoformat(k["validAfterTime"].replace("Z", "+00:00"))).days
                yield bad(k["name"], f"The key is {n} days old.", a["email"]) if n > 90 else good(k["name"], a["email"])


# ---- storage ---------------------------------------------------------------------------
def buckets(p):
    return p.list(f"https://storage.googleapis.com/storage/v1/b?project={p.account}&maxResults=500&projection=full", "items")


@check("bucket-public", "No bucket is public", "critical", ST, why="Anybody on the internet can reach what is in a public bucket.",
       fix=["Look at what is in the bucket, and who needs it.", "Open the bucket, then Permissions, and remove allUsers and allAuthenticatedUsers.", "Turn on public access prevention."], cli="gcloud storage buckets update gs://{name} --public-access-prevention", link="storage/docs/using-public-access-prevention")
def bucket_public(p):
    def wrong(b):
        if (b.get("iamConfiguration") or {}).get("publicAccessPrevention") == "enforced":
            return ""
        roles = [x["role"] for x in p.ask(f"https://storage.googleapis.com/storage/v1/b/{b['name']}/iam").get("bindings") or [] if EVERYBODY & set(x.get("members") or [])]
        roles += ["its access list" for x in b.get("acl") or [] if x.get("entity") in EVERYBODY]
        return roles and f"Everybody gets in through {', '.join(sorted(set(roles))[:4])}."
    yield from each(buckets(p), wrong)


@check("bucket-uniform", "Buckets do not use access lists", "low", ST, why="Access lists on single files are easy to overlook and can make one file public.",
       fix=["Open the bucket, then Permissions.", "Switch access control to uniform. You can go back within 90 days."], cli="gcloud storage buckets update gs://{name} --uniform-bucket-level-access", link="storage/docs/uniform-bucket-level-access")
def bucket_uniform(p):
    yield from each(buckets(p), lambda b: not ((b.get("iamConfiguration") or {}).get("uniformBucketLevelAccess") or {}).get("enabled") and "Access lists are still in use.")


@check("bigquery-public", "No BigQuery dataset is public", "critical", ST, why="Anybody with a Google account can read the tables.",
       fix=["In BigQuery, open the dataset, then Sharing and Permissions.", "Remove allUsers and allAuthenticatedUsers."], link="bigquery/docs/dataset-access-controls")
def bigquery(p):
    for d in p.list(f"https://bigquery.googleapis.com/bigquery/v2/projects/{p.account}/datasets?maxResults=500", "datasets"):
        name = d["datasetReference"]["datasetId"]
        rows = p.ask(f"https://bigquery.googleapis.com/bigquery/v2/projects/{p.account}/datasets/{name}").get("access") or []
        yield bad(d["id"], "Everybody can read this dataset.", name) if any(a.get("specialGroup") == "allAuthenticatedUsers" or a.get("iamMember") in EVERYBODY for a in rows) else good(d["id"], name)


# ---- network -----------------------------------------------------------------------------
def opened(f: dict, ports) -> list[int]:
    if f.get("disabled") or f.get("direction") != "INGRESS" or not {"0.0.0.0/0", "::/0"} & set(f.get("sourceRanges") or []):
        return []
    out = set()
    for a in f.get("allowed") or []:
        if a["IPProtocol"] in ("all", "tcp", "6"):
            for r in a.get("ports") or ["0-65535"]:
                low, _, high = r.partition("-")
                out |= {n for n in ports if int(low) <= n <= int(high or low)}
    return sorted(out)


def firewalls(p):
    return p.list(f"https://compute.googleapis.com/compute/v1/projects/{p.account}/global/firewalls", "items")


@check("firewall-admin", "Remote access to servers is closed to the internet", "high", NET, why="SSH (22) and Remote Desktop (3389) that are open to everybody get attacked all day.",
       fix=["Use Identity-Aware Proxy to reach servers. It needs only the range 35.235.240.0/20.", "Change the rule's source to that range or to your own addresses, or delete the rule."], cli="gcloud compute firewall-rules update {name} --project {account} --source-ranges 35.235.240.0/20", link="iap/docs/using-tcp-forwarding")
def fw_admin(p):
    yield from each(firewalls(p), lambda f: (hit := opened(f, (22, 3389))) and f"Port {' and '.join(map(str, hit))} open to everybody in network {f['network'].rsplit('/', 1)[1]}.")


@check("firewall-risky", "Databases and management ports are closed to the internet", "high", NET, why="Databases, caches and management tools are not built to face the internet.",
       fix=["Find out which application uses the port.", "Change the rule's source to that application's subnet, or delete the rule."], link="firewall/docs/using-firewalls")
def fw_risky(p):
    yield from each(firewalls(p), lambda f: (hit := opened(f, RISKY)) and f"Open to everybody: {', '.join(f'{n} ({RISKY[n]})' for n in hit[:6])}.")


@check("default-network", "The default network is not used", "low", NET, why="Google's default network comes with rules that allow SSH and Remote Desktop from everywhere.",
       fix=["Create a network with only the subnets and rules you need.", "Move the servers there, and delete the default network."], cli="gcloud compute networks delete default --project {account}", link="vpc/docs/vpc#default-network")
def default_network(p):
    names = [n["name"] for n in p.list(f"https://compute.googleapis.com/compute/v1/projects/{p.account}/global/networks", "items")]
    yield bad(p.account, "The default network still exists.", p.account_name) if "default" in names else good(p.account)


@check("flow-logs", "Subnets keep a record of their traffic", "low", NET, why="Flow logs show which machines talked to whom, which you need to follow an intruder.",
       fix=["Open VPC network and the subnet, and edit it.", "Turn on flow logs. A sample rate of 0.5 is a good start."], link="vpc/docs/using-flow-logs")
def flow_logs(p):
    yield from each((s for s in p.compute("subnetworks") if s.get("purpose", "PRIVATE") == "PRIVATE"), lambda s: not ((s.get("logConfig") or {}).get("enable") or s.get("enableFlowLogs")) and f"Flow logs are off. Region: {s['region'].rsplit('/', 1)[1]}")


# ---- servers ---------------------------------------------------------------------------------
def servers(p):
    return [i for i in p.compute("instances") if i.get("status") != "TERMINATED"]


@check("vm-public-ip", "Servers have no public address", "medium", VM, why="A server with a public address is one firewall mistake away from the internet.",
       fix=["Put a load balancer in front, and use Cloud NAT for updates.", "Edit the server and set its external address to None."], link="compute/docs/ip-addresses")
def vm_ip(p):
    yield from each(servers(p), lambda i: any(n.get("accessConfigs") for n in i.get("networkInterfaces") or []) and "The server has a public address.")


@check("vm-default-account", "Servers do not run with full access to the project", "high", VM, why="The default service account usually has the Editor role. Whoever gets into the server then controls the project.",
       fix=["Create a service account with only the roles this server needs.", "Stop the server, change its service account, and start it."], link="compute/docs/access/create-enable-service-accounts-for-instances")
def vm_account(p):
    yield from each(servers(p), lambda i: any(a["email"].endswith("-compute@developer.gserviceaccount.com") and "https://www.googleapis.com/auth/cloud-platform" in (a.get("scopes") or []) for a in i.get("serviceAccounts") or []) and "Uses the default service account with full access.")


@check("os-login", "SSH access goes through company accounts", "medium", VM, why="With OS Login, access ends when you remove somebody. Keys stored in the project's metadata stay.",
       fix=["Give people the role Compute OS Login.", "In Compute Engine, open Metadata, and add enable-oslogin with the value TRUE."], cli="gcloud compute project-info add-metadata --project {account} --metadata enable-oslogin=TRUE", link="compute/docs/oslogin")
def os_login(p):
    meta = {m["key"]: m.get("value", "") for m in (p.ask(f"https://compute.googleapis.com/compute/v1/projects/{p.account}").get("commonInstanceMetadata") or {}).get("items") or []}
    if servers(p):
        yield good(p.account) if meta.get("enable-oslogin", "").lower() == "true" else bad(p.account, "OS Login is off for the project.", p.account_name)


@check("vm-shielded", "Servers check that their system was not changed", "low", VM, why="Shielded VM notices malware that starts before the operating system.",
       fix=["Stop the server and edit it.", "Under Security, turn on vTPM and integrity monitoring."], cli="gcloud compute instances update {name} --shielded-vtpm --shielded-integrity-monitoring", link="compute/shielded-vm/docs/shielded-vm")
def shielded(p):
    yield from each(servers(p), lambda i: not all((i.get("shieldedInstanceConfig") or {}).get(k) for k in ("enableVtpm", "enableIntegrityMonitoring")) and "vTPM or integrity monitoring is off.")


@check("gke-access", "Kubernetes control planes are not open to the internet", "high", VM, why="An open endpoint can be attacked with stolen tokens and new Kubernetes flaws from anywhere.",
       fix=["Open the cluster, then Control plane networking.", "Turn on authorised networks with your own addresses, or turn off the external endpoint."], link="kubernetes-engine/docs/how-to/latest/network-isolation")
def gke(p):
    def wrong(c):
        ip = ((c.get("controlPlaneEndpointsConfig") or {}).get("ipEndpointsConfig") or {})
        m = c.get("masterAuthorizedNetworksConfig") or ip.get("authorizedNetworksConfig") or {}
        closed = (c.get("privateClusterConfig") or {}).get("enablePrivateEndpoint") or ip.get("enabled") is False or "enablePublicEndpoint" in ip and not ip["enablePublicEndpoint"]
        return not closed and (not m.get("enabled") or any(b.get("cidrBlock") == "0.0.0.0/0" for b in m.get("cidrBlocks") or [])) and "Everybody can reach the cluster's endpoint."
    yield from each(p.ask(f"https://container.googleapis.com/v1/projects/{p.account}/locations/-/clusters").get("clusters") or [], wrong)


# ---- databases ----------------------------------------------------------------------------------
def databases(p):
    return [d for d in p.list(f"https://sqladmin.googleapis.com/v1/projects/{p.account}/instances", "items") if d.get("instanceType") != "ON_PREMISES_INSTANCE"]


def ip(d: dict) -> dict:
    return (d.get("settings") or {}).get("ipConfiguration") or {}


@check("sql-open", "Cloud SQL does not accept the whole internet", "critical", DB, why="A database that everybody can reach is found and attacked with password guesses within hours.",
       fix=["Open the instance, then Connections and Networking.", "Remove 0.0.0.0/0 from the authorised networks. Use a private address or the Cloud SQL Auth Proxy."], link="sql/docs/mysql/authorize-networks")
def sql_open(p):
    yield from each(databases(p), lambda d: any(n.get("value") in ("0.0.0.0/0", "::/0") for n in ip(d).get("authorizedNetworks") or []) and "The whole internet is an authorised network.")


@check("sql-tls", "Cloud SQL only accepts encrypted connections", "high", DB, why="Otherwise passwords and data can travel in the clear.",
       fix=["Open the instance, then Connections and Security.", "Choose to allow only SSL connections."], cli="gcloud sql instances patch {name} --project {account} --ssl-mode ENCRYPTED_ONLY", link="sql/docs/mysql/configure-ssl-instance")
def sql_tls(p):
    yield from each(databases(p), lambda d: ip(d).get("sslMode") not in ("ENCRYPTED_ONLY", "TRUSTED_CLIENT_CERTIFICATE_REQUIRED") and not ip(d).get("requireSsl") and "Connections without encryption are accepted.")


@check("sql-backups", "Cloud SQL makes backups", "high", DB, why="Without backups, a mistake or an attack destroys the data for good.",
       fix=["Open the instance, then Backups.", "Turn on automated backups and point-in-time recovery."], cli="gcloud sql instances patch {name} --project {account} --backup-start-time 20:00", link="sql/docs/mysql/backup-recovery/backups")
def sql_backups(p):
    yield from each((d for d in databases(p) if d.get("instanceType") != "READ_REPLICA_INSTANCE"), lambda d: not ((d.get("settings") or {}).get("backupConfiguration") or {}).get("enabled") and "Automated backups are off.")


# ---- logging ---------------------------------------------------------------------------------------
@check("data-access-logs", "Reading and changing data is recorded", "medium", LOG, why="Google records changes to settings by itself, but not who read or changed your data. These logs can be large, so look at the cost first.",
       fix=["Open IAM and admin, then Audit logs.", "Under the default configuration, turn on Admin read, Data read and Data write."], link="logging/docs/audit/configure-data-access")
def data_logs(p):
    on = {x["logType"] for a in p.policy().get("auditConfigs") or [] if a["service"] == "allServices" for x in a.get("auditLogConfigs") or [] if not x.get("exemptedMembers")}
    yield good(p.account) if {"DATA_READ", "DATA_WRITE"} <= on else bad(p.account, "Data access logs are not on for all services.", p.account_name)


@check("log-sink", "Logs are also kept somewhere else", "low", LOG, why="Google deletes most logs after 30 days. You often find out about an intrusion later than that.",
       fix=["Open Logging, then Log router, and create a sink without a filter.", "Send it to a bucket in a separate project, with a retention policy."], link="logging/docs/export/configure_export_v2")
def sink(p):
    own = [s for s in p.list(f"https://logging.googleapis.com/v2/projects/{p.account}/sinks", "sinks") if s["name"] not in ("_Default", "_Required") and not s.get("disabled") and not s.get("filter")]
    yield good(p.account) if own else bad(p.account, "No sink sends all logs to another place.", p.account_name)


# ---- the organisation ------------------------------------------------------------------------
def held(p, *roles) -> list[str]:
    return sorted({m for b in p.policy().get("bindings") or [] if b["role"] in roles for m in b.get("members") or []})


def rules(p, constraint: str) -> list[dict]:
    """The rules of an organisation policy, with Google's default when nobody set it."""
    return (p.ask(f"https://orgpolicy.googleapis.com/v2/{p.account}/policies/{constraint}:getEffectivePolicy").get("spec") or {}).get("rules") or []


def enforced(p, *constraints) -> bool:
    return any(r.get("enforce") for c in constraints for r in rules(p, c))


def org_check(id, title, severity, area, constraint="", **kw):
    """A check of the organisation. With a constraint it only asks whether that policy is on."""
    add = check("org-" + id, title, severity, area, scope="organization", **kw)
    if not constraint:
        return add

    def run(p):
        yield good(p.account, p.account_name) if enforced(p, *constraint.split()) else bad(p.account, "The policy is not on for the whole organisation. Single projects may still have it.", p.account_name)
    return add(run)


ORG_POLICY = "Open IAM and admin, then Organization policies, and choose your organisation at the top."


@org_check("wide-roles", "Nobody is owner or editor of the whole organisation", "high", ID, why="Such a person or program can read, change and delete everything in every project, now and in the future.",
           fix=["Open IAM with your organisation chosen at the top.", "Give each one a role for their work, on the folder or project they need.", "Remove Owner and Editor on the organisation."], cli="gcloud organizations get-iam-policy {account}", link="iam/docs/using-iam-securely")
def org_wide(p):
    hit = held(p, "roles/owner", "roles/editor")
    yield bad(p.account, f"Owner or editor of everything: {', '.join(hit[:5])}{' and more' if len(hit) > 5 else ''}.", p.account_name) if hit else good(p.account, p.account_name)


@org_check("outsiders", "No private or public account has a role on the organisation", "critical", ID, why="A role on the organisation holds in every project. A private Gmail account keeps it when the person leaves, and allUsers would mean everybody.",
           fix=["Open IAM with your organisation chosen at the top.", "Give the person access with their company account, then remove the private one."], cli="gcloud organizations get-iam-policy {account}", link="resource-manager/docs/access-control-org")
def org_outsiders(p):
    hit = sorted({m for b in p.policy().get("bindings") or [] for m in b.get("members") or [] if m in EVERYBODY or m.startswith("user:") and m.endswith(("@gmail.com", "@googlemail.com"))})
    yield bad(p.account, f"Have a role on everything: {', '.join(m.split(':', 1)[-1] for m in hit[:5])}.", p.account_name) if hit else good(p.account, p.account_name)


@org_check("admins", "Few people administer the organisation", "medium", ID, why="An organisation administrator can give themselves any right in any project.",
           fix=["Keep two to four people, or one group, as Organization Administrator.", "Remove the role from everybody else, and from programs."], cli="gcloud organizations get-iam-policy {account}", link="resource-manager/docs/access-control-org")
def org_admins(p):
    hit = held(p, "roles/resourcemanager.organizationAdmin")
    programs = [m for m in hit if m.startswith("serviceAccount:")]
    text = f"Programs are administrators: {', '.join(m.split(':', 1)[1] for m in programs[:4])}." if programs else f"{len(hit)} accounts and groups are administrators." if len(hit) > 4 else ""
    yield bad(p.account, text, p.account_name) if text else good(p.account, p.account_name)


@org_check("domains", "Only your own people can be given access", "high", ID, why="Without this limit, anybody with the right to share can let in any Google account, or everybody, by mistake or on purpose.",
           fix=[ORG_POLICY, "Open Domain restricted sharing, and allow only the customer ID of your own Google Workspace or Cloud Identity.", "Look first at which outside partners have access, because they cannot be added any more."], link="resource-manager/docs/organization-policy/restricting-domains")
def org_domains(p):
    fine = any(r.get("denyAll") or (r.get("values") or {}).get("allowedValues") for r in rules(p, "iam.allowedPolicyMemberDomains")) or enforced(p, "iam.managed.allowedPolicyMembers")
    yield good(p.account, p.account_name) if fine else bad(p.account, "Accounts from any domain can be given access.", p.account_name)


org_check("key-creation", "Key files for service accounts cannot be created", "medium", ID, "iam.managed.disableServiceAccountKeyCreation iam.disableServiceAccountKeyCreation", why="Key files that leak are one of the most common ways into Google Cloud, and most programs do not need them.",
          fix=[ORG_POLICY, "Turn on Disable service account key creation.", "Make an exception for single projects that cannot work without a key, such as the one that this scan uses."], link="organization-policy/restrict-service-accounts")
org_check("default-grants", "Default service accounts do not become editors by themselves", "medium", ID, "iam.automaticIamGrantsForDefaultServiceAccounts", why="Otherwise the first server in each new project can change almost everything in it.",
          fix=[ORG_POLICY, "Turn on Disable Automatic IAM Grants for Default Service Accounts.", "It holds only for new projects, so remove the Editor role in the old ones."], link="organization-policy/restrict-service-accounts")
org_check("public-buckets", "No project can make a bucket public", "medium", ST, "storage.publicAccessPrevention", why="This one setting stops public buckets everywhere, also in projects that do not exist yet.",
          fix=["Find the buckets that are public on purpose, such as for a website.", ORG_POLICY, "Turn on Enforce Public Access Prevention, with an exception for the projects of those buckets."], link="storage/docs/using-public-access-prevention")
org_check("default-network", "New projects start without the default network", "low", NET, "compute.skipDefaultNetworkCreation", why="Google's default network allows SSH and Remote Desktop from everywhere.",
          fix=[ORG_POLICY, "Turn on Skip default network creation."], link="resource-manager/docs/organization-policy/org-policy-constraints")


@org_check("logs", "Logs of all projects are kept in one place", "medium", LOG, why="Somebody who takes over a project can delete its logs. A copy that belongs to the organisation stays.",
           fix=["Create a log bucket or storage bucket in a project that only the security team can enter.", "With your organisation chosen at the top, open Logging, then Log router, and create a sink to it that includes the logs of all child resources."], link="logging/docs/export/aggregated_sinks")
def org_logs(p):
    sinks = p.list(f"https://logging.googleapis.com/v2/{p.account}/sinks", "sinks")
    yield good(p.account, p.account_name) if any(s.get("includeChildren") and not s.get("disabled") for s in sinks) else bad(p.account, "No log sink of the organisation includes its projects.", p.account_name)
