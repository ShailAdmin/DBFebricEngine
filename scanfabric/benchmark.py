"""The controls of the CIS Amazon Web Services Foundations Benchmark 7.1.0, by number.

The short names are ours and only say what a control is about. Do not paste the benchmark's own text here: CIS allows
commercial use only to members. For the same reason customers see this page only after the operator turned it on."""

from __future__ import annotations

NAME, VERSION = "CIS AWS Foundations Benchmark", "7.1.0"
SECTIONS = {"2": "Identity and access", "3": "Storage", "4": "Logging", "5": "Monitoring", "6": "Networking", "7": "Machine learning"}
# number, level, our short name, and for the ones to check by hand: how
CONTROLS: list[tuple[str, int, str, str]] = [
    ("2.1.1", 2, "Central management of member accounts' root users", ""),
    ("2.1.2", 2, "Organisation-wide limits on permissions", "Read your service control policies. Check that they contain the limits your company decided on, and that every account is covered."),
    ("2.1.3", 2, "Management account kept free of workloads", "In the management account, look for servers, databases, functions and buckets that belong to an application. Move them to a member account."),
    ("2.1.4", 2, "Organisational units by environment and sensitivity", "In AWS Organizations, check that production, test and shared services are in separate units."),
    ("2.1.5", 2, "Organisation policies managed from a delegated account", ""),
    ("2.1.6", 2, "Integrated services managed from delegated accounts", "For each service that runs for the whole organisation, check that a security account is its delegated administrator."),
    ("2.2", 1, "Contact details of the account", "In the account menu, open Account. Check that the address, phone number and mailbox reach people who still work for you."),
    ("2.3", 1, "Security contact", ""), ("2.4", 1, "No access keys for root", ""), ("2.5", 1, "Second factor for root", ""), ("2.6", 2, "Hardware second factor for root", ""),
    ("2.7", 1, "Root not used for daily work", ""), ("2.8", 1, "Password length", ""), ("2.9", 1, "Password reuse", ""), ("2.10", 1, "Second factor for console users", ""),
    ("2.11", 1, "Unused credentials", ""), ("2.12", 1, "Age of access keys", ""), ("2.13", 1, "Permissions through groups", ""), ("2.14", 1, "No full administrator policies", ""),
    ("2.15", 1, "Role for AWS Support", ""), ("2.16", 2, "Roles for servers", ""), ("2.17", 1, "Expired certificates", ""), ("2.18", 1, "Access Analyzer in every region", ""),
    ("2.19", 2, "Users managed in one place", "Check that people sign in through IAM Identity Center or your own directory, and that the IAM users that are left belong to programs."),
    ("2.20", 1, "CloudShell access", ""),
    ("2.21", 1, "No resource policies open to everybody", "Buckets, queues, topics, functions, keys, secrets and image repositories are checked here. Look at other resources with policies by hand, such as event buses, backup vaults and file systems."),
    ("3.1.1", 2, "Buckets refuse plain HTTP", ""), ("3.1.2", 2, "MFA delete for buckets", ""),
    ("3.1.3", 2, "Data in buckets found and classified", "Read the Macie results and decide for each bucket with personal data who may see it."),
    ("3.1.4", 1, "Block Public Access", ""),
    ("3.1.5", 2, "Bucket encryption with a suitable key", "All new files are encrypted by S3. For buckets with sensitive data, check whether they should use a KMS key of your own, and who may use that key."),
    ("3.2.1", 1, "Database encryption", ""), ("3.2.2", 1, "Automatic minor database upgrades", ""), ("3.2.3", 1, "No public databases", ""), ("3.2.4", 1, "Databases in several zones", ""),
    ("3.2.5", 2, "Deletion protection for databases", ""), ("3.3.1", 1, "Encryption of shared file systems", ""),
    ("4.1", 1, "CloudTrail in all regions", ""), ("4.2", 2, "CloudTrail file validation", ""), ("4.3", 2, "AWS Config in all regions", ""), ("4.4", 1, "Access log for the CloudTrail bucket", ""),
    ("4.5", 2, "CloudTrail encryption with a KMS key", ""), ("4.6", 2, "Rotation of KMS keys", ""), ("4.7", 2, "Flow logs in all networks", ""), ("4.8", 2, "Records of writes to files in buckets", ""),
    ("4.9", 2, "Records of reads of files in buckets", ""),
    ("4.10", 1, "Access logs of web front ends", "Load balancers, CloudFront and API Gateway are checked here. Look at App Runner, Amplify and other public services by hand."),
    ("5.1", 2, "Alarm: refused API calls", ""), ("5.2", 1, "Alarm: sign-in without second factor", ""), ("5.3", 1, "Alarm: use of root", ""), ("5.4", 1, "Alarm: permission changes", ""),
    ("5.5", 1, "Alarm: CloudTrail changes", ""), ("5.6", 2, "Alarm: failed sign-ins", ""), ("5.7", 2, "Alarm: key deletion", ""), ("5.8", 1, "Alarm: bucket policy changes", ""),
    ("5.9", 2, "Alarm: AWS Config changes", ""), ("5.10", 2, "Alarm: security group changes", ""), ("5.11", 2, "Alarm: access list changes", ""), ("5.12", 1, "Alarm: gateway changes", ""),
    ("5.13", 1, "Alarm: route changes", ""), ("5.14", 1, "Alarm: network changes", ""), ("5.15", 1, "Alarm: organisation changes", ""), ("5.16", 2, "Security Hub", ""),
    ("6.1.1", 1, "Disk encryption by default", ""), ("6.1.2", 1, "Windows file sharing closed to the internet", ""), ("6.2", 1, "Access lists and remote administration", ""),
    ("6.3", 1, "Remote administration closed (IPv4)", ""), ("6.4", 1, "Remote administration closed (IPv6)", ""), ("6.5", 2, "Default security groups closed", ""),
    ("6.6", 2, "Routes over peering connections", "For each peering connection, check that the route tables on both sides only reach the subnets that need it."),
    ("6.7", 1, "IMDSv2 only", ""),
    ("6.8", 2, "Private endpoints for AWS services", "For networks with sensitive workloads, check that S3, DynamoDB, Systems Manager and other services in use are reached through VPC endpoints."),
    ("7.1.1", 1, "Least privilege for calling models", "Check that roles which call models name the models they may use, instead of bedrock:* or every resource."),
    ("7.1.2", 1, "Calling and managing models kept apart", "Check that no role can both call models and change models, guardrails or logging."),
    ("7.1.3", 1, "Least privilege for agents", "Check that the role of each Bedrock agent only reaches the models, functions and data it needs."),
    ("7.1.4", 2, "List of approved models", "Check that a service control policy denies calls to models that are not on your list."),
    ("7.1.5", 2, "Trust policies of Bedrock roles", ""), ("7.1.6", 1, "Age of Bedrock API keys", ""),
    ("7.2.1", 1, "Guardrail on every call", "Check in the code, or in a policy with bedrock:GuardrailIdentifier, that every call names a guardrail."),
    ("7.2.2", 1, "Watching for calls without a guardrail", "Search the invocation logs for calls without a guardrail, and set an alarm for them."),
    ("7.2.3", 2, "Guardrails outside the agent's own reasoning", "Check that an agent cannot decide by itself to skip the guardrail."),
    ("7.2.4", 1, "Filters for content and prompt attacks", ""),
    ("7.2.5", 2, "Filters for personal data", "For applications that handle personal data, check that the guardrail masks or blocks it."),
    ("7.2.6", 2, "Grounding checks", "For applications that answer from your documents, check that the guardrail tests answers against the source."),
    ("7.3.1", 2, "Encryption of Bedrock resources", "Check that agents, knowledge bases and custom models with sensitive data use a KMS key of your own."),
    ("7.3.2", 2, "How long Bedrock keeps data", "Check the data retention settings of the account against how sensitive your prompts are."),
    ("7.4.1", 2, "Records of Bedrock data events", ""), ("7.4.2", 2, "Logs of model calls", ""),
    ("7.4.3", 2, "Protection of those logs", "Check who can read the bucket or log group with model calls, how long it is kept, and that it is encrypted."),
    ("7.4.4", 1, "Logs of knowledge base ingestion", ""),
    ("7.5.1", 2, "Private endpoints for Bedrock", "Check that every network that calls models has its own endpoint, with a policy that names roles and actions."),
    ("7.5.2", 2, "Bedrock jobs in a private network", "For each customisation and import job, check that it ran in a VPC, in subnets without a route to the internet."),
    ("7.5.3", 2, "Private vector stores", "For each knowledge base, check that its vector store cannot be reached from the internet."),
    ("7.5.4", 2, "Isolated Marketplace model endpoints", "For each Marketplace model endpoint, check that the SageMaker model has network isolation and a VPC."),
]
HOW = {n: how for n, _, _, how in CONTROLS}


def score(controls: list[dict]) -> dict | None:
    """The share of controls that are met, of those that could be decided. The rest need a person, or could not be read."""
    met, failed = (sum(c["state"] == s for c in controls) for s in ("met", "failed"))
    return {"score": round(100 * met / (met + failed)), "met": met, "failed": failed, "undecided": len(controls) - met - failed} if met + failed else None
