"""AWS: the organisation, accounts, people and permissions."""

from __future__ import annotations

import datetime as dt

from . import bad, check, good
from .policy import as_list, full_admin, public, statements

A = "Identity and access"
IAM = "https://docs.aws.amazon.com/IAM/latest/UserGuide/"
ORG = "https://docs.aws.amazon.com/organizations/latest/userguide/"
NOW = lambda: dt.datetime.now(dt.timezone.utc)  # noqa: E731


def days(at) -> int | None:
    """Days since a time, given as a datetime or as text in the credential report."""
    if not at or at in ("N/A", "not_supported", "no_information"):
        return None
    if isinstance(at, str):
        at = dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
    return (NOW() - at).days


# ---- organisation -----------------------------------------------------------
@check("org-root-access", "Root sign-in of member accounts is managed centrally", "high", "Organisation", scope="organization", cis="2.1.1",
       why="Every member account has a root user that can do everything and that no policy in the account can stop. With central management you can remove those passwords and keys altogether.",
       fix=["Sign in to the management account and open IAM, then Root access management.", "Choose Enable, and turn on both root credentials management and privileged root actions.",
            "Delete the root passwords, keys and MFA devices of the member accounts from that page."],
       cli="aws organizations enable-aws-service-access --service-principal iam.amazonaws.com && aws iam enable-organizations-root-credentials-management", link=IAM + "id_root-enable-root-access.html")
def org_root(p):
    try:
        on = p.get("iam", "list_organizations_features").get("EnabledFeatures") or []
    except p.Failed as exc:
        if exc.code not in ("ServiceAccessNotEnabledException", "OrganizationNotFoundException", "OrganizationNotInAllFeaturesModeException"):
            raise
        on = []
    yield good(p.account) if "RootCredentialsManagement" in on else bad(p.account, "Central management of root credentials is off.")


@check("org-guardrails", "Service control policies set limits for all accounts", "medium", "Organisation", scope="organization", cis="2.1.2~",
       why="Permissions inside an account can always be widened by that account's administrators. A service control policy is a limit they cannot lift, for example against turning off logging or using unapproved regions.",
       fix=["In AWS Organizations, open Policies and turn on service control policies.", "Write a policy that denies what no account should ever do, such as stopping CloudTrail or leaving the organisation.",
            "Try it on a test account first, then attach it to the root or to every organisational unit."],
       cli="aws organizations list-policies --filter SERVICE_CONTROL_POLICY", link=ORG + "orgs_manage_policies_scps.html")
def org_scp(p):
    own = [x for x in p.all("organizations", "list_policies", "Policies", Filter="SERVICE_CONTROL_POLICY") if not x.get("AwsManaged")]
    used = [x for x in own if p.all("organizations", "list_targets_for_policy", "Targets", PolicyId=x["Id"])]
    yield good(p.account) if used else bad(p.account, "No service control policy of your own is attached to anything.")


@check("org-policy-admin", "An account other than the management account manages organisation policies", "low", "Organisation", scope="organization", cis="2.1.5",
       why="The management account is not limited by service control policies, so few people should sign in to it. Delegating policy management to a security account keeps daily work out of it.",
       fix=["In AWS Organizations, open Settings and find Delegated administrator for AWS Organizations.", "Choose Delegate, and allow your security account the policy actions it needs and nothing more."],
       link=ORG + "orgs_delegate_policies.html")
def org_delegate(p):
    try:
        p.get("organizations", "describe_resource_policy")
        yield good(p.account)
    except p.Failed as exc:
        if exc.code != "ResourcePolicyNotFoundException":
            raise
        yield bad(p.account, "Policies can only be managed from the management account.")


@check("org-service-admins", "Security services are run from a delegated account", "low", "Organisation", scope="organization", cis="2.1.6~",
       why="Services such as GuardDuty, Security Hub and CloudTrail can be run for the whole organisation from a security account, so nobody needs the management account for it.",
       fix=["Choose the account that your security team uses.", "In each service's settings in the management account, register that account as delegated administrator."],
       cli="aws organizations list-delegated-administrators", link=ORG + "orgs_integrate_delegated_admin.html")
