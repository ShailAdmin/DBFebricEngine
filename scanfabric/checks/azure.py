"""Microsoft Azure."""

from __future__ import annotations

from . import bad, good
from . import check as _check

ID, ST, NET, DB, APP, LOG = "Identity and access", "Storage and keys", "Network", "Databases", "Applications and containers", "Logging and protection"
MS = "https://learn.microsoft.com/azure/"
RISKY = {1433: "SQL Server", 3306: "MySQL", 5432: "PostgreSQL", 6379: "Redis", 9200: "Elasticsearch", 27017: "MongoDB", 5985: "WinRM", 445: "file sharing", 23: "Telnet", 21: "FTP"}


def check(id, title, severity, area, *, scope="account", link="", **kw):
    return _check("az-" + id, title, severity, area, provider="azure", scope=scope, link=link if link.startswith("https") else MS + link, **kw)


def props(x: dict) -> dict:
    return x.get("properties") or {}


def old_tls(v) -> bool:
    """Azure writes versions as TLS1_2, 1.2 or Tls12, and leaves the field empty on old resources."""
    return not any(n in str(v or "") for n in ("1_2", "1.2", "12", "1_3", "1.3", "13"))


def each(rows, wrong):
    """Yield a row for every resource. `wrong` returns what is wrong with one, or nothing."""
    for x in rows:
        text = wrong(x)
        yield bad(x["id"], text, x["name"]) if text else good(x["id"], x["name"])


# ---- Entra ID ---------------------------------------------------------------------
@check("mfa", "Everybody has to use a second factor", "critical", ID, scope="organization",
       why="A stolen password is the most common way into a cloud account. The second factor stops it.",
       fix=["In the Entra admin center, open Overview, then Properties and Manage security defaults, and turn them on.", "With Entra ID P1, write a conditional access policy for all users and all apps that asks for multifactor authentication instead. Leave out one emergency account."],
       link="https://learn.microsoft.com/entra/fundamentals/security-defaults")
def mfa(p):
    if p.graph("policies/identitySecurityDefaultsEnforcementPolicy").get("isEnabled"):
        yield good("tenant")
        return
    for c in p.graph_all("identity/conditionalAccess/policies"):
        k, g = c["conditions"], c.get("grantControls") or {}
        if c["state"] == "enabled" and "All" in ((k.get("users") or {}).get("includeUsers") or []) and "All" in ((k.get("applications") or {}).get("includeApplications") or []) and ("mfa" in (g.get("builtInControls") or []) or g.get("authenticationStrength")):
            yield good("tenant")
            return
    yield bad("tenant", "Security defaults are off, and no conditional access policy asks everybody for a second factor.", "Entra ID")


@check("global-admins", "There are between two and four global administrators", "medium", ID, scope="organization",
       why="Each one can take over the whole company. With only one, you are locked out when that person is not there.",
       fix=["In the Entra admin center, open Roles and administrators, then Global Administrator.", "Move people to a role that fits their work, such as User Administrator.", "Keep two emergency accounts."], link="https://learn.microsoft.com/entra/identity/role-based-access-control/best-practices")
def global_admins(p):
    n = len(p.graph_all("directoryRoles/roleTemplateId=62e90394-69f5-4237-9190-012177145e10/members"))
    yield good("tenant") if 2 <= n <= 4 else bad("tenant", f"There {'is' if n == 1 else 'are'} {n} global administrator{'s' if n != 1 else ''}.", "Entra ID")


@check("guest-invites", "Only some people can invite guests", "low", ID, scope="organization",
       why="Guests can see parts of your directory and whatever is shared with them.",
       fix=["In the Entra admin center, open External Identities, then External collaboration settings.", "Let only members with the Guest Inviter role invite guests."], link="https://learn.microsoft.com/entra/external-id/external-collaboration-settings-configure")
def guests(p):
    v = p.graph("policies/authorizationPolicy").get("allowInvitesFrom")
    yield bad("tenant", "Every member of the directory" + (" and every guest" if v == "everyone" else "") + " can invite guests.", "Entra ID") if v in ("everyone", "adminsGuestInvitersAndAllMembers") else good("tenant")


