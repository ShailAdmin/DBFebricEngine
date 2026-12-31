"""AWS: records of what happens, and alarms about it."""

from __future__ import annotations

import re

from . import bad, check, good

A, B = "Logging", "Alarms"
CT = "https://docs.aws.amazon.com/awscloudtrail/latest/userguide/"


def trails(p) -> list[dict]:
    """All trails that this account can see, each one once."""
    found = {t["TrailARN"]: t for t in p.get("cloudtrail", "describe_trails", includeShadowTrails=True)["trailList"]}
    for r in p.regions:  # trails for one region only show up there
        for t in p.get("cloudtrail", "describe_trails", region=r, includeShadowTrails=False)["trailList"]:
            found.setdefault(t["TrailARN"], t)
    return list(found.values())


def own_trails(p) -> list[dict]:
    """Without the ones that belong to the organisation's management account, which can only be changed there."""
    return [t for t in trails(p) if t["TrailARN"].split(":")[4] == p.account]


def logging_on(p, t: dict) -> bool:
    return p.get("cloudtrail", "get_trail_status", region=t["HomeRegion"], Name=t["TrailARN"])["IsLogging"]


def selectors(p, t: dict) -> dict:
    return p.get("cloudtrail", "get_event_selectors", region=t["HomeRegion"], TrailName=t["TrailARN"])


def fields(selector: dict) -> dict[str, list[str]]:
    return {f["Field"]: f.get("Equals") or [] for f in selector["FieldSelectors"]}


def narrowing(selector: dict, *fine: str) -> bool:
    """Whether an advanced selector leaves something out."""
    return any(f["Field"] not in fine for f in selector["FieldSelectors"])


def all_management(p, t: dict) -> bool:
    got = selectors(p, t)
    if any(s.get("IncludeManagementEvents") and s.get("ReadWriteType") == "All" for s in got.get("EventSelectors") or []):
        return True
    kinds = set()
    for s in got.get("AdvancedEventSelectors") or []:
        f = fields(s)
        if f.get("eventCategory") == ["Management"] and not narrowing(s, "eventCategory", "readOnly", "eventSource"):
            kinds |= {"true", "false"} if not f.get("readOnly") else set(f["readOnly"])
    return kinds == {"true", "false"}


@check("trail", "CloudTrail records activity in all regions", "critical", A, scope="account", cis="4.1", aws="CloudTrail.1",
       why="CloudTrail is the record of who did what. Without it, an intrusion cannot be reconstructed, and the alarms below have nothing to work with.",
       fix=["Open CloudTrail and create a trail. In an organisation, create it in the management account and turn it on for all accounts.", "Keep Multi-region on, and record both read and write management events.",
            "Send it to a bucket in a separate account that few people can change."],
       cli="aws cloudtrail create-trail --name account-trail --s3-bucket-name BUCKET --is-multi-region-trail --enable-log-file-validation && aws cloudtrail start-logging --name account-trail", link=CT + "cloudtrail-create-and-update-a-trail.html")
def trail(p):
    wide = [t for t in trails(p) if t.get("IsMultiRegionTrail")]
    if not wide:
        yield bad(p.account, "No trail covers all regions.")
    elif not (on := [t for t in wide if logging_on(p, t)]):
        yield bad(p.account, f"The trail {wide[0]['Name']} is turned off.")
    elif not any(all_management(p, t) for t in on):
        yield bad(p.account, "No trail records both read and write management events.")
    else:
        yield good(p.account)


@check("trail-validation", "CloudTrail files are protected against tampering", "medium", A, scope="account", cis="4.2", aws="CloudTrail.4",
       why="Validation adds signed summaries, so you can prove that nobody changed or removed log files.",
       fix=["In CloudTrail, open the trail and edit its general details.", "Turn on log file validation."], cli="aws cloudtrail update-trail --name {name} --enable-log-file-validation", link=CT + "cloudtrail-log-file-validation-intro.html")
