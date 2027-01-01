"""Amazon Web Services: signing in to one account or a whole organisation, and reading from it.

Nothing here can change an account: every call is checked against READS before it leaves this server, and roles are
used with a session policy that allows less than the role itself may. The one exception is changing_session, for the
fixes in fixes.py and the tags in tagging.py, which use a role of their own."""

from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import boto3
import botocore.session
from botocore.config import Config
from botocore.credentials import DeferredRefreshableCredentials
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError
from botocore.loaders import Loader

from .providers import Failed, Place, Problem, kept

ROLE = "ScanFabricReadOnly"
HOME = "us-east-1"
PRINCIPAL = re.compile(r"arn:aws:iam::\d{12}:(role|user)/[\w+=,.@/-]{1,576}")
READS = re.compile(r"^(Get|List|Describe|BatchGet)|^(AssumeRole|GenerateCredentialReport)$")
CONFIG = Config(retries={"mode": "adaptive", "max_attempts": 6}, connect_timeout=8, read_timeout=40, max_pool_connections=4, user_agent_extra="ScanFabric")
AUDIT = "arn:aws:iam::aws:policy/SecurityAudit"
# What the checks need and AWS's SecurityAudit policy leaves out. Most are in newer versions of that policy too.
EXTRA = ["account:GetAlternateContact", "bedrock:GetGuardrail", "bedrock:GetModelInvocationLoggingConfiguration", "bedrock:ListGuardrails", "bedrock:ListKnowledgeBases",
         "cloudwatch:GetMetricStatistics", "cloudwatch:ListMetrics", "cost-optimization-hub:ListEnrollmentStatuses", "cost-optimization-hub:ListRecommendations", "ec2:GetEbsEncryptionByDefault", "ec2:GetSnapshotBlockPublicAccessState", "ecr:GetRegistryScanningConfiguration", "elasticfilesystem:DescribeFileSystems", "iam:ListOrganizationsFeatures",
         "iam:ListServiceSpecificCredentials", "inspector2:BatchGetAccountStatus", "logs:DescribeDeliveries", "logs:DescribeDeliverySources", "macie2:GetFindings", "macie2:GetMacieSession",
         "organizations:DescribeResourcePolicy", "s3:GetBucketOwnershipControls", "secretsmanager:GetResourcePolicy"]
DENIED = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "AuthorizationError", "AuthorizationErrorException", "UnauthorizedException", "Client.UnauthorizedOperation"}
_loader = Loader(include_default_search_paths=True)  # service descriptions are large, so all sessions share them
_making = threading.Lock()
FIELDS = ("auth", "account_id", "role", "whole", "leave_out", "regions")
SECRETS = ("access_key", "secret_key")


def clean(c: dict, secrets: dict, own: bool) -> tuple[dict, dict]:
    """Check what somebody typed in. `own` is true for the company that runs this server."""
    auth = c.get("auth")
    if auth not in ("role", "keys", "server"):
        raise Problem("Choose how this service gets into the account.")
    if auth == "server" and not own:
        raise Problem("This way is only for the company that runs the service.")
    account, role = str(c.get("account_id") or "").replace("-", "").strip(), str(c.get("role") or "").strip() or ROLE
    if auth == "role" and not re.fullmatch(r"\d{12}", account):
        raise Problem("The account ID has 12 digits. It is in the menu at the top right of the AWS console.")
    if not re.fullmatch(r"[\w+=,.@-]{1,64}", role):
        raise Problem("Enter only the name of the role, not its full address.")
    if auth == "keys":
        if not re.fullmatch(r"AKIA[A-Z0-9]{12,124}", str(secrets.get("access_key") or "")):
            raise Problem("The access key ID starts with AKIA. Temporary keys, which start with ASIA, stop working after a few hours.")
        if not secrets.get("secret_key"):
            raise Problem("Enter the secret access key.")
    leave = [x for x in re.split(r"[\s,;]+", str(c.get("leave_out") or "").replace("-", "")) if x]
    if any(not re.fullmatch(r"\d{12}", x) for x in leave):
        raise Problem("The accounts to leave out have to be account IDs of 12 digits.")
    regions = [x for x in re.split(r"[\s,;]+", str(c.get("regions") or "").lower()) if x]
    if any(not re.fullmatch(r"[a-z]{2}(-[a-z]+)+-\d", x) for x in regions):
        raise Problem("Regions look like ap-south-1.")
    return ({"auth": auth, "account_id": account if auth == "role" else "", "role": role, "whole": bool(c.get("whole")), "leave_out": ", ".join(leave), "regions": ", ".join(regions)},
            {k: secrets[k].strip() for k in SECRETS} if auth == "keys" else {})