@check("app-registrations", "Only some people can register applications", "medium", ID, scope="organization",
       why="Attackers trick people into approving an application that then reads their mail and files, without needing the password again.",
       fix=["In the Entra admin center, open Users, then User settings.", "Set Users can register applications to No."], link="https://learn.microsoft.com/entra/identity/role-based-access-control/delegate-app-roles")
def app_registrations(p):
    yield bad("tenant", "Every user can register applications.", "Entra ID") if (p.graph("policies/authorizationPolicy").get("defaultUserRolePermissions") or {}).get("allowedToCreateApps") else good("tenant")


@check("root-access", "Nobody holds power over the whole directory", "high", ID, scope="organization",
       why="User Access Administrator or Owner at the very top lets somebody take over every subscription. It often stays on after it was needed for a moment.",
       fix=["Ask the people in question to sign in, open Microsoft Entra ID, then Properties, and set Access management for Azure resources to No.", "For anybody else, remove the role assignment at the scope / with the command line."],
       link="role-based-access-control/elevate-access-global-admin")
def root_access(p):
    hit = {props(a)["principalId"] for a in p.list("Microsoft.Authorization/roleAssignments", "2022-04-01", "&$filter=atScope()")
           if props(a).get("scope") == "/" and props(a)["roleDefinitionId"].endswith(("18d7d88d-d35e-4fb5-a5c3-7773c20a72d9", "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"))}
    yield bad("tenant", f"{len(hit)} {'account holds' if len(hit) == 1 else 'accounts hold'} it: {', '.join(sorted(hit)[:4])}.", "Azure directory") if hit else good("tenant")


@check("owners", "A subscription has no more than three owners", "medium", ID,
       why="An owner can read all data, delete everything and give others access.",
       fix=["Open the subscription, then Access control (IAM) and Role assignments.", "Give people Contributor, or a role for the one service they work with."], link="role-based-access-control/best-practices")
def owners(p):
    n = sum(props(a)["roleDefinitionId"].endswith("8e3af657-a8ff-443c-a75c-2fe8c4bcb635") for a in p.list("Microsoft.Authorization/roleAssignments", "2022-04-01", "&$filter=atScope()"))
    yield bad(f"/subscriptions/{p.account}", f"{n} users, groups or applications are owner.", p.account_name) if n > 3 else good(f"/subscriptions/{p.account}", p.account_name)


@check("custom-owner", "No role of your own allows everything", "high", ID,
       why="Such a role is as strong as Owner, but does not show up when you look for owners.",
       fix=["Open the subscription, then Access control (IAM) and Roles, and filter for custom roles.", "Replace the * in its actions with what is needed."], link="role-based-access-control/custom-roles")
def custom_roles(p):
    yield from each(({**r, "name": props(r)["roleName"]} for r in p.list("Microsoft.Authorization/roleDefinitions", "2022-04-01", "&$filter=type%20eq%20'CustomRole'")),
                    lambda r: any("*" in (x.get("actions") or []) for x in props(r)["permissions"]) and "The role allows every action.")


# ---- storage and keys ---------------------------------------------------------------
def accounts(p):
    return p.list("Microsoft.Storage/storageAccounts", "2023-05-01")


@check("storage-public", "Storage accounts do not allow public containers", "high", ST,
       why="With this allowed, one click makes a container readable by everybody on the internet.",
       fix=["Make sure no website reads files straight from a public container.", "Open the storage account, then Configuration, and turn off Allow Blob anonymous access."],
       cli="az storage account update --ids {resource} --allow-blob-public-access false", link="storage/blobs/anonymous-read-access-prevent")
def storage_public(p):
    yield from each(accounts(p), lambda a: props(a).get("allowBlobPublicAccess") is not False and "Containers in this account can be made public.")


