"""AWS: servers, disks, functions and containers."""

from __future__ import annotations

import re

from . import bad, check, good
from .policy import public

A, C = "Servers", "Functions and containers"
EC2 = "https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/"
EBS = "https://docs.aws.amazon.com/ebs/latest/userguide/"
# From the AWS Lambda documentation, December 2026. Everything in the supported table is newer than these.
OLD_RUNTIMES = {"nodejs", "nodejs4.3", "nodejs4.3-edge", "nodejs6.10", "nodejs8.10", "nodejs10.x", "nodejs12.x", "nodejs14.x", "nodejs16.x", "nodejs18.x", "nodejs20.x", "python2.7", "python3.6", "python3.7", "python3.8",
                "python3.9", "python3.10", "java8", "dotnetcore1.0", "dotnetcore2.0", "dotnetcore2.1", "dotnetcore3.1", "dotnet5.0", "dotnet6", "dotnet7", "dotnet8", "dotnet9", "go1.x", "ruby2.5", "ruby2.7", "ruby3.2", "provided", "provided.al2"}
SECRET = re.compile(r"(secret|passw(or)?d|passwd|private_?key|api_?key|access_?key|auth_?token)", re.I)


def label(i: dict) -> str:
    return next((t["Value"] for t in i.get("Tags") or [] if t["Key"] == "Name" and t["Value"]), i.get("InstanceId") or i.get("VolumeId") or "")


@check("ec2-imdsv2", "Servers only hand out their role to IMDSv2 requests", "high", A, cis="6.7", aws="EC2.8",
       why="With the old version of the metadata service, a flaw in a website can be enough to steal the keys of the server's role. The Capital One breach of 2019 worked this way.",
       fix=["Update the AWS SDKs and tools on the server.", "Watch the CloudWatch metric MetadataNoToken until it stays at zero.", "Then require IMDSv2 for the server, and for the account's new servers."],
       cli="aws ec2 modify-instance-metadata-options --region {region} --instance-id {resource} --http-tokens required --http-endpoint enabled", link=EC2 + "configuring-instance-metadata-service.html")
def imds(p):
    for i in p.instances():
        o = i.get("MetadataOptions") or {}
        yield good(i["InstanceId"], label(i)) if o.get("HttpTokens") == "required" or o.get("HttpEndpoint") == "disabled" else bad(i["InstanceId"], "The old version of the metadata service still answers.", label(i))


@check("ec2-role", "Servers get their AWS access from a role", "low", A, cis="2.16",
       why="Without a role, programs on the server need access keys in a file, which end up in backups and images. A server that never calls AWS does not need one, so accept the finding for those.",
       fix=["Create an IAM role for EC2 with only what the server needs.", "In EC2, choose the server, then Actions, Security and Modify IAM role.", "Remove the access keys from the server and delete them."],
       cli="aws ec2 associate-iam-instance-profile --region {region} --instance-id {resource} --iam-instance-profile Name=PROFILE", link=EC2 + "iam-roles-for-amazon-ec2.html")
def ec2_role(p):
    for i in p.instances():
        yield good(i["InstanceId"], label(i)) if i.get("IamInstanceProfile") else bad(i["InstanceId"], "The server has no role.", label(i))


@check("ec2-public-ip", "Servers have no public address", "medium", A, aws="EC2.9",
       why="A server with a public address is one security group mistake away from the internet.",
       fix=["Put a load balancer or CloudFront in front of the server, and move it to a private subnet.", "Use Session Manager for access, and a NAT gateway for updates.", "If it has to be public, accept the finding and write down why."], link=EC2 + "using-instance-addressing.html")
def ec2_public(p):
    for i in p.instances():
        yield bad(i["InstanceId"], f"Public address {i['PublicIpAddress']}.", label(i)) if i.get("PublicIpAddress") else good(i["InstanceId"], label(i))


@check("ec2-managed", "Servers are managed by Systems Manager", "medium", A, aws="SSM.1",
       why="Systems Manager installs patches, shows what is on the server, and replaces open SSH ports.",
       fix=["Give the server's role the policy AmazonSSMManagedInstanceCore.", "Make sure the agent runs. Amazon Linux and Ubuntu images from AWS come with it.", "The server needs a way out to the Systems Manager endpoints."],
       link="https://docs.aws.amazon.com/systems-manager/latest/userguide/managed-instances-default-host-management.html")