# ---- signing in ----------------------------------------------------------------
def _only_reads(model, **_: Any) -> None:
    if not READS.match(model.name):
        raise Failed("NotARead", f"This service does not make the call {model.name}, because it could change something.")


def changing_session(credentials: dict, operation: str) -> boto3.Session:
    """Only for fixes.py: a session that may read, and make this one kind of change."""
    def guard(model, **_: Any) -> None:
        if model.name != operation and not READS.match(model.name):
            raise Failed("NotAllowed", f"This fix does not make the call {model.name}.")
    return _session(keys={"access_key": credentials["AccessKeyId"], "secret_key": credentials["SecretAccessKey"], "token": credentials["SessionToken"]}, guard=guard)


def _session(credentials=None, keys: dict | None = None, guard=_only_reads) -> boto3.Session:
    core = botocore.session.get_session()
    core.register_component("data_loader", _loader)
    if keys:
        core.set_credentials(keys["access_key"], keys["secret_key"], keys.get("token"))
    elif credentials is not None:
        core._credentials = credentials
    core.set_default_client_config(CONFIG)
    core.register("before-call", guard)
    return boto3.Session(botocore_session=core, region_name=HOME)


def _client(session: boto3.Session, service: str, region: str):
    with _making:  # making a client is not safe from several threads
        return session.client(service, region_name=region)


def words(exc: Exception) -> Failed:
    if isinstance(exc, Failed):
        return exc
    if isinstance(exc, ClientError):
        e = exc.response["Error"]
        code, text = e.get("Code", ""), e.get("Message") or e.get("Code", "")
        denied = code in DENIED or "is not authorized to perform" in text
        found = re.search(r"to perform: ([\w-]+:\w+)", text)
        if denied and "service control policy" in text:
            return Failed("ClosedByPolicy", "A policy of your organisation does not allow this here.", True)
        if denied and found:
            text = f"The role or key may not call {found[1]}."
        return Failed(code, text[:400], denied)
    if isinstance(exc, EndpointConnectionError):
        return Failed("NoAnswer", "The service did not answer in this region.")
    return Failed("NoAnswer", f"AWS could not be reached: {str(exc)[:200]}")


def assume(base: boto3.Session, account: str, role: str, external_id: str) -> boto3.Session:
    """A session in an account, with read access only, that renews itself."""
    sts = _client(base, "sts", HOME)
    extra = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": EXTRA, "Resource": "*"}]}, separators=(",", ":"))

    def fetch() -> dict:
        c = sts.assume_role(RoleArn=f"arn:aws:iam::{account}:role/{role}", RoleSessionName="scan-fabric", ExternalId=external_id, DurationSeconds=3600,
                            PolicyArns=[{"arn": AUDIT}], Policy=extra)["Credentials"]
        return {"access_key": c["AccessKeyId"], "secret_key": c["SecretAccessKey"], "token": c["SessionToken"], "expiry_time": c["Expiration"].isoformat()}
    return _session(DeferredRefreshableCredentials(fetch, "assume-role"))


def who(session: boto3.Session) -> dict:
    return _client(session, "sts", HOME).get_caller_identity()


def server_identity() -> dict | None:
    """The role or user this server works as, for the trust policy in a customer's account."""
    try:
        session = _session()
        me = who(session)
        on_aws = session.get_credentials().method in ("iam-role", "container-role")
    except (BotoCoreError, ClientError):
        return None
    arn = re.sub(r":sts::(\d+):assumed-role/([^/]+)/.*", r":iam::\1:role/\2", me["Arn"])
    return {"account": me["Account"], "arn": arn, "on_aws": on_aws}


def enter(config: dict, secrets: dict, external_id: str) -> tuple[boto3.Session, boto3.Session]:
    """(the session that roles are assumed from, the session in the first account)"""
    base = _session(keys=secrets) if config["auth"] == "keys" else _session()
    return base, assume(base, config["account_id"], config["role"], external_id) if config["auth"] == "role" else base


