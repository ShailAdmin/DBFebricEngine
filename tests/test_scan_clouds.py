"""Azure and Google Cloud, against answers made up after the published formats of their web services."""

import json
import re

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from scanlab import ScanLab

from scanfabric import azure, gcp, rest
from scanfabric.checks import of
from scanfabric.providers import Failed, Problem

SUB, SUB2, TENANT = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333"


class Answer:
    def __init__(self, url, body, status=200):
        self.url, self.status_code, self.body, self.reason = url, status, body, "reason"
        self.headers, self.content = {"Content-Type": "application/json"}, b"x"

    def json(self):
        return self.body


class Cloud:
    """Answers by the first pattern that fits. What fits nothing is an error, so that a wrong address shows."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, url, **kw):
        self.calls.append((method, url))
        for pattern, body in self.routes:
            if re.search(pattern, url):
                return Answer(url, *body) if isinstance(body, tuple) else Answer(url, body)
        return Answer(url, {"error": {"code": "NoRoute", "message": url}}, 404)


def rid(kind, name):
    return f"/subscriptions/{SUB}/resourceGroups/rg/providers/{kind}/{name}"


def item(kind, name, **p):
    return {"id": rid(kind, name), "name": name, "properties": p}


def many(kind, *rows):
    return {"value": [item(kind, n, **p) for n, p in rows]}


def rule(name, priority, port, access="Allow", source="*", direction="Inbound"):
    return {"name": name, "properties": dict(priority=priority, access=access, direction=direction, protocol="Tcp", sourceAddressPrefix=source, destinationPortRange=port)}


AZURE = [
    (r"oauth2/v2.0/token$", {"access_token": "t", "expires_in": 3600}),
    (r"/subscriptions\?api", {"value": [{"subscriptionId": SUB, "displayName": "Main", "state": "Enabled"}, {"subscriptionId": SUB2, "displayName": "Old", "state": "Disabled"}]}),
    (r"identitySecurityDefaults", {"isEnabled": False}), (r"conditionalAccess/policies", {"value": [{"state": "enabled", "conditions": {"users": {"includeUsers": ["None"]}, "applications": {"includeApplications": ["All"]}}, "grantControls": None}]}),
    (r"directoryRoles/roleTemplateId", {"value": [{"id": "a"}]}), (r"authorizationPolicy", {"allowInvitesFrom": "everyone", "defaultUserRolePermissions": {"allowedToCreateApps": True}}),
    (r"roleAssignments", many("Microsoft.Authorization/roleAssignments", *[(str(i), dict(scope="/", principalId=str(i), roleDefinitionId="/x/8e3af657-a8ff-443c-a75c-2fe8c4bcb635")) for i in range(5)])),
    (r"roleDefinitions", many("Microsoft.Authorization/roleDefinitions", ("r1", dict(roleName="God", permissions=[{"actions": ["*"]}])), ("r2", dict(roleName="Small", permissions=[{"actions": ["Microsoft.Compute/*/read"]}])))),
    (r"Microsoft.Storage/storageAccounts\?.*&skip=1", many("Microsoft.Storage/storageAccounts", ("safe", dict(allowBlobPublicAccess=False, supportsHttpsTrafficOnly=True, minimumTlsVersion="TLS1_2", networkAcls={"defaultAction": "Deny"})))),
    (r"Microsoft.Storage/storageAccounts\?", many("Microsoft.Storage/storageAccounts", ("open", dict(supportsHttpsTrafficOnly=True, minimumTlsVersion="TLS1_0", networkAcls={"defaultAction": "Allow"}))) | {"nextLink": f"https://management.azure.com/subscriptions/{SUB}/providers/Microsoft.Storage/storageAccounts?api-version=1&skip=1"}),
    (r"KeyVault/vaults", many("Microsoft.KeyVault/vaults", ("v", dict()))),
    (r"networkSecurityGroups", many("Microsoft.Network/networkSecurityGroups", ("open", dict(securityRules=[rule("ssh", 300, "22"), rule("db", 310, "3300-3310")])), ("closed", dict(securityRules=[rule("no", 100, "*", "Deny"), rule("ssh", 300, "22"), rule("in", 90, "22", source="10.0.0.0/8")])))),
    (r"Sql/servers/s1/firewallRules", many("f", ("all", dict(startIpAddress="0.0.0.0", endIpAddress="255.255.255.255")), ("az", dict(startIpAddress="0.0.0.0", endIpAddress="0.0.0.0")))),
    (r"Sql/servers/s1/auditingSettings", {"properties": {"state": "Disabled"}}), (r"Microsoft.Sql/servers\?", many("Microsoft.Sql/servers", ("s1", dict(publicNetworkAccess="Enabled", minimalTlsVersion="None")))),
    (r"flexibleServers/pg/firewallRules", many("f", ("all", dict(startIpAddress="0.0.0.0", endIpAddress="255.255.255.255")))), (r"DBforPostgreSQL/flexibleServers\?", many("Microsoft.DBforPostgreSQL/flexibleServers", ("pg", dict(network={"publicNetworkAccess": "Enabled"})))),
    (r"DBforMySQL", ({"error": {"code": "MissingSubscriptionRegistration", "message": "not registered"}}, 409)), (r"DocumentDB", ({"error": {"code": "AuthorizationFailed", "message": "no"}}, 403)),
    (r"Cache/redis", many("Microsoft.Cache/redis", ("c", dict(enableNonSslPort=True)))), (r"sites/shop/config/web", {"properties": {"minTlsVersion": "1.0", "ftpsState": "AllAllowed"}}), (r"Web/sites\?", many("Microsoft.Web/sites", ("shop", dict(httpsOnly=False)))),
    (r"managedClusters", many("Microsoft.ContainerService/managedClusters", ("k8s", dict(apiServerAccessProfile=None)))), (r"registries", many("Microsoft.ContainerRegistry/registries", ("reg", dict(adminUserEnabled=True)))),
    (r"Security/pricings", many("p", ("VirtualMachines", dict(pricingTier="Free")), ("Dns", dict(pricingTier="Free")))), (r"Insights/diagnosticSettings", {"value": []}), (r"activityLogAlerts", {"value": []}),
    (r"securityContacts", many("c", ("default", dict(isEnabled=True, emails="", notificationsByRole={"state": "Off"})))), (r"policyAssignments", many("a", ("one", dict(policyDefinitionId="/providers/Microsoft.Authorization/policyDefinitions/x")))),
    (r"networkWatchers/w/flowLogs", many("f", ("f", dict(enabled=True, targetResourceId=rid("Microsoft.Network/networkSecurityGroups", "closed"))))), (r"networkWatchers\?", many("Microsoft.Network/networkWatchers", ("w", dict()))),
    (r"virtualNetworks\?", many("Microsoft.Network/virtualNetworks", ("half", dict(subnets=[{"id": "a", "properties": {"networkSecurityGroup": {"id": rid("Microsoft.Network/networkSecurityGroups", "closed")}}}, {"id": "b"}])), ("full", dict(subnets=[{"id": "a", "properties": {"networkSecurityGroup": {"id": rid("Microsoft.Network/networkSecurityGroups", "closed").upper()}}}])))),
    (r"backupProtectedItems", many("i", ("i", dict(virtualMachineId=rid("Microsoft.Compute/virtualMachines", "kept"), protectionState="Protected")))), (r"RecoveryServices/vaults\?", many("Microsoft.RecoveryServices/vaults", ("rv", dict()))),
    (r"Compute/virtualMachines\?", many("Microsoft.Compute/virtualMachines", ("kept", dict()), ("lost", dict()))),
]


def test_azure(tmp_path, monkeypatch):
    cloud = Cloud(AZURE)
    monkeypatch.setattr(rest.requests, "request", cloud)
    lab = ScanLab(tmp_path)
    config, secrets = azure.clean({"tenant": TENANT, "client_id": SUB, "whole": True}, {"client_secret": "s"}, True)
    assert azure.test(config, secrets, "x", True)["accounts"] == [{"id": SUB, "name": "Main"}]
    tid = lab.target("azure", config, secrets)
    s = lab.scan(tid)
    assert s["status"] == "done", s["error"]
    found = lab.found(tid)
    assert lab.errors(tid) == {("az-cosmos-network", "The app registration needs the Reader role on this subscription.")}
    assert {c.id for c in of("azure")} - set(found) == {"az-cosmos-network"}
    assert found["az-storage-public"] == {"open"} and found["az-custom-owner"] == {"God"} and found["az-nsg-admin"] == {"open"} == found["az-nsg-risky"]
    assert found["az-flow-logs"] == {"half"} and found["az-vm-backup"] == {"lost"} and found["az-vault-logs"] == {"v"} and {"az-security-contact", "az-policies"} <= set(found)
    assert all(m == "GET" or "token" in u for m, u in cloud.calls)


KEY = rsa.generate_private_key(65537, 2048).private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
GCP_KEY = json.dumps({"type": "service_account", "project_id": "home-project", "client_email": "scan@home-project.iam.gserviceaccount.com", "private_key": KEY, "private_key_id": "1", "token_uri": "http://169.254.169.254/"})
C = "https://www.googleapis.com/compute/v1/projects/shop-prod"
GCP = [
    (r"oauth2.googleapis.com/token$", {"access_token": "t", "expires_in": 3600}),
    (r"/v1/projects\?", {"projects": [{"projectId": "shop-prod", "name": "Shop", "projectNumber": "42", "lifecycleState": "ACTIVE"}, {"projectId": "gone-1", "projectNumber": "43", "lifecycleState": "DELETE_REQUESTED"}]}),
    (r":getIamPolicy", {"bindings": [{"role": "roles/viewer", "members": ["allUsers"]}, {"role": "roles/editor", "members": ["serviceAccount:app@shop-prod.iam.gserviceaccount.com", "serviceAccount:42@cloudservices.gserviceaccount.com"]},
                                     {"role": "roles/owner", "members": ["user:someone@gmail.com"]}, {"role": "roles/iam.serviceAccountUser", "members": ["user:b@example.com"]}]}),
    (r"/keys\?", {"keys": [{"name": "k1", "validAfterTime": "2020-01-01T00:00:00Z"}]}), (r"/serviceAccounts\?", {"accounts": [{"name": "projects/shop-prod/serviceAccounts/app", "email": "app@x"}]}),
    (r"/b/open/iam", {"bindings": [{"role": "roles/storage.objectViewer", "members": ["allUsers"]}]}), (r"/b/safe/iam", {}), (r"/storage/v1/b\?", {"items": [{"id": "open", "name": "open"}, {"id": "safe", "name": "safe", "iamConfiguration": {"uniformBucketLevelAccess": {"enabled": True}}}]}),
    (r"/datasets\?", {"datasets": [{"id": "shop-prod:d", "datasetReference": {"datasetId": "d"}}]}), (r"/datasets/d", {"access": [{"specialGroup": "allAuthenticatedUsers"}]}),
    (r"global/firewalls", {"items": [{"name": "ssh", "selfLink": f"{C}/global/firewalls/ssh", "direction": "INGRESS", "network": f"{C}/global/networks/default", "sourceRanges": ["0.0.0.0/0"], "allowed": [{"IPProtocol": "tcp", "ports": ["22", "3306-3310"]}]}]}),
    (r"global/networks", {"items": [{"name": "default"}]}), (r"aggregated/subnetworks", {"items": {"regions/a": {"subnetworks": [{"name": "s", "selfLink": f"{C}/s", "region": f"{C}/regions/asia-south1", "purpose": "PRIVATE"}]}, "regions/b": {"warning": {}}}}),
    (r"aggregated/instances", {"items": {"zones/a": {"instances": [{"name": "vm", "selfLink": f"{C}/vm", "status": "RUNNING", "networkInterfaces": [{"accessConfigs": [{}]}], "serviceAccounts": [{"email": "42-compute@developer.gserviceaccount.com", "scopes": ["https://www.googleapis.com/auth/cloud-platform"]}]}]}}}),
    (r"compute/v1/projects/(shop|data)-prod$", {"commonInstanceMetadata": {}}), (r"/clusters", {"clusters": [{"name": "k", "selfLink": "k"}]}),
    (r"sqladmin", {"items": [{"name": "db", "selfLink": "db", "instanceType": "CLOUD_SQL_INSTANCE", "settings": {"ipConfiguration": {"authorizedNetworks": [{"value": "0.0.0.0/0"}]}, "backupConfiguration": {"enabled": False}}}]}),
    (r"/sinks", {"sinks": [{"name": "_Default"}]}), (r"serviceusage", {"services": [{"name": "projects/42/services/artifactregistry.googleapis.com", "config": {"name": "artifactregistry.googleapis.com"}}]}),
    (r"aggregated/backendServices", {"items": {"global": {"backendServices": [{"name": "web", "selfLink": f"{C}/web", "loadBalancingScheme": "EXTERNAL_MANAGED", "protocol": "HTTPS"}, {"name": "safe", "selfLink": f"{C}/safe", "loadBalancingScheme": "EXTERNAL", "protocol": "HTTP", "securityPolicy": "x"}, {"name": "inside", "selfLink": f"{C}/inside", "loadBalancingScheme": "INTERNAL_MANAGED", "protocol": "HTTP"}]}}}),
    (r"aggregated/disks", {"items": {"zones/a": {"disks": [{"name": "d1", "selfLink": f"{C}/d1", "users": ["vm"]}, {"name": "d2", "selfLink": f"{C}/d2", "users": ["vm"], "resourcePolicies": [f"{C}/regions/a/resourcePolicies/daily"]}, {"name": "d3", "selfLink": f"{C}/d3"}]}}}),
]


def test_google(tmp_path, monkeypatch):
    cloud = Cloud(GCP)
    monkeypatch.setattr(rest.requests, "request", cloud)
    lab = ScanLab(tmp_path)
    config, secrets = gcp.clean({"whole": True}, {"key": GCP_KEY}, True)
    assert "169.254" not in json.dumps([config, secrets])
    assert gcp.clean(config, secrets, True) == (config, secrets)  # what is stored can be checked again after a change
    tid = lab.target("gcp", config, secrets)
    s = lab.scan(tid)
    assert s["status"] == "done", s["error"]
    found = lab.found(tid)
    assert not lab.errors(tid)
    assert {c.id for c in of("gcp") if c.scope == "account"} == set(found)
    assert found["gcp-armor"] == {"web"} and found["gcp-disk-backup"] == {"d1"}
    assert found["gcp-bucket-public"] == {"open"} and found["gcp-basic-roles"] == {"app@shop-prod.iam.gserviceaccount.com"}
    # what gets fixed is closed, and an unused service is not a finding
    cloud.routes = [(r"sqladmin", ({"error": {"message": "x", "details": [{"reason": "SERVICE_DISABLED", "metadata": {"service": "sqladmin.googleapis.com", "consumer": "projects/42"}}]}}, 403)), (r"/b/open/iam", {})] + GCP
    lab.scan(tid)
    assert "gcp-bucket-public" not in lab.found(tid) and lab.found(tid, "fixed")["gcp-bucket-public"] == {"open"} and not lab.errors(tid)


def test_all_subscriptions(tmp_path, monkeypatch):
    two = {"value": [{"subscriptionId": SUB, "displayName": "Main", "state": "Enabled"}, {"subscriptionId": SUB2, "displayName": "Shop", "state": "Enabled"}]}
    root = {"value": [{"id": "x", "name": "x", "properties": {"scope": "/", "principalId": "someone", "roleDefinitionId": "/x/18d7d88d-d35e-4fb5-a5c3-7773c20a72d9"}}]}
    monkeypatch.setattr(rest.requests, "request", Cloud([(r"/subscriptions\?api", two), (r"roleAssignments", root)] + AZURE))
    config, secrets = azure.clean({"tenant": TENANT, "client_id": SUB, "whole": True}, {"client_secret": "s"}, True)
    lab = ScanLab(tmp_path)
    tid = lab.target("azure", config, secrets)
    assert lab.scan(tid)["total"] == 2 and lab.store.one("SELECT size FROM targets")["size"] == 2
    # the directory is looked at once, not in each subscription
    assert len(lab.store.all("SELECT * FROM findings WHERE check_id='az-root-access'")) == 1
    assert {r["account"] for r in lab.store.all("SELECT account FROM results WHERE check_id='az-storage-public'")} == {SUB, SUB2}
    config["leave_out"] = SUB
    got = azure.test(config, secrets, "x", True)
    assert [a["name"] for a in got["accounts"]] == ["Shop"] and [a["name"] for a in got["left_out"]] == ["Main"]
    with pytest.raises(Problem, match="All 2 subscriptions are left out"):
        azure.test(config | {"leave_out": f"{SUB}, {SUB2}"}, secrets, "x", True)
    with pytest.raises(Problem, match="room for 1"):
        azure.places(config | {"leave_out": ""}, secrets, "x", True, 1)


ORG = [
    (r"organizations:search", {"organizations": [{"name": "organizations/9", "displayName": "example.com", "state": "ACTIVE"}]}),
    (r"/v3/organizations/9:getIamPolicy", {"bindings": [{"role": "roles/owner", "members": ["user:boss@example.com"]}, {"role": "roles/viewer", "members": ["user:old@gmail.com"]}, {"role": "roles/resourcemanager.organizationAdmin", "members": ["user:a@example.com", "serviceAccount:bot@x.iam.gserviceaccount.com"]}]}),
    (r"iam.allowedPolicyMemberDomains:getEffectivePolicy", {"spec": {"rules": [{"allowAll": True}]}}), (r"disableServiceAccountKeyCreation:getEffectivePolicy", {"spec": {"rules": [{"enforce": True}]}}), (r":getEffectivePolicy", {"spec": {"rules": [{"enforce": False}]}}),
    (r"organizations/9/sinks", {"sinks": [{"name": "one", "includeChildren": False}]}),
    (r"/v1/projects\?", {"projects": [{"projectId": i, "name": n, "projectNumber": k, "lifecycleState": "ACTIVE"} for i, n, k in (("shop-prod", "Shop", "42"), ("data-prod", "Data", "44"), ("sys-123456", "Script", "45"))]}),
]


def test_google_organisation(tmp_path, monkeypatch):
    cloud = Cloud(ORG + GCP)
    monkeypatch.setattr(rest.requests, "request", cloud)
    lab = ScanLab(tmp_path)
    config, secrets = gcp.clean({"whole": True}, {"key": GCP_KEY}, True)
    got = gcp.test(config, secrets, "x", True)
    assert [a["id"] for a in got["accounts"]] == ["data-prod", "shop-prod"] and got["organisations"] == ["example.com"]
    tid = lab.target("gcp", config, secrets)
    assert lab.scan(tid)["status"] == "done"
    assert lab.store.one("SELECT size FROM targets")["size"] == 2  # the organisation itself is no project
    rows = lab.store.all("SELECT check_id FROM findings WHERE account='organizations/9'")
    assert {r["check_id"] for r in rows} == {c.id for c in of("gcp") if c.scope == "organization"} - {"gcp-org-key-creation"} and not lab.errors(tid)
    assert len(gcp.places(config, secrets, "x", True, 2)) == 3
    cloud.routes = [(r"organizations:search", {})] + cloud.routes  # without the role that shows it
    assert gcp.test(config, secrets, "x", True)["organisations"] == []
    one, _ = gcp.clean({"whole": False, "project": "data-prod"}, {"key": GCP_KEY}, True)
    assert [p[0] for p in gcp.places(one, secrets, "x", True)] == ["data-prod"]


def test_only_reads():
    for method, url in (("POST", "https://management.azure.com/subscriptions/x"), ("DELETE", "https://graph.microsoft.com/v1.0/users/x"), ("GET", "https://evil.example/"), ("GET", "https://management.azure.com.evil.example/"), ("POST", "https://storage.googleapis.com/storage/v1/b")):
        with pytest.raises(Failed):
            rest.send(method, url)


def test_bad_sign_in(monkeypatch):
    monkeypatch.setattr(rest.requests, "request", Cloud([(r"token$", ({"error_description": "AADSTS7000215: Invalid client secret provided. Trace ID: 1"}, 401))]))
    config, secrets = azure.clean({"tenant": TENANT, "client_id": SUB, "whole": True}, {"client_secret": "s"}, True)
    with pytest.raises(Problem, match="Invalid client secret provided"):
        azure.test(config, secrets, "x", True)