def ec2_managed(p):
    mine = p.instances()
    known = {x["InstanceId"] for x in p.all("ssm", "describe_instance_information", "InstanceInformationList")} if mine else set()
    for i in mine:
        yield good(i["InstanceId"], label(i)) if i["InstanceId"] in known else bad(i["InstanceId"], "Systems Manager does not know this server.", label(i))


@check("ebs-default", "New disks are encrypted by default", "medium", A, cis="6.1.1", aws="EC2.7",
       why="With this setting, nobody can forget to encrypt a new disk. It costs nothing and needs no change to servers.",
       fix=["In EC2, open the dashboard of this region, then Data protection and security under Account attributes.", "Turn on Always encrypt new EBS volumes."], cli="aws ec2 enable-ebs-encryption-by-default --region {region}", link=EBS + "encryption-by-default.html")
def ebs_default(p):
    yield good(p.region) if p.get("ec2", "get_ebs_encryption_by_default")["EbsEncryptionByDefault"] else bad(p.region, "New disks in this region are not encrypted by default.")


@check("ebs-encryption", "Disks are encrypted", "medium", A, aws="EC2.3",
       why="Encryption protects the disk, its snapshots and everything restored from them.",
       fix=["Take a snapshot of the disk, and copy it with encryption turned on.", "Create a disk from the copy.", "Stop the server, swap the disks, and start it again."],
       cli="aws ec2 create-snapshot --region {region} --volume-id {resource}\naws ec2 copy-snapshot --region {region} --source-region {region} --source-snapshot-id SNAPSHOT --encrypted", link=EBS + "ebs-encryption.html")
def ebs(p):
    for v in p.all("ec2", "describe_volumes", "Volumes"):
        if v.get("Attachments"):
            yield good(v["VolumeId"], label(v)) if v["Encrypted"] else bad(v["VolumeId"], f"Not encrypted. Attached to {v['Attachments'][0].get('InstanceId')}.", label(v))


@check("ebs-public-snapshot", "No disk snapshot is public", "critical", A, aws="EC2.1",
       why="Anybody with an AWS account can copy a public snapshot and read the whole disk. People search for them.",
       fix=["In EC2, open Snapshots and the snapshot, then Modify permissions.", "Choose Private.", "Treat the passwords and keys on that disk as leaked, and change them."],
       cli="aws ec2 modify-snapshot-attribute --region {region} --snapshot-id {resource} --attribute createVolumePermission --operation-type remove --group-names all", link=EBS + "ebs-modifying-snapshot-permissions.html")
def ebs_snapshots(p):
    found = p.all("ec2", "describe_snapshots", "Snapshots", OwnerIds=["self"], RestorableByUserIds=["all"])
    for s in found:
        yield bad(s["SnapshotId"], f"Every AWS account can copy this snapshot. {s.get('Description') or ''}".strip())
    if not found:
        yield good(p.region)


@check("ebs-block-public", "Sharing disk snapshots with everybody is blocked", "low", A, aws="EC2.182",
       why="With this setting, nobody can make a snapshot public by mistake.",
       fix=["In EC2, open the dashboard of this region, then Data protection and security under Account attributes.", "Turn on Block public access for EBS snapshots."], cli="aws ec2 enable-snapshot-block-public-access --region {region} --state block-all-sharing", link=EBS + "block-public-access-snapshots.html")
def ebs_block(p):
    state = p.get("ec2", "get_snapshot_block_public_access_state")["State"]
    yield bad(p.region, "Snapshots in this region can be made public.") if state == "unblocked" else good(p.region)


# ---- functions --------------------------------------------------------------------
def functions(p) -> list[dict]:
    return p.all("lambda", "list_functions", "Functions")