def test(config: dict, secrets: dict, external_id: str, own: bool) -> dict:
    """Try to get in. Returns which accounts would be scanned."""
    try:
        if config["auth"] == "role" and not own:
            me = server_identity()
            if me and me["account"] == config["account_id"]:
                raise Problem("This account belongs to the service itself.")
        base, first = enter(config, secrets, external_id)
        try:
            me = who(first)
        except ClientError as exc:
            if config["auth"] != "role":
                raise
            raise Problem(f"The role {config['role']} in account {config['account_id']} did not let this service in. Check that the stack was created in that account, with the external ID shown here. "
                          f"AWS said: {exc.response['Error'].get('Message', '')[:200]}") from None
        if config["auth"] == "role" and not own:
            _refuse_open_role(base, config)
        if not config["whole"]:
            return {"accounts": [{"id": me["Account"], "name": alias(first) or me["Account"]}], "unreachable": [], "manages": manages(first, me["Account"])}
        every = members(first, me["Account"], config, True)
        accounts, out = kept(every, config, "account")

        def closed(a: dict) -> str:
            if a["id"] == me["Account"]:
                return ""
            try:
                who(assume(base, a["id"], config["role"], external_id))
            except (ClientError, BotoCoreError) as exc:
                return refused(exc, config["role"])
            return ""
        with ThreadPoolExecutor(8) as pool:  # an organisation can have hundreds of accounts
            left = [a | {"why": why} for a, why in zip(accounts, pool.map(closed, accounts)) if why]
        return {"accounts": accounts, "unreachable": left, "left_out": out}
    except ClientError as exc:
        raise Problem(_reason(exc)) from None
    except BotoCoreError as exc:
        raise Problem("This server has no AWS role or key of its own. Attach a role to the server, or use an access key." if "credentials" in str(exc).lower() else f"AWS could not be reached: {str(exc)[:200]}") from None


def manages(session, account: str) -> bool:
    """Whether the account manages an organisation, whose other accounts would be missed when only this one is scanned."""
    try:
        return _client(session, "organizations", HOME).describe_organization()["Organization"]["MasterAccountId"] == account
    except (ClientError, BotoCoreError, LookupError):
        return False


def refused(exc: Exception, role: str) -> str:
    """Why a role in a member account did not let this service in. AWS does not say whether the role exists."""
    text = exc.response["Error"].get("Message", "") if isinstance(exc, ClientError) else str(exc)
    if "no identity-based policy allows" in text:
        return f"The role or user of this service may not call sts:AssumeRole on the role {role}. Add that permission to it."
    if "service control policy" in text:
        return "A policy of the organisation forbids getting into this account."
    if isinstance(exc, ClientError) and exc.response["Error"].get("Code") in DENIED:
        return f"The role {role} is missing in this account, or does not trust this service. The stack for the whole organisation creates it: in the management account, in CloudFormation, StackSets, ScanFabricReadOnly, the tab Stack instances shows whether it worked there."
    return f"AWS said: {text[:200]}"


def root(config: dict, secrets: dict, external_id: str) -> str:
    """The ID of the root of the organisation, or nothing when it cannot be asked."""
    try:
        return _client(enter(config, secrets, external_id)[1], "organizations", HOME).list_roots()["Roots"][0]["Id"]
    except (ClientError, BotoCoreError, LookupError):
        return ""


def _reason(exc: ClientError) -> str:
    code = exc.response["Error"].get("Code", "")
    if code in ("InvalidClientTokenId", "SignatureDoesNotMatch", "UnrecognizedClientException"):
        return "AWS does not know this access key, or the secret does not belong to it."
    if code == "AWSOrganizationsNotInUseException":
        return "This account is not part of an organisation. Choose to scan only this account."
    return f"AWS refused: {words(exc)}"


def _refuse_open_role(base: boto3.Session, config: dict) -> None:
    """A role that also works without the external ID could be used through somebody else's account here."""
    try:
        _client(base, "sts", HOME).assume_role(RoleArn=f"arn:aws:iam::{config['account_id']}:role/{config['role']}", RoleSessionName="scan-fabric-check", DurationSeconds=900)
    except ClientError:
        return
    raise Problem("The role lets this service in without the external ID, so another customer could use it too. Create the role with the template shown here.")


def alias(session: boto3.Session) -> str:
    try:
        return (_client(session, "iam", HOME).list_account_aliases()["AccountAliases"] or [""])[0]
    except (ClientError, BotoCoreError):
        return ""


def members(first: boto3.Session, own: str, config: dict, every: bool = False) -> list[dict]:
    """The active accounts of the organisation, without the ones to leave out unless `every` is true."""
    try:
        pages = _client(first, "organizations", HOME).get_paginator("list_accounts").paginate()
        found, closed = [], []
        for a in (a for page in pages for a in page["Accounts"]):  # AWS is replacing Status with State, so an account with neither counts as open
            (found if (a.get("State") or a.get("Status") or "ACTIVE") == "ACTIVE" else closed).append({"id": a["Id"], "name": a["Name"]})
    except ClientError as exc:
        if exc.response["Error"].get("Code") in DENIED:
            raise Problem("The accounts of the organisation cannot be listed from here. Use the management account, or an account that is a delegated administrator of AWS Organizations.") from None
        raise
    if not found:
        raise Problem(f"AWS named no active account in this organisation{f', only {len(closed)} that are closed, suspended or not active yet' if closed else ''}. Check in AWS Organizations that this is the right management account.")
    found.sort(key=lambda a: (a["id"] != own, a["name"]))
    return found if every else kept(found, config, "account")[0]