@check("storage-https", "Storage accounts only answer over HTTPS", "high", ST, why="Over plain HTTP, files and keys travel in the clear.",
       fix=["Open the storage account, then Configuration.", "Turn on Secure transfer required, and choose TLS 1.2 as the minimum."], cli="az storage account update --ids {resource} --https-only true --min-tls-version TLS1_2", link="storage/common/storage-require-secure-transfer")
def storage_https(p):
    yield from each(accounts(p), lambda a: "Plain HTTP is allowed." if not props(a).get("supportsHttpsTrafficOnly") else "TLS versions older than 1.2 are allowed." if old_tls(props(a).get("minimumTlsVersion")) else "")


@check("storage-network", "Storage accounts only let chosen networks in", "medium", ST, why="Otherwise a leaked key works from anywhere in the world.",
       fix=["Open the storage account, then Networking.", "Choose selected networks, and add yours. Allow trusted Microsoft services if backups or logs need them."], cli="az storage account update --ids {resource} --default-action Deny", link="storage/common/storage-network-security")
def storage_network(p):
    yield from each(accounts(p), lambda a: props(a).get("publicNetworkAccess") not in ("Disabled", "SecuredByPerimeter") and (props(a).get("networkAcls") or {}).get("defaultAction") != "Deny" and "Every network can reach this account.")


@check("vault-purge", "Key vaults cannot be emptied for good", "medium", ST, why="Without purge protection, somebody can delete a key and with it everything it encrypts.",
       fix=["Open the key vault, then Properties.", "Turn on purge protection. It cannot be turned off again."], cli="az keyvault update --name {name} --enable-purge-protection true", link="key-vault/general/soft-delete-overview")
def vault_purge(p):
    yield from each(p.list("Microsoft.KeyVault/vaults", "2023-07-01"), lambda v: not props(v).get("enablePurgeProtection") and "Purge protection is off.")


@check("vault-network", "Key vaults only let chosen networks in", "medium", ST, why="A vault holds the passwords and keys for everything else.",
       fix=["Open the key vault, then Networking.", "Allow only your networks, or use a private endpoint."], cli="az keyvault update --name {name} --default-action Deny", link="key-vault/general/network-security")
def vault_network(p):
    yield from each(p.list("Microsoft.KeyVault/vaults", "2023-07-01"), lambda v: props(v).get("publicNetworkAccess") != "Disabled" and (props(v).get("networkAcls") or {}).get("defaultAction") != "Deny" and "Every network can reach this vault.")


# ---- network --------------------------------------------------------------------------
def opened(rules: list[dict], port: int) -> str:
    """The name of the rule that lets the whole internet reach a port, going by priority."""
    def covers(r: dict) -> bool:
        sources = [r.get("sourceAddressPrefix")] + (r.get("sourceAddressPrefixes") or [])
        ports = [r.get("destinationPortRange")] + (r.get("destinationPortRanges") or [])

        def has(x) -> bool:
            low, _, high = str(x or "").partition("-")
            return x == "*" or low.isdigit() and int(low) <= port <= int(high or low)
        return r["direction"] == "Inbound" and r["protocol"].lower() in ("*", "tcp") and any(str(s).lower() in ("*", "0.0.0.0/0", "internet", "any", "::/0") for s in sources) and any(map(has, ports))
    for x in sorted(rules, key=lambda x: props(x)["priority"]):
        if covers(props(x)):
            return x["name"] if props(x)["access"] == "Allow" else ""
    return ""


def groups(p):
    return p.list("Microsoft.Network/networkSecurityGroups", "2024-05-01")


@check("nsg-admin", "Remote access to servers is closed to the internet", "high", NET, why="SSH (22) and Remote Desktop (3389) that are open to everybody get attacked all day.",
       fix=["Use Azure Bastion or just-in-time access to reach servers.", "Open the network security group, then Inbound security rules. Change the source from Any to your own addresses, or delete the rule."], link="bastion/bastion-overview")
def nsg_admin(p):
    yield from each(groups(p), lambda g: (hit := [f"{n} (rule {r})" for n in (22, 3389) if (r := opened(props(g).get("securityRules") or [], n))]) and f"Open to everybody: port {', '.join(hit)}.")