def org_services(p):
    yield good(p.account) if p.all("organizations", "list_delegated_administrators", "DelegatedAdministrators") else bad(p.account, "No account is registered as delegated administrator for any service.")


# ---- the account and its root user --------------------------------------------
@check("security-contact", "The account has a security contact", "medium", A, scope="account", cis="2.3", aws="Account.1",
       why="AWS writes to this address when it sees abuse or a leaked key. Without it, the message goes to the account owner's mailbox, which often nobody reads.",
       fix=["Open the account menu at the top right and choose Account.", "Under Alternate contacts, edit Security and enter a mailbox that a team reads, with a phone number."],
       cli="aws account put-alternate-contact --alternate-contact-type SECURITY --name 'Security team' --title Security --email-address SECURITY@EXAMPLE.COM --phone-number '+91 00000 00000'",
       link="https://docs.aws.amazon.com/accounts/latest/reference/manage-acct-update-contact-alternate.html")
def security_contact(p):
    try:
        p.get("account", "get_alternate_contact", AlternateContactType="SECURITY")
        yield good(p.account)
    except p.Failed as exc:
        if exc.code != "ResourceNotFoundException":
            raise
        yield bad(p.account, "No security contact is entered.")


def summary(p) -> dict:
    return p.get("iam", "get_account_summary")["SummaryMap"]


@check("root-keys", "The root user has no access keys", "critical", A, scope="account", cis="2.4", aws="IAM.4",
       why="A root access key gives full control of the account, including billing and closing it, and cannot be limited. If it leaks, the account is lost.",
       fix=["Find out what still uses the key, and give it an IAM role instead.", "Sign in as the root user, open Security credentials, deactivate the key, and delete it once nothing breaks."],
       link=IAM + "id_root-user_manage_delete-key.html")
def root_keys(p):
    yield bad(f"root/{p.account}", "The root user has an active access key.", "Root user") if summary(p).get("AccountAccessKeysPresent") else good(f"root/{p.account}")


@check("root-mfa", "The root user signs in with a second factor", "critical", A, scope="account", cis="2.5",
       why="With only a password, anybody who learns it or resets it through the mailbox owns the account.",
       fix=["Sign in as the root user and open Security credentials.", "Assign an MFA device. A passkey or security key is the safest choice. Register a second one as a spare."],
       link=IAM + "enable-mfa-for-root.html")
def root_mfa(p):
    s = summary(p)
    if s.get("AccountMFAEnabled") or s.get("AccountPasswordPresent") == 0:
        yield good(f"root/{p.account}")
    else:
        yield bad(f"root/{p.account}", "The root user has no MFA device.", "Root user")


@check("root-hardware-mfa", "The root user's second factor is a hardware device", "medium", A, scope="account", cis="2.6", aws="IAM.6",
       why="A code app on a phone can be copied or tricked out of somebody. A hardware key cannot, and it can be locked away.",
       fix=["Buy two FIDO2 security keys.", "As the root user, open Security credentials, add both keys, then remove the authenticator app."], link=IAM + "enable-hw-mfa-for-root.html")
def root_hardware(p):
    s, who = summary(p), f"root/{p.account}"
    if s.get("AccountPasswordPresent") == 0:
        yield good(who)
    elif not s.get("AccountMFAEnabled"):
        yield bad(who, "The root user has no MFA device.", "Root user")
    elif any(str(d.get("SerialNumber", "")).endswith(":mfa/root-account-mfa-device") for d in p.all("iam", "list_virtual_mfa_devices", "VirtualMFADevices")):
        yield bad(who, "The root user uses an authenticator app.", "Root user")
    else:
        yield good(who)


@check("root-use", "The root user is not used for daily work", "high", A, scope="account", cis="2.7",
       why="Work done as root cannot be limited or traced to a person.",
       fix=["Find out who signed in as root and why, in the CloudTrail event history.", "Give that person an ordinary administrator role, and keep root for the few tasks that need it."], link=IAM + "root-user-tasks.html")
def root_use(p):
    row = next((r for r in p.credentials() if r["user"] == "<root_account>"), None)
    if row is None:
        return
    used = [d for d in (days(row.get(k)) for k in ("password_last_used", "access_key_1_last_used_date", "access_key_2_last_used_date")) if d is not None]
    yield bad(f"root/{p.account}", f"The root user was last used {min(used)} days ago.", "Root user") if used and min(used) < 90 else good(f"root/{p.account}")