def template(principal: str, external_id: str, fixes: list[str], whole: bool = False, at: str = "") -> str:
    """CloudFormation that lets this service in. For one account it holds the role. For an organisation the same stack
    also holds a StackSet, which puts the role into every member account, because AWS never deploys a StackSet to the
    management account. The role has the same logical name in both, so a stack for one account can be updated to the one
    for the organisation, and keeps its role. `fixes` are the actions of the second role, which is off by default."""
    folder = Path(__file__).parent
    listed = lambda actions: "\n".join(f"                  - {a}" for a in actions)  # noqa: E731
    one = (folder / "role.yaml").read_text()
    for mark, value in (("@@PRINCIPAL@@", principal), ("@@EXTERNAL@@", external_id), ("@@EXTRA@@", listed(EXTRA)), ("@@FIXES@@", listed(fixes))):
        one = one.replace(mark, value)
    if not whole:
        return one
    root, members = (folder / "organisation.yaml").read_text().split("# ----\n")
    root = root.replace("@@ROOT@@", f'    Default: "{at}"\n' if at else "")
    members = members.replace("@@ROLE@@", "\n".join(" " * 8 + line if line else "" for line in one.splitlines()))
    return one.replace("Conditions:\n", root + "Conditions:\n", 1).replace("\nDescription: ", "\nDescription: For the management account and every member account of an organisation. ", 1).replace("\nOutputs:\n", "\n" + members.rstrip("\n") + "\nOutputs:\n", 1)


# ---- reading ----------------------------------------------------------------------
class AwsPlace(Place):
    def __init__(self, session, account: str, name: str, region: str, scopes: tuple[str, ...], regions: list[str], whole: "AwsPlace | None" = None):
        super().__init__(account, name, region, scopes)
        self.session, self.regions, self.whole = session, regions, whole or self
        self._clients: dict[tuple[str, str], Any] = {}
        self._others: list[AwsPlace] = []

    def client(self, service: str, region: str | None = None):
        at = region or self.region
        if at == "global":
            at = HOME
        with self._lock:
            if (service, at) not in self._clients:
                self._clients[service, at] = _client(self.session, service, at)
            return self._clients[service, at]

    def there(self, service: str, region: str | None) -> bool:
        """Whether AWS offers the service in the region. Regions this version does not know yet are tried."""
        at = region or self.region
        if at == "global" or at not in self.session.get_available_regions("ec2"):
            return True
        known = self.session.get_available_regions(service)
        return not known or at in known

    def get(self, service: str, operation: str, region: str | None = None, **kw: Any) -> dict:
        def ask():
            if not self.there(service, region):
                raise Failed("NotOffered", "AWS does not offer this service in this region.")
            try:
                return getattr(self.client(service, region), operation)(**kw)
            except (ClientError, BotoCoreError) as exc:
                raise words(exc) from None
        return self.once((service, operation, region, json.dumps(kw, sort_keys=True, default=str)), ask)

    def all(self, service: str, operation: str, key: str, region: str | None = None, **kw: Any) -> list:
        def ask():
            if not self.there(service, region):
                raise Failed("NotOffered", "AWS does not offer this service in this region.")
            try:
                c = self.client(service, region)
                if c.can_paginate(operation):
                    return [x for page in c.get_paginator(operation).paginate(**kw) for x in page.get(key) or []]
                out, more = [], dict(kw)
                shape = c.meta.service_model.operation_model(c.meta.method_to_api_mapping[operation]).input_shape
                token = next((n for n in ("NextToken", "nextToken", "Marker") if shape and n in shape.members), None)
                while True:
                    got = getattr(c, operation)(**more)
                    out += got.get(key) or []
                    following = got.get(token) or got.get("NextMarker") if token else None
                    if not following:
                        return out
                    more[token] = following
            except (ClientError, BotoCoreError) as exc:
                raise words(exc) from None
        return self.once((service, operation, key, region, json.dumps(kw, sort_keys=True, default=str)), ask)

    # ---- answers that several checks use -------------------------------------------
    def credentials(self) -> list[dict]:
        """The credential report: every user with the age and last use of passwords and keys."""
        def ask():
            iam = self.client("iam")
            try:
                for _ in range(40):
                    if iam.generate_credential_report()["State"] == "COMPLETE":
                        return list(csv.DictReader(io.StringIO(iam.get_credential_report()["Content"].decode())))
                    time.sleep(1.5)
            except (ClientError, BotoCoreError) as exc:
                raise words(exc) from None
            raise Failed("NoAnswer", "AWS did not finish the credential report in time.")
        return self.once("credentials", ask)

    def iam(self, part: str) -> list[dict]:
        def ask():
            out: dict[str, list] = {"UserDetailList": [], "GroupDetailList": [], "RoleDetailList": [], "Policies": []}
            try:
                for page in self.client("iam").get_paginator("get_account_authorization_details").paginate():
                    for k in out:
                        out[k] += page.get(k) or []
            except (ClientError, BotoCoreError) as exc:
                raise words(exc) from None
            return out
        return self.once("iam", ask)[part]

    def buckets(self) -> list[dict]:
        def ask():
            out = []
            for b in self.all("s3", "list_buckets", "Buckets", MaxBuckets=1000):
                at = b.get("BucketRegion") or self.get("s3", "get_bucket_location", Bucket=b["Name"]).get("LocationConstraint") or HOME
                out.append({"Name": b["Name"], "region": "eu-west-1" if at == "EU" else at, "arn": f"arn:aws:s3:::{b['Name']}", "made": b.get("CreationDate")})
            return out
        return self.once("buckets", ask)

    def instances(self) -> list[dict]:
        return [i for r in self.all("ec2", "describe_instances", "Reservations") for i in r["Instances"] if i["State"]["Name"] not in ("terminated", "shutting-down")]

    def queue(self, url: str) -> dict:
        return self.get("sqs", "get_queue_attributes", QueueUrl=url, AttributeNames=["All"]).get("Attributes") or {}

    def distributions(self) -> list[dict]:
        def ask():
            try:
                return [d for page in self.client("cloudfront").get_paginator("list_distributions").paginate() for d in (page.get("DistributionList") or {}).get("Items") or []]
            except (ClientError, BotoCoreError) as exc:
                raise words(exc) from None
        return self.once("distributions", ask)

    def places(self) -> list["AwsPlace"]:
        """The same account in each region."""
        with self._lock:
            if not self._others:
                self._others = [AwsPlace(self.session, self.account, self.account_name, r, (), self.regions, self) for r in self.regions]
        return self._others

    def close(self) -> None:
        super().close()
        self._clients.clear()