def trail_validation(p):
    for t in own_trails(p):
        yield good(t["TrailARN"], t["Name"]) if t.get("LogFileValidationEnabled") else bad(t["TrailARN"], "Log file validation is off.", t["Name"])


@check("trail-key", "CloudTrail files are encrypted with your own key", "medium", A, scope="account", cis="4.5", aws="CloudTrail.2",
       why="With your own KMS key, reading the logs needs permission for the bucket and for the key.",
       fix=["Create a KMS key whose policy lets CloudTrail encrypt with it.", "In CloudTrail, open the trail, edit it, and choose the key under log file SSE-KMS encryption."],
       cli="aws cloudtrail update-trail --name {name} --kms-key-id KEY_ID", link=CT + "encrypting-cloudtrail-log-files-with-aws-kms.html")
def trail_key(p):
    for t in own_trails(p):
        yield good(t["TrailARN"], t["Name"]) if t.get("KmsKeyId") else bad(t["TrailARN"], "The log files are not encrypted with a KMS key.", t["Name"])


@check("trail-logs", "CloudTrail also sends events to CloudWatch Logs", "low", A, scope="account", aws="CloudTrail.5",
       why="Alarms about suspicious activity are built on this log group.",
       fix=["In CloudTrail, open the trail and edit CloudWatch Logs.", "Turn it on, and let CloudTrail create the log group and role."], link=CT + "send-cloudtrail-events-to-cloudwatch-logs.html")
def trail_logs(p):
    for t in own_trails(p):
        yield good(t["TrailARN"], t["Name"]) if t.get("CloudWatchLogsLogGroupArn") else bad(t["TrailARN"], "Not connected to CloudWatch Logs.", t["Name"])


@check("trail-bucket-log", "The CloudTrail bucket logs who opens it", "low", A, scope="account", cis="4.4",
       why="Whoever wants to hide their traces goes for the log bucket. Its own access log shows them.",
       fix=["In S3, open the bucket that CloudTrail writes to, then Properties.", "Turn on Server access logging, with another bucket as the target."], link="https://docs.aws.amazon.com/AmazonS3/latest/userguide/enable-server-access-logging.html")
def trail_bucket(p):
    mine = {b["Name"]: b for b in p.buckets()}
    for name in {t["S3BucketName"] for t in own_trails(p)} & set(mine):
        b = mine[name]
        yield good(b["arn"], name) if p.get("s3", "get_bucket_logging", region=b["region"], Bucket=name).get("LoggingEnabled") else bad(b["arn"], "Server access logging is off for this log bucket.", name)


def records_objects(p, read_only: bool) -> bool:
    """Whether a trail for all regions records reading or writing the files in all buckets."""
    for t in trails(p):
        if not t.get("IsMultiRegionTrail") or not logging_on(p, t):
            continue
        got = selectors(p, t)
        for s in got.get("EventSelectors") or []:
            if s.get("ReadWriteType") in ("All", "ReadOnly" if read_only else "WriteOnly") and any(
                    r["Type"] == "AWS::S3::Object" and any(re.fullmatch(r"arn:aws[\w-]*:s3(:::)?", v) for v in r["Values"]) for r in s.get("DataResources") or []):
                return True
        for s in got.get("AdvancedEventSelectors") or []:
            f = fields(s)
            if f.get("resources.type") == ["AWS::S3::Object"] and not narrowing(s, "eventCategory", "resources.type", "readOnly") and f.get("readOnly") in (None, [], [str(read_only).lower()]):
                return True
    return False


for _id, _read, _n, _word in (("s3-write-events", False, "4.8", "Writing"), ("s3-read-events", True, "4.9", "Reading")):
    @check(_id, f"{_word} files in buckets is recorded", "low" if _read else "medium", A, scope="account", cis=_n,
           why="CloudTrail records changes to buckets, but not what happens to the files in them, unless you ask for it. These events cost extra, so look at the price for busy buckets first.",
           fix=["In CloudTrail, open the trail and edit Data events.", "Add S3 for all buckets, now and later, for " + ("reads." if _read else "writes.")], link=CT + "logging-data-events-with-cloudtrail.html")
    def s3_events(p, read=_read):
        yield good(p.account) if records_objects(p, read) else bad(p.account, f"No trail records {'reads' if read else 'writes'} of files in all buckets.")