# ---- passwords and keys -------------------------------------------------------
def password_policy(p) -> dict | None:
    try:
        return p.get("iam", "get_account_password_policy")["PasswordPolicy"]
    except p.Failed as exc:
        if exc.code != "NoSuchEntity":
            raise
        return None


@check("password-length", "Passwords need at least 14 characters", "medium", A, scope="account", cis="2.8", aws="IAM.7",
       why="Short passwords can be guessed. AWS accepts 8 characters unless you ask for more.",
       fix=["In IAM, open Account settings and edit the password policy.", "Set the minimum length to 14 or more."],
       cli="aws iam update-account-password-policy --minimum-password-length 14 --password-reuse-prevention 24 --require-symbols --require-numbers --require-uppercase-characters --require-lowercase-characters",
       link=IAM + "id_credentials_passwords_account-policy.html")
def password_length(p):
    c = password_policy(p)
    n = (c or {}).get("MinimumPasswordLength", 0)
    yield good(p.account) if n >= 14 else bad(p.account, f"The policy asks for {n} characters." if c else "There is no password policy.")


@check("password-reuse", "Old passwords cannot be used again", "low", A, scope="account", cis="2.9",
       why="Going back to an old password undoes a change that was made because the old one was known to somebody.",
       fix=["In IAM, open Account settings and edit the password policy.", "Turn on Prevent password reuse and remember 24 passwords."],
       cli="aws iam update-account-password-policy --minimum-password-length 14 --password-reuse-prevention 24 --require-symbols --require-numbers --require-uppercase-characters --require-lowercase-characters",
       link=IAM + "id_credentials_passwords_account-policy.html")
def password_reuse(p):
    n = (password_policy(p) or {}).get("PasswordReusePrevention", 0)
    yield good(p.account) if n >= 24 else bad(p.account, f"The policy remembers {n} passwords, not 24.")


def people(p) -> list[dict]:
    return [r for r in p.credentials() if r["user"] != "<root_account>"]


@check("user-mfa", "Everybody who signs in with a password uses a second factor", "high", A, scope="account", cis="2.10", aws="IAM.5",
       why="A stolen password is the most common way into a cloud account. The second factor stops it.",
       fix=["Ask the person to open Security credentials and assign an MFA device.", "Better still, move people to IAM Identity Center and delete their IAM users."],
       cli="aws iam list-mfa-devices --user-name {name}", link=IAM + "id_credentials_mfa_enable.html")
def user_mfa(p):
    for r in people(p):
        if r["password_enabled"] == "true":
            yield good(r["arn"], r["user"]) if r["mfa_active"] == "true" else bad(r["arn"], "Signs in with only a password.", r["user"])


@check("unused-credentials", "Passwords and keys unused for 45 days are turned off", "medium", A, scope="account", cis="2.11", aws="IAM.8",
       why="Nobody notices when a forgotten key is stolen, because nobody expects it to be used.",
       fix=["Check with the owner that it is no longer needed.", "In IAM, open the user, then Security credentials. Turn off the console access or deactivate the key.", "Delete it after a few weeks without complaints."],
       cli="aws iam list-access-keys --user-name {name}\naws iam update-access-key --user-name {name} --status Inactive --access-key-id KEY_ID", link=IAM + "id_credentials_finding-unused.html")
def unused(p):
    for r in people(p):
        old = []
        if r["password_enabled"] == "true":
            n = days(r["password_last_used"])
            n = days(r.get("password_last_changed")) if n is None else n
            if n is None or n > 45:
                old.append(f"password unused for {n} days" if n is not None else "password never used")
        for k in "12":
            if r.get(f"access_key_{k}_active") == "true":
                n = days(r[f"access_key_{k}_last_used_date"])
                n = days(r.get(f"access_key_{k}_last_rotated")) if n is None else n
                if n is not None and n > 45:
                    old.append(f"access key {k} unused for {n} days")
        if old:
            yield bad(r["arn"], ", ".join(old).capitalize() + ".", r["user"])
        elif "true" in (r["password_enabled"], r.get("access_key_1_active"), r.get("access_key_2_active")):
            yield good(r["arn"], r["user"])