@check("lambda-public", "No function can be called by everybody", "critical", C, cis="2.21~", aws="Lambda.1",
       why="Anybody could run the function, at your cost and with its permissions.",
       fix=["In Lambda, open the function, then Configuration and Permissions.", "Remove the statement that names everybody, or add a condition on the source account.", "If it is a public web address by design, accept the finding."],
       cli="aws lambda get-policy --region {region} --function-name {name}", link="https://docs.aws.amazon.com/lambda/latest/dg/access-control-resource-based.html")
def lambda_public(p):
    for f in functions(p):
        try:
            doc = p.get("lambda", "get_policy", FunctionName=f["FunctionName"])["Policy"]
        except p.Failed as exc:
            if exc.code != "ResourceNotFoundException":
                raise
            doc = "{}"
        yield bad(f["FunctionArn"], "Its policy lets everybody call it.", f["FunctionName"]) if public(doc) else good(f["FunctionArn"], f["FunctionName"])


@check("lambda-runtime", "Functions use a supported language version", "medium", C, aws="Lambda.2",
       why="Old versions of Python, Node.js and others get no more security fixes, and AWS stops you from changing functions that use them.",
       fix=["Test the function with a newer version of the language.", "In Lambda, open the function, then Code and Runtime settings, and choose it."], link="https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html")
def lambda_runtime(p):
    for f in functions(p):
        if f.get("Runtime"):
            yield bad(f["FunctionArn"], f"Uses {f['Runtime']}.", f["FunctionName"]) if f["Runtime"] in OLD_RUNTIMES else good(f["FunctionArn"], f["FunctionName"])


@check("lambda-secrets", "Functions keep no passwords in their settings", "high", C,
       why="Everybody who may look at the function can read its environment variables. This check only looks at the names of the variables, never at their values.",
       fix=["Put the value into Secrets Manager or a Parameter Store SecureString.", "Let the function read it from there, and remove the variable.", "Change the password, because others may have seen it."], link="https://docs.aws.amazon.com/lambda/latest/dg/configuration-envvars-encryption.html")
def lambda_secrets(p):
    for f in functions(p):
        names = [n for n in ((f.get("Environment") or {}).get("Variables") or {}) if SECRET.search(n) and not re.search(r"(_arn|_name|_id|_path|_url)$", n, re.I)]
        yield bad(f["FunctionArn"], f"Look like secrets: {', '.join(names[:5])}.", f["FunctionName"]) if names else good(f["FunctionArn"], f["FunctionName"])


# ---- containers -------------------------------------------------------------------
@check("ecr-scan", "Container images are scanned for vulnerabilities", "medium", C, aws="ECR.1",
       why="Images bring along old packages with known flaws. A scan lists them each time an image is pushed.",
       fix=["In ECR, open Private registry, then Settings and Scanning.", "Turn on basic scan on push, or enhanced scanning with Inspector."], cli="aws ecr put-image-scanning-configuration --region {region} --repository-name {name} --image-scanning-configuration scanOnPush=true",
       link="https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-scanning.html")
def ecr_scan(p):
    repos = p.all("ecr", "describe_repositories", "repositories")
    whole = bool(repos) and bool(p.get("ecr", "get_registry_scanning_configuration")["scanningConfiguration"].get("rules"))
    for r in repos:
        yield good(r["repositoryArn"], r["repositoryName"]) if whole or r["imageScanningConfiguration"].get("scanOnPush") else bad(r["repositoryArn"], "Images are not scanned when they are pushed.", r["repositoryName"])


@check("ecr-public", "No image repository is open to everybody", "high", C, cis="2.21~",
       why="Images often contain source code, and sometimes keys.",
       fix=["In ECR, open the repository, then Permissions.", "Name the accounts that need the images."], cli="aws ecr get-repository-policy --region {region} --repository-name {name}", link="https://docs.aws.amazon.com/AmazonECR/latest/userguide/repository-policies.html")
def ecr_public(p):
    for r in p.all("ecr", "describe_repositories", "repositories"):
        try:
            doc = p.get("ecr", "get_repository_policy", repositoryName=r["repositoryName"])["policyText"]
        except p.Failed as exc:
            if exc.code != "RepositoryPolicyNotFoundException":
                raise
            doc = "{}"
        yield bad(r["repositoryArn"], "Its policy lets every AWS account in.", r["repositoryName"]) if public(doc) else good(r["repositoryArn"], r["repositoryName"])