def places(config: dict, secrets: dict, external_id: str, own: bool, limit: int | None = None):
    """The parts of a scan, one account at a time: (account, name, its places or the reason it could not be read)."""
    try:
        base, first = enter(config, secrets, external_id)
        me = who(first)["Account"]
        accounts = members(first, me, config) if config["whole"] else [{"id": me, "name": alias(first) or me}]
    except (ClientError, BotoCoreError) as exc:
        raise Problem(_reason(exc) if isinstance(exc, ClientError) else str(words(exc))) from None
    if limit is not None and len(accounts) > limit:
        raise Problem(f"This organisation has {len(accounts)} accounts, and your plan has room for {limit}. Leave some accounts out, or choose a larger plan.")

    def one(a: dict):
        session = first if a["id"] == me else assume(base, a["id"], config["role"], external_id)
        try:
            opted = [r["RegionName"] for r in _client(session, "ec2", HOME).describe_regions()["Regions"]]
        except (ClientError, BotoCoreError) as exc:
            if isinstance(exc, ClientError) and exc.operation_name == "AssumeRole":
                raise Problem(refused(exc, config["role"])) from None
            raise Problem(str(words(exc))) from None
        chosen = [r for r in config["regions"].split(", ") if r]
        regions = [r for r in opted if not chosen or r in chosen]
        if not regions:
            raise Problem(f"None of the chosen regions ({config['regions']}) is turned on in this account.")
        usable = [r for r in regions if not _closed(session, r)]
        scopes = ("account", "organization") if a["id"] == me and config["whole"] else ("account",)
        whole = AwsPlace(session, a["id"], a["name"], "global", scopes, usable)
        return [whole] + [AwsPlace(session, a["id"], a["name"], r, ("region",), usable, whole) for r in usable]
    return [(a["id"], a["name"], lambda a=a: one(a)) for a in accounts]


def _closed(session, region: str) -> bool:
    """Whether the organisation's policies forbid the region. Then nothing can be in use there that we could read."""
    try:
        _client(session, "ec2", region).describe_vpcs(MaxResults=5)
    except (ClientError, BotoCoreError) as exc:
        return words(exc).code == "ClosedByPolicy"
    return False