@check("key-age", "Access keys are replaced every 90 days", "medium", A, scope="account", cis="2.12", aws="IAM.3",
       why="Keys end up in scripts, laptops and backups. Replacing them limits how long a lost copy works.",
       fix=["Create a second key for the user and put it wherever the old one is used.", "Watch the old key's last use. When it stops, deactivate it, then delete it.", "Where you can, use a role instead, which needs no key at all."],
       cli="aws iam create-access-key --user-name {name}", link=IAM + "id-credentials-access-keys-update.html")
def key_age(p):
    for r in people(p):
        ages = [n for k in "12" if r.get(f"access_key_{k}_active") == "true" and (n := days(r[f"access_key_{k}_last_rotated"])) is not None]
        if ages:
            yield bad(r["arn"], f"The oldest key is {max(ages)} days old.", r["user"]) if max(ages) > 90 else good(r["arn"], r["user"])


# ---- permissions ----------------------------------------------------------------
@check("user-policies", "People get permissions through groups", "low", A, scope="account", cis="2.13", aws="IAM.2",
       why="Permissions given one by one are forgotten when somebody changes jobs. A group shows at a glance who can do what.",
       fix=["Create a group for the job and attach the policy to it.", "Add the user to the group, then detach the policy from the user."],
       cli="aws iam list-attached-user-policies --user-name {name}\naws iam list-user-policies --user-name {name}", link=IAM + "id_groups.html")
def user_policies(p):
    for u in p.iam("UserDetailList"):
        own = [x["PolicyName"] for x in (u.get("AttachedManagedPolicies") or []) + (u.get("UserPolicyList") or [])]
        yield bad(u["Arn"], f"Has its own policies: {', '.join(own[:5])}.", u["UserName"]) if own else good(u["Arn"], u["UserName"])


@check("admin-policy", "No policy of your own allows everything", "high", A, scope="account", cis="2.14", aws="IAM.1",
       why="A policy with every action on every resource makes whoever holds it an administrator, also when only one service was meant.",
       fix=["Look at what the policy is really used for, with IAM Access Analyzer policy generation or the last-accessed information.", "Write a policy with only those actions and resources, attach it, and remove the old one."],
       link=IAM + "access_policies_job-functions_create-policies.html")
def admin_policy(p):
    for x in p.iam("Policies"):
        if x["Arn"].split(":")[4] == "aws" or not x.get("AttachmentCount"):
            continue
        doc = next((v["Document"] for v in x["PolicyVersionList"] if v["IsDefaultVersion"]), None)
        yield bad(x["Arn"], f"Allows every action on every resource, and is attached {x['AttachmentCount']} times.", x["Arn"].rsplit("/", 1)[-1]) if full_admin(doc) else good(x["Arn"], x["Arn"].rsplit("/", 1)[-1])
    for kind, inline, name in (("UserDetailList", "UserPolicyList", "UserName"), ("RoleDetailList", "RolePolicyList", "RoleName"), ("GroupDetailList", "GroupPolicyList", "GroupName")):
        for who in p.iam(kind):
            for x in who.get(inline) or []:
                if full_admin(x["PolicyDocument"]):
                    yield bad(f"{who['Arn']}#{x['PolicyName']}", "Its own policy allows every action on every resource.", who[name])


@check("admin-access", "Full administrator access is given to few", "medium", A, scope="account", cis="2.14",
       why="Every holder of AdministratorAccess is a way to lose the whole account. Roles made by IAM Identity Center are not listed here, because people use those with a sign-in and for a limited time.",
       fix=["Check whether the user, group or role still needs it.", "Replace it with a job function policy such as PowerUserAccess or with one written for the task.", "If it is meant to stay, accept the finding and write down why."],
       link=IAM + "access_policies_job-functions.html")
def admin_access(p):
    for kind, name in (("UserDetailList", "UserName"), ("RoleDetailList", "RoleName"), ("GroupDetailList", "GroupName")):
        for who in p.iam(kind):
            if who[name].startswith("AWSReservedSSO_"):
                continue
            has = any(x["PolicyArn"].endswith(":aws:policy/AdministratorAccess") for x in who.get("AttachedManagedPolicies") or [])
            yield bad(who["Arn"], "Has the AdministratorAccess policy.", who[name]) if has else good(who["Arn"], who[name])