def tasks(p) -> list[dict]:
    """The newest task definition of each family that is still active."""
    return [p.get("ecs", "describe_task_definition", taskDefinition=f)["taskDefinition"] for f in p.all("ecs", "list_task_definition_families", "families", status="ACTIVE")]


@check("ecs-privileged", "Containers do not run with full rights on the host", "high", C, aws="ECS.4",
       why="A privileged container that is taken over gives the attacker the whole machine.",
       fix=["Make a new revision of the task definition without privileged.", "If the container needs one special right, add only that one under Linux parameters.", "Update the service to the new revision."], link="https://docs.aws.amazon.com/AmazonECS/latest/developerguide/security-tasks-containers.html")
def ecs_privileged(p):
    for t in tasks(p):
        hit = [c["name"] for c in t["containerDefinitions"] if c.get("privileged")]
        yield bad(t["taskDefinitionArn"], f"Privileged: {', '.join(hit)}.", t["family"]) if hit else good(t["taskDefinitionArn"], t["family"])


@check("ecs-secrets", "Containers keep no passwords in their settings", "high", C, aws="ECS.8",
       why="Everybody who may look at the task definition can read its variables, also in all old revisions. This check only looks at the names of the variables, never at their values.",
       fix=["Put the value into Secrets Manager or Parameter Store.", "In a new revision, move the variable from environment to secrets, with the address of the stored value.", "Change the password, because others may have seen it."],
       link="https://docs.aws.amazon.com/AmazonECS/latest/developerguide/specifying-sensitive-data.html")
def ecs_secrets(p):
    for t in tasks(p):
        names = [e["name"] for c in t["containerDefinitions"] for e in c.get("environment") or [] if SECRET.search(e["name"]) and not re.search(r"(_arn|_name|_id|_path|_url|_file)$", e["name"], re.I)]
        yield bad(t["taskDefinitionArn"], f"Look like secrets: {', '.join(names[:5])}.", t["family"]) if names else good(t["taskDefinitionArn"], t["family"])


def eks(p) -> list[dict]:
    return [p.get("eks", "describe_cluster", name=n)["cluster"] for n in p.all("eks", "list_clusters", "clusters")]


@check("eks-public", "Kubernetes control planes are not open to the internet", "high", C, aws="EKS.1",
       why="An open endpoint can be attacked with stolen tokens and new Kubernetes flaws from anywhere.",
       fix=["In EKS, open the cluster, then Networking and Manage endpoint access.", "Choose Private, or limit the public endpoint to your own addresses."],
       cli="aws eks update-cluster-config --region {region} --name {name} --resources-vpc-config endpointPublicAccess=false,endpointPrivateAccess=true", link="https://docs.aws.amazon.com/eks/latest/userguide/cluster-endpoint.html")
def eks_public(p):
    for c in eks(p):
        v = c["resourcesVpcConfig"]
        yield bad(c["arn"], "Everybody can reach the cluster's endpoint.", c["name"]) if v.get("endpointPublicAccess") and "0.0.0.0/0" in (v.get("publicAccessCidrs") or ["0.0.0.0/0"]) else good(c["arn"], c["name"])


@check("eks-audit", "Kubernetes keeps an audit log", "medium", C, aws="EKS.8",
       why="The audit log shows who did what in the cluster.",
       fix=["In EKS, open the cluster, then Observability and Manage logging.", "Turn on at least Audit and Authenticator."],
       cli="aws eks update-cluster-config --region {region} --name {name} --logging '{{\"clusterLogging\":[{{\"types\":[\"audit\",\"authenticator\"],\"enabled\":true}}]}}'", link="https://docs.aws.amazon.com/eks/latest/userguide/control-plane-logs.html")
def eks_audit(p):
    for c in eks(p):
        on = {t for x in (c.get("logging") or {}).get("clusterLogging") or [] if x.get("enabled") for t in x.get("types") or []}
        yield good(c["arn"], c["name"]) if "audit" in on else bad(c["arn"], "The audit log is off.", c["name"])