@check("nsg-risky", "Databases and management ports are closed to the internet", "high", NET, why="Databases, caches and management tools are not built to face the internet.",
       fix=["Find out which application uses the port.", "In the network security group, change the rule's source to that application's subnet, or delete the rule."], link="virtual-network/network-security-groups-overview")
def nsg_risky(p):
    yield from each(groups(p), lambda g: (hit := [f"{n} ({w})" for n, w in RISKY.items() if opened(props(g).get("securityRules") or [], n)]) and f"Open to everybody: {', '.join(hit[:6])}.")


# ---- databases --------------------------------------------------------------------------
def sql(p):
    return p.list("Microsoft.Sql/servers", "2021-11-01")


@check("sql-open", "SQL servers do not accept the whole internet", "critical", DB, why="A database that everybody can reach is found and attacked with password guesses within hours.",
       fix=["Open the SQL server, then Networking.", "Delete the rule that covers all addresses. Use a private endpoint, or allow only your own addresses."], link="azure-sql/database/firewall-configure")
def sql_open(p):
    def wrong(s):
        if props(s).get("publicNetworkAccess") == "Disabled":
            return ""
        wide = [r["name"] for r in p.under_all(s["id"], "firewallRules", "2021-11-01") if props(r)["startIpAddress"] == "0.0.0.0" and props(r)["endIpAddress"] != "0.0.0.0"]
        return wide and f"The firewall rule {wide[0]} lets everybody in."
    yield from each(sql(p), wrong)


@check("sql-azure", "SQL servers do not accept every Azure customer", "medium", DB, why="Allow Azure services also lets in servers that other companies run in Azure.",
       fix=["Open the SQL server, then Networking.", "Turn off Allow Azure services and resources to access this server, and use private endpoints."], link="azure-sql/database/network-access-controls-overview")
def sql_azure(p):
    yield from each(sql(p), lambda s: props(s).get("publicNetworkAccess") != "Disabled" and any(props(r)["startIpAddress"] == props(r)["endIpAddress"] == "0.0.0.0" for r in p.under_all(s["id"], "firewallRules", "2021-11-01")) and "Every server in Azure can reach this database.")


@check("sql-audit", "SQL servers keep an audit log", "medium", DB, why="The audit log shows who read or changed data.",
       fix=["Open the SQL server, then Auditing.", "Turn it on, and send it to a storage account or Log Analytics."], link="azure-sql/database/auditing-overview")
def sql_audit(p):
    yield from each(sql(p), lambda s: props(p.under(s["id"], "auditingSettings/default", "2021-11-01")).get("state") != "Enabled" and "Auditing is off.")


@check("sql-tls", "SQL servers refuse old TLS versions", "medium", DB, why="TLS 1.0 and 1.1 have known weaknesses.", fix=["Open the SQL server, then Networking and Connectivity.", "Set the minimum TLS version to 1.2."],
       cli="az sql server update --ids {resource} --minimal-tls-version 1.2", link="azure-sql/database/connectivity-settings")
def sql_tls(p):
    yield from each(sql(p), lambda s: old_tls(props(s).get("minimalTlsVersion")) and "Versions older than 1.2 are allowed.")


@check("flexible-open", "PostgreSQL and MySQL servers do not accept the whole internet", "critical", DB, why="A database that everybody can reach is found and attacked within hours.",
       fix=["Open the server, then Networking.", "Delete the firewall rule that covers all addresses, or move the server into a virtual network."], link="postgresql/flexible-server/concepts-firewall-rules")
def flexible(p):
    def wrong(version):
        def look(s):
            if (props(s).get("network") or {}).get("publicNetworkAccess") == "Disabled":
                return ""
            wide = [r["name"] for r in p.under_all(s["id"], "firewallRules", version) if props(r)["startIpAddress"] == "0.0.0.0" and props(r)["endIpAddress"] != "0.0.0.0"]
            return wide and f"The firewall rule {wide[0]} lets everybody in."
        return look
    for kind, version in (("Microsoft.DBforPostgreSQL/flexibleServers", "2022-12-01"), ("Microsoft.DBforMySQL/flexibleServers", "2021-05-01")):
        try:
            rows = p.list(kind, version)
        except p.Failed as exc:
            if exc.code != "NotOffered":
                raise
            continue
        yield from each(rows, wrong(version))