def attached_to(p, policy: str) -> list[str]:
    return [who[n] for kind, n in (("UserDetailList", "UserName"), ("RoleDetailList", "RoleName"), ("GroupDetailList", "GroupName")) for who in p.iam(kind)
            if any(x["PolicyArn"].endswith(f":aws:policy/{policy}") for x in who.get("AttachedManagedPolicies") or [])]


@check("support-role", "Somebody can open a case with AWS Support", "low", A, scope="account", cis="2.15",
       why="In an incident you do not want to find out that nobody has permission to ask AWS for help.",
       fix=["Create a role for the people who handle incidents.", "Attach the AWS managed policy AWSSupportAccess to it."],
       cli="aws iam attach-role-policy --role-name ROLE --policy-arn arn:aws:iam::aws:policy/AWSSupportAccess", link="https://docs.aws.amazon.com/awssupport/latest/user/accessing-support.html")
def support_role(p):
    yield good(p.account) if attached_to(p, "AWSSupportAccess") else bad(p.account, "The AWSSupportAccess policy is not attached to anybody.")


@check("expired-certificates", "No expired certificates are kept in IAM", "low", A, scope="account", cis="2.17",
       why="An expired certificate that is put on a load balancer by mistake shows every visitor a warning.",
       fix=["Make sure nothing uses the certificate.", "Delete it, and use AWS Certificate Manager for new ones, which renews them."],
       cli="aws iam delete-server-certificate --server-certificate-name {name}", link=IAM + "id_credentials_server-certs_manage.html")
def certificates(p):
    for c in p.all("iam", "list_server_certificates", "ServerCertificateMetadataList"):
        n = days(c.get("Expiration"))
        yield bad(c["Arn"], f"Expired {n} days ago.", c["ServerCertificateName"]) if n is not None and c["Expiration"] < NOW() else good(c["Arn"], c["ServerCertificateName"])


@check("access-analyzer", "IAM Access Analyzer watches for access from outside", "medium", A, cis="2.18",
       why="It tells you when a bucket, key, queue or role can be used from another account. It costs nothing for this kind of finding, and works per region.",
       fix=["Open IAM, then Access Analyzer, and choose this region.", "Create an analyzer for external access. In an organisation, one with the organisation as its zone of trust covers all accounts, but this check still asks for one here."],
       cli="aws accessanalyzer create-analyzer --region {region} --analyzer-name external-access --type ACCOUNT", link=IAM + "what-is-access-analyzer.html")
def analyzer(p):
    on = [a for a in p.all("accessanalyzer", "list_analyzers", "analyzers") if a["type"] in ("ACCOUNT", "ORGANIZATION") and a["status"] == "ACTIVE"]
    yield good(p.region) if on else bad(p.region, "No analyzer for external access is active in this region.")


@check("cloudshell", "Full CloudShell access is limited", "low", A, scope="account", cis="2.20",
       why="CloudShell can move files between the account and somebody's own computer, which makes it an easy way out for data.",
       fix=["Detach AWSCloudShellFullAccess.", "If people need CloudShell, give them a policy without the file upload and download actions."],
       link="https://docs.aws.amazon.com/cloudshell/latest/userguide/sec-auth-with-identities.html")
def cloudshell(p):
    who = attached_to(p, "AWSCloudShellFullAccess")
    yield bad(p.account, f"AWSCloudShellFullAccess is attached to {', '.join(who[:5])}.") if who else good(p.account)


@check("role-trust", "No role can be taken over by just anybody", "critical", A, scope="account",
       why="A trust policy that names everybody lets any AWS account in the world use the role and its permissions.",
       fix=["In IAM, open the role, then Trust relationships.", "Name the exact accounts or roles that need it. For an outside company, also ask for an external ID."],
       cli="aws iam get-role --role-name {name} --query Role.AssumeRolePolicyDocument", link=IAM + "id_roles_update-role-trust-policy.html")