@check("config", "AWS Config records changes to resources", "medium", A, cis="4.3", aws="Config.1",
       why="Config keeps the history of every resource, which shows when a setting became unsafe and what it was before. It is charged per recorded change.",
       fix=["Open AWS Config in this region and choose Get started.", "Record all resource types, and choose a bucket for the history."], link="https://docs.aws.amazon.com/config/latest/developerguide/getting-started.html")
def config(p):
    have = p.get("config", "describe_configuration_recorders")["ConfigurationRecorders"]
    on = {s["name"] for s in p.get("config", "describe_configuration_recorder_status")["ConfigurationRecordersStatus"] if s.get("recording")}
    whole = [r for r in have if r["name"] in on and ((r.get("recordingGroup") or {}).get("allSupported") or ((r.get("recordingGroup") or {}).get("recordingStrategy") or {}).get("useOnly") == "ALL_SUPPORTED_RESOURCE_TYPES")]
    yield good(p.region) if whole else bad(p.region, "The recorder does not cover all resource types." if on else "No recorder is running in this region.")


@check("guardduty", "GuardDuty watches for attacks", "high", A, aws="GuardDuty.1",
       why="GuardDuty reads the logs for signs of stolen keys, crypto mining and contact with known bad addresses. Attackers like regions that nobody uses, so turn it on in all of them.",
       fix=["Open GuardDuty in this region and choose Enable. The first 30 days are free.", "In an organisation, name a delegated administrator and turn it on for all accounts from there."],
       cli="aws guardduty create-detector --region {region} --enable", link="https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_settingup.html")
def guardduty(p):
    on = [d for d in p.all("guardduty", "list_detectors", "DetectorIds") if p.get("guardduty", "get_detector", DetectorId=d)["Status"] == "ENABLED"]
    yield good(p.region) if on else bad(p.region, "GuardDuty is off in this region.")


@check("security-hub", "Security Hub is on", "low", A, cis="5.16",
       why="Security Hub brings the findings of AWS's own security services together in one list. It is a paid service.",
       fix=["Open Security Hub in this region and turn it on.", "In an organisation, turn it on for all accounts from a delegated administrator."], cli="aws securityhub enable-security-hub --region {region}",
       link="https://docs.aws.amazon.com/securityhub/latest/userguide/securityhub-settingup.html")
def security_hub(p):
    try:
        p.get("securityhub", "describe_hub")
        yield good(p.region)
    except p.Failed as exc:
        if exc.code not in ("InvalidAccessException", "ResourceNotFoundException"):
            raise
        yield bad(p.region, "Security Hub is off in this region.")


@check("inspector", "Inspector looks for known vulnerabilities", "medium", A, aws="Inspector.1 Inspector.2",
       why="Inspector finds outdated packages on servers, in container images and in functions. It is a paid service. Only regions with running servers are checked.",
       fix=["Open Amazon Inspector in this region and choose Activate.", "Servers need the Systems Manager agent, or agentless scanning turned on."], cli="aws inspector2 enable --region {region} --resource-types EC2 ECR LAMBDA",
       link="https://docs.aws.amazon.com/inspector/latest/user/getting_started.html")
def inspector(p):
    if not p.instances():
        return
    got = p.get("inspector2", "batch_get_account_status", accountIds=[p.account])["accounts"]
    yield good(p.region) if any(a["resourceState"]["ec2"]["status"] == "ENABLED" for a in got) else bad(p.region, "Inspector does not scan the servers in this region.")