@check("cosmos-network", "Cosmos DB only lets chosen networks in", "high", DB, why="Otherwise a leaked key opens the data from anywhere.",
       fix=["Open the Cosmos DB account, then Networking.", "Choose selected networks or a private endpoint."], link="cosmos-db/how-to-configure-firewall")
def cosmos(p):
    yield from each(p.list("Microsoft.DocumentDB/databaseAccounts", "2024-05-15"), lambda c: props(c).get("publicNetworkAccess") != "Disabled" and not props(c).get("ipRules") and not props(c).get("isVirtualNetworkFilterEnabled") and "Every network can reach this account.")


@check("redis-tls", "Redis caches only answer over TLS", "medium", DB, why="Caches often hold sessions and personal data, and the plain port sends the password in the clear.",
       fix=["Change the applications to port 6380 with TLS.", "Open the cache, then Advanced settings, and turn off the non-TLS port."], link="azure-cache-for-redis/cache-remove-tls-10-11")
def redis(p):
    yield from each(p.list("Microsoft.Cache/redis", "2024-03-01"), lambda r: props(r).get("enableNonSslPort") and "The port without encryption is open.")


# ---- applications -------------------------------------------------------------------------
def sites(p):
    return p.list("Microsoft.Web/sites", "2023-12-01")


@check("web-https", "Web apps send visitors to HTTPS", "medium", APP, why="Over plain HTTP, anybody on the same network can read passwords and change pages.", fix=["Open the app, then Configuration and General settings.", "Turn on HTTPS Only."],
       cli="az webapp update --ids {resource} --https-only true", link="app-service/configure-ssl-bindings")
def web_https(p):
    yield from each(sites(p), lambda s: not props(s).get("httpsOnly") and "Plain HTTP is allowed.")


@check("web-config", "Web apps have safe settings for TLS, FTP and debugging", "medium", APP, why="Old TLS versions, plain FTP and remote debugging are all ways into the app.",
       fix=["Open the app, then Configuration and General settings.", "Set the minimum TLS version to 1.2, FTP state to FTPS only or Disabled, and turn off remote debugging."], cli="az webapp config set --ids {resource} --min-tls-version 1.2 --ftps-state FtpsOnly --remote-debugging-enabled false", link="app-service/overview-security")
def web_config(p):
    def wrong(s):
        c = props(p.under(s["id"], "config/web", "2023-12-01"))
        return ", ".join(w for w, on in (("old TLS versions are allowed", old_tls(c.get("minTlsVersion"))), ("plain FTP is allowed", c.get("ftpsState") == "AllAllowed"), ("remote debugging is on", c.get("remoteDebuggingEnabled"))) if on).capitalize()
    yield from each(sites(p), wrong)


@check("aks-access", "Kubernetes control planes are not open to the internet", "high", APP, why="An open endpoint can be attacked with stolen tokens and new Kubernetes flaws from anywhere.",
       fix=["Open the cluster, then Networking.", "Set authorized IP ranges, or create the cluster as private."], cli="az aks update --ids {resource} --api-server-authorized-ip-ranges YOUR_ADDRESS/32", link="aks/api-server-authorized-ip-ranges")
def aks(p):
    def wrong(c):
        a = props(c).get("apiServerAccessProfile") or {}
        return not a.get("enablePrivateCluster") and not a.get("authorizedIPRanges") and "Everybody can reach the cluster's endpoint."
    yield from each(p.list("Microsoft.ContainerService/managedClusters", "2024-09-01"), wrong)