def role_trust(p):
    for r in p.iam("RoleDetailList"):
        open_ = public(r["AssumeRolePolicyDocument"])
        yield bad(r["Arn"], "Its trust policy lets every AWS account in.", r["RoleName"]) if open_ else good(r["Arn"], r["RoleName"])


@check("role-web-identity", "Roles for GitHub only trust named repositories", "critical", A, scope="account",
       why="GitHub signs tokens for every repository in the world. A role that does not say which repository it means can be used from anybody's workflow.",
       fix=["In IAM, open the role, then Trust relationships.", "Add a condition on token.actions.githubusercontent.com:sub with your organisation, repository and branch."],
       link=IAM + "id_roles_providers_create_oidc_secure-by-default.html")
def role_github(p):
    host = "token.actions.githubusercontent.com"
    for r in p.iam("RoleDetailList"):
        mine = [s for s in statements(r["AssumeRolePolicyDocument"]) if s.get("Effect") == "Allow" and isinstance(s.get("Principal"), dict)
                and any(host in str(f) for f in as_list(s["Principal"].get("Federated")))]
        if not mine:
            continue

        def named(s):
            subs = [str(v) for op, tests in (s.get("Condition") or {}).items() if "Not" not in op and "IfExists" not in op for k, vs in tests.items() if k.lower() in (host + ":sub", host + ":repository") for v in as_list(vs)]
            return bool(subs) and all(v.removeprefix("repo:")[:1] not in ("*", "?", "") and v != "repo*" for v in subs)
        yield good(r["Arn"], r["RoleName"]) if all(named(s) for s in mine) else bad(r["Arn"], "Trusts GitHub without naming a repository.", r["RoleName"])


@check("bedrock-role-trust", "Roles that Bedrock uses only work for your own resources", "medium", "AI services", scope="account", cis="7.1.5",
       why="Without these conditions, a Bedrock resource in somebody else's account could be pointed at your role and use its permissions.",
       fix=["In IAM, open the role, then Trust relationships.", "Add a condition with aws:SourceAccount set to this account, and one with aws:SourceArn set to the agent, knowledge base or job that uses the role."],
       link="https://docs.aws.amazon.com/bedrock/latest/userguide/cross-service-confused-deputy-prevention.html")
def bedrock_trust(p):
    for r in p.iam("RoleDetailList"):
        if r.get("Path", "").startswith("/aws-service-role/"):
            continue
        mine = [s for s in statements(r["AssumeRolePolicyDocument"]) if s.get("Effect") == "Allow" and isinstance(s.get("Principal"), dict)
                and any(str(x) in ("bedrock.amazonaws.com", "bedrock-agentcore.amazonaws.com") for x in as_list(s["Principal"].get("Service")))]
        if not mine:
            continue

        def pinned(s):
            keys = {k.lower(): [str(v) for v in as_list(vs)] for tests in (s.get("Condition") or {}).values() for k, vs in tests.items()}
            arns = keys.get("aws:sourcearn", [])
            return keys.get("aws:sourceaccount") == [p.account] and arns and all(len(a.split(":")) > 5 and a.split(":")[4] == p.account and a.split(":")[5] not in ("", "*") for a in arns)
        yield good(r["Arn"], r["RoleName"]) if all(pinned(s) for s in mine) else bad(r["Arn"], "The conditions on the source account and source resource are missing or too wide.", r["RoleName"])


@check("bedrock-keys", "Long-term Bedrock API keys are replaced every 90 days", "medium", "AI services", scope="account", cis="7.1.6",
       why="A Bedrock API key works for anybody who has it, and using large models with a stolen key is expensive.",
       fix=["Create a new key, change the application, then delete the old key.", "Better, use short-term keys or a role."],
       cli="aws iam list-service-specific-credentials --all-users --service-name bedrock.amazonaws.com", link="https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys.html")
def bedrock_keys(p):
    for c in p.all("iam", "list_service_specific_credentials", "ServiceSpecificCredentials", AllUsers=True, ServiceName="bedrock.amazonaws.com"):
        if c["Status"] == "Active":
            n = days(c["CreateDate"])
            yield bad(c["ServiceSpecificCredentialId"], f"The key of {c['UserName']} is {n} days old.", c["UserName"]) if n > 90 else good(c["ServiceSpecificCredentialId"], c["UserName"])