# ---- alarms -------------------------------------------------------------------
def watched(p, words: list[str]) -> str:
    """Whether an alarm that tells somebody goes off for these events. Returns what is missing, or an empty text."""
    connected = False
    for t in own_trails(p):
        arn = t.get("CloudWatchLogsLogGroupArn")
        if not arn or not t.get("IsMultiRegionTrail") or not logging_on(p, t):
            continue
        connected = True
        region, group = arn.split(":")[3], arn.split(":")[6]
        for f in p.all("logs", "describe_metric_filters", "metricFilters", region=region, logGroupName=group):
            if not all(re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", f.get("filterPattern") or "") for w in words):
                continue
            for m in f["metricTransformations"]:
                if any(a.get("AlarmActions") and a.get("ActionsEnabled", True) for a in p.all("cloudwatch", "describe_alarms", "MetricAlarms", region=region)
                       if any(x == (m["metricNamespace"], m["metricName"]) for x in [(a.get("Namespace"), a.get("MetricName"))] + [
                           ((q.get("MetricStat") or {}).get("Metric", {}).get("Namespace"), (q.get("MetricStat") or {}).get("Metric", {}).get("MetricName")) for q in a.get("Metrics") or []])):
                    return ""
            return "The events are counted, but no alarm tells anybody."
    return "No metric filter looks for these events." if connected else "No trail for all regions sends events to CloudWatch Logs."


ALARMS = [
    ("api-refused", "5.1", "Refused API calls", "low", "Many refused calls are often somebody trying out what a stolen key can do.", '{ ($.errorCode = "*UnauthorizedOperation") || ($.errorCode = "AccessDenied*") }'),
    ("console-no-mfa", "5.2", "Console sign-ins without a second factor", "medium", "A sign-in without a second factor may be a stolen password.",
     '{ ($.eventName = "ConsoleLogin") && ($.additionalEventData.MFAUsed != "Yes") && ($.userIdentity.type = "IAMUser") && ($.responseElements.ConsoleLogin = "Success") }'),
    ("root-used", "5.3", "Use of the root user", "medium", "The root user should almost never be used, so each time deserves a look.", '{ $.userIdentity.type = "Root" && $.userIdentity.invokedBy NOT EXISTS && $.eventType != "AwsServiceEvent" }'),
    ("iam-changes", "5.4", "Changes to permissions", "medium", "Attackers give themselves more permissions to stay in.",
     "DeleteGroupPolicy DeleteRolePolicy DeleteUserPolicy PutGroupPolicy PutRolePolicy PutUserPolicy CreatePolicy DeletePolicy CreatePolicyVersion DeletePolicyVersion AttachRolePolicy DetachRolePolicy AttachUserPolicy DetachUserPolicy AttachGroupPolicy DetachGroupPolicy"),
    ("trail-changes", "5.5", "Changes to CloudTrail", "medium", "Turning off the log is one of the first things an attacker does.", "CreateTrail UpdateTrail DeleteTrail StartLogging StopLogging"),
    ("failed-sign-ins", "5.6", "Failed console sign-ins", "low", "Many failures in a row are somebody guessing passwords.", '{ ($.eventName = "ConsoleLogin") && ($.errorMessage = "Failed authentication") }'),
    ("key-deletion", "5.7", "Turning off or deleting encryption keys", "medium", "Data encrypted with a deleted key is lost.", "DisableKey ScheduleKeyDeletion"),
    ("bucket-policy-changes", "5.8", "Changes to bucket policies", "medium", "One wrong change can make a bucket public.",
     "PutBucketAcl PutBucketPolicy PutBucketCors PutBucketLifecycle PutBucketReplication DeleteBucketPolicy DeleteBucketCors DeleteBucketLifecycle DeleteBucketReplication"),
    ("config-changes", "5.9", "Changes to AWS Config", "low", "Without the recorder, later changes leave no trace.", "StopConfigurationRecorder DeleteDeliveryChannel PutDeliveryChannel PutConfigurationRecorder"),
    ("security-group-changes", "5.10", "Changes to security groups", "low", "A new rule can open a server to the internet.",
     "AuthorizeSecurityGroupIngress AuthorizeSecurityGroupEgress RevokeSecurityGroupIngress RevokeSecurityGroupEgress CreateSecurityGroup DeleteSecurityGroup"),
    ("nacl-changes", "5.11", "Changes to network access lists", "low", "A changed list can open a whole subnet.", "CreateNetworkAcl CreateNetworkAclEntry DeleteNetworkAcl DeleteNetworkAclEntry ReplaceNetworkAclEntry ReplaceNetworkAclAssociation"),
    ("gateway-changes", "5.12", "Changes to network gateways", "low", "A new gateway can give a private network a way to the internet.",
     "CreateCustomerGateway DeleteCustomerGateway AttachInternetGateway CreateInternetGateway DeleteInternetGateway DetachInternetGateway"),
    ("route-changes", "5.13", "Changes to route tables", "low", "A changed route can send traffic past your firewall.", "CreateRoute CreateRouteTable ReplaceRoute ReplaceRouteTableAssociation DeleteRouteTable DeleteRoute DisassociateRouteTable"),
    ("vpc-changes", "5.14", "Changes to networks", "low", "A new peering connection can join networks that should be apart.",
     "CreateVpc DeleteVpc ModifyVpcAttribute AcceptVpcPeeringConnection CreateVpcPeeringConnection DeleteVpcPeeringConnection RejectVpcPeeringConnection"),
    ("organization-changes", "5.15", "Changes to the organisation", "low", "Moving an account or detaching a policy can lift the limits that protect it.",
     "AcceptHandshake AttachPolicy CreateAccount CreateOrganizationalUnit CreatePolicy DeclineHandshake DeleteOrganization DeleteOrganizationalUnit DeletePolicy DetachPolicy DisablePolicyType EnablePolicyType InviteAccountToOrganization LeaveOrganization MoveAccount RemoveAccountFromOrganization UpdatePolicy UpdateOrganizationalUnit"),
]
WORDS = {"api-refused": ["errorCode", "UnauthorizedOperation", "AccessDenied"], "console-no-mfa": ["ConsoleLogin", "MFAUsed"], "root-used": ["userIdentity.type", "Root"], "failed-sign-ins": ["ConsoleLogin", "Failed authentication"]}

for _id, _cis, _what, _sev, _why, _events in ALARMS:
    _words = WORDS.get(_id) or _events.split()
    _pattern = _events if _events.startswith("{") else "{ " + " || ".join(f"($.eventName = {e})" for e in _events.split()) + " }"

    @check("alarm-" + _id, f"{_what} set off an alarm", _sev, B, scope="account", cis=_cis,
           why=_why + " If another system already watches your CloudTrail events, accept this finding and name that system.",
           fix=["Make sure a trail for all regions sends its events to CloudWatch Logs.", "On that log group, create a metric filter with the pattern below.", "Create an alarm on the metric that goes off at 1 in 5 minutes, and sends an SNS message to your team."],
           cli=f"aws logs put-metric-filter --log-group-name LOG_GROUP --filter-name {_id} --metric-transformations metricName={_id},metricNamespace=Security,metricValue=1 --filter-pattern '{_pattern}'\n"
               f"aws cloudwatch put-metric-alarm --alarm-name {_id} --namespace Security --metric-name {_id} --statistic Sum --period 300 --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold --evaluation-periods 1 --treat-missing-data notBreaching --alarm-actions TOPIC_ARN"
           .replace("{ (", "{{ (").replace("{ $", "{{ $").replace(" }'", " }}'"),
           link="https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudwatch-alarms-for-cloudtrail.html")
    def alarm(p, words=_words):
        if not own_trails(p) and trails(p):
            return  # the organisation's trail is watched where it belongs, in the management account
        missing = watched(p, words)
        yield bad(p.account, missing) if missing else good(p.account)