@check("aks-accounts", "Kubernetes clusters use Entra ID for sign-in", "medium", APP, why="Local cluster accounts share one certificate that cannot be tied to a person or taken back.",
       fix=["Turn on Entra ID integration with Kubernetes or Azure RBAC.", "Then turn off local accounts."], cli="az aks update --ids {resource} --disable-local-accounts", link="aks/manage-local-accounts-managed-azure-ad")
def aks_accounts(p):
    yield from each(p.list("Microsoft.ContainerService/managedClusters", "2024-09-01"), lambda c: not props(c).get("disableLocalAccounts") and "Local accounts still work.")


@check("registry-admin", "Container registries have no shared admin account", "medium", APP, why="The admin account is one password for everybody, with full rights.",
       fix=["Give people and services the AcrPull or AcrPush role.", "Open the registry, then Access keys, and turn off Admin user."], cli="az acr update --name {name} --admin-enabled false", link="container-registry/container-registry-authentication")
def registry(p):
    yield from each(p.list("Microsoft.ContainerRegistry/registries", "2023-07-01"), lambda r: props(r).get("adminUserEnabled") and "The admin account is on.")


# ---- logging and protection ------------------------------------------------------------------
@check("defender", "Microsoft Defender for Cloud protects servers, storage and databases", "medium", LOG, why="Defender warns about attacks and known vulnerabilities. It is a paid service, priced per resource.",
       fix=["Open Microsoft Defender for Cloud, then Environment settings and the subscription.", "Turn on the plans for what you use, and look at the estimated cost first."], link="defender-for-cloud/enable-all-plans")
def defender(p):
    off = [x["name"] for x in p.list("Microsoft.Security/pricings", "2024-01-01") if x["name"] in ("VirtualMachines", "StorageAccounts", "SqlServers", "KeyVaults", "AppServices", "Containers", "Arm") and props(x)["pricingTier"] != "Standard"]
    yield bad(f"/subscriptions/{p.account}", f"Off for {', '.join(off)}.", p.account_name) if off else good(f"/subscriptions/{p.account}", p.account_name)


@check("activity-log", "The activity log is kept", "high", LOG, why="Azure deletes the record of who changed what after 90 days. You often find out about an intrusion later than that.",
       fix=["Open Monitor, then Activity log and Export Activity Logs.", "Add a diagnostic setting with the Administrative, Security, Alert and Policy categories, and send it to Log Analytics or a storage account."], link="azure-monitor/platform/activity-log")
def activity_log(p):
    need = {"Administrative", "Security", "Alert", "Policy"}
    on = [{x["category"] for x in props(s).get("logs") or [] if x.get("enabled") and x.get("category")} | (need if any(x.get("enabled") and x.get("categoryGroup") == "allLogs" for x in props(s).get("logs") or []) else set()) for s in p.list("Microsoft.Insights/diagnosticSettings", "2021-05-01-preview")]
    yield good(f"/subscriptions/{p.account}", p.account_name) if any(need <= s for s in on) else bad(f"/subscriptions/{p.account}", "No diagnostic setting keeps all four categories." if on else "The activity log is not exported.", p.account_name)


@check("activity-alerts", "Changes to security rules and policies set off an alert", "low", LOG, why="An alert tells you at once when somebody opens a firewall or removes a policy.",
       fix=["Open Monitor, then Alerts and Create alert rule, with the subscription as its scope.", "Choose the activity log signals for creating or changing network security groups and policy assignments, and an action group that reaches your team."], link="azure-monitor/alerts/alerts-create-activity-log-alert-rule")
def activity_alerts(p):
    seen = {str(c.get("equals", "")).lower() for a in p.list("Microsoft.Insights/activityLogAlerts", "2020-10-01") if props(a).get("enabled") for c in (props(a).get("condition") or {}).get("allOf") or []}
    missing = [w for op, w in (("microsoft.network/networksecuritygroups/write", "network security groups"), ("microsoft.authorization/policyassignments/write", "policy assignments")) if op not in seen]
    yield bad(f"/subscriptions/{p.account}", f"No alert for changes to {' or '.join(missing)}.", p.account_name) if missing else good(f"/subscriptions/{p.account}", p.account_name)
