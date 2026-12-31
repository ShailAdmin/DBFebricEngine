"""AWS: networks, firewalls and what faces the internet."""

from __future__ import annotations

from . import bad, check, good

A, W = "Network", "Websites and load balancers"
VPC = "https://docs.aws.amazon.com/vpc/latest/userguide/"
ELB = "https://docs.aws.amazon.com/elasticloadbalancing/latest/application/"
CF = "https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/"
RISKY = {20: "FTP", 21: "FTP", 23: "Telnet", 135: "RPC", 1433: "SQL Server", 1434: "SQL Server", 1521: "Oracle", 2375: "Docker", 2379: "etcd", 3306: "MySQL", 5432: "PostgreSQL", 5601: "Kibana", 5900: "VNC",
         5985: "WinRM", 6379: "Redis", 6443: "Kubernetes", 9042: "Cassandra", 9200: "Elasticsearch", 9300: "Elasticsearch", 11211: "Memcached", 27017: "MongoDB", 50000: "Db2"}


def groups(p) -> list[dict]:
    return p.all("ec2", "describe_security_groups", "SecurityGroups")


def title(g: dict) -> str:
    return f"{g['GroupName']} ({g['GroupId']})"


def opened(g: dict, ports, v4: bool = True, v6: bool = True) -> list[int]:
    """Which of these TCP ports a security group opens to the whole internet."""
    out = set()
    for r in g["IpPermissions"]:
        wide = v4 and any(x["CidrIp"] == "0.0.0.0/0" for x in r.get("IpRanges") or []) or v6 and any(x["CidrIpv6"] == "::/0" for x in r.get("Ipv6Ranges") or [])
        if wide and r["IpProtocol"] in ("-1", "tcp", "6"):
            low, high = (0, 65535) if r["IpProtocol"] == "-1" or r.get("FromPort", -1) < 0 else (r["FromPort"], r["ToPort"])
            out |= {n for n in ports if low <= n <= high}
    return sorted(out)


CLOSE = ("aws ec2 describe-security-group-rules --region {region} --filters Name=group-id,Values={name}\n"
         "aws ec2 revoke-security-group-ingress --region {region} --group-id {name} --security-group-rule-ids RULE_ID")

for _id, _cis, _word, _four in (("sg-admin-ipv4", "6.3", "the internet (IPv4)", True), ("sg-admin-ipv6", "6.4", "the internet (IPv6)", False)):
    @check(_id, f"Remote access to servers is closed to {_word}", "high", A, cis=_cis, aws="EC2.19",
           why="SSH (22) and Remote Desktop (3389) that are open to everybody get attacked all day with password guesses and new exploits.",
           fix=["Use Systems Manager Session Manager to reach servers. It needs no open port.", "If you need the port, change the rule's source from everybody to your office or VPN address.", "Delete the open rule."],
           cli=CLOSE, link=VPC + "security-group-rules.html")
    def sg_admin(p, four=_four):
        for g in groups(p):
            hit = opened(g, (22, 3389), four, not four)
            yield bad(g["GroupId"], f"Port {' and '.join(map(str, hit))} {'is' if len(hit) == 1 else 'are'} open to everybody. Group: {title(g)}", g["GroupId"]) if hit else good(g["GroupId"])


@check("sg-cifs", "Windows file sharing is closed to the internet", "high", A, cis="6.1.2", aws="EC2.19",
       why="Port 445 is how ransomware such as WannaCry spread from machine to machine.",
       fix=["Reach shared files through a VPN instead.", "Delete the rule that opens port 445 to everybody."], cli=CLOSE, link=VPC + "security-group-rules.html")
def sg_cifs(p):
    for g in groups(p):
        yield bad(g["GroupId"], f"Port 445 is open to everybody. Group: {title(g)}") if opened(g, (445,)) else good(g["GroupId"])


@check("sg-risky", "Databases and management ports are closed to the internet", "high", A, aws="EC2.19",
       why="Databases, caches and management tools are not built to face the internet. Many leaks started with one that was open.",
       fix=["Find out which application uses the port.", "Change the rule's source to the security group of that application.", "Delete the open rule."], cli=CLOSE, link=VPC + "security-group-rules.html")
def sg_risky(p):
    for g in groups(p):
        hit = opened(g, RISKY)
        yield bad(g["GroupId"], f"Open to everybody: {', '.join(f'{n} ({RISKY[n]})' for n in hit[:6])}{' and more' if len(hit) > 6 else ''}. Group: {title(g)}") if hit else good(g["GroupId"])


@check("sg-default", "The default security group lets nothing through", "medium", A, cis="6.5", aws="EC2.2",
       why="Resources get the default group when nobody chooses one. If it is empty, a forgotten choice is safe.",
       fix=["Give the resources that use the default group a group of their own.", "Remove all inbound and outbound rules of the default group. It cannot be deleted itself."], cli=CLOSE, link=VPC + "default-security-group.html")
def sg_default(p):
    for g in groups(p):
        if g["GroupName"] == "default":
            n = len(g["IpPermissions"]) + len(g["IpPermissionsEgress"])
            yield bad(g["GroupId"], f"Has {n} {'rule' if n == 1 else 'rules'}. Network: {g.get('VpcId')}") if n else good(g["GroupId"])


@check("nacl-admin", "Network access lists keep remote access from the internet out", "low", A, cis="6.2", aws="EC2.21",
       why="Access lists are a second fence around a whole subnet, for the day somebody opens a security group by mistake. The list AWS makes for you allows everything, so expect this finding in every network.",
       fix=["In VPC, open Network ACLs and the list.", "Add rules that deny ports 22 and 3389 from 0.0.0.0/0 and ::/0, with a lower number than the rule that allows everything.", "Test it on one subnet first, because access lists also affect answers to outgoing connections."],
       cli="aws ec2 describe-network-acls --region {region} --network-acl-ids {name}", link=VPC + "vpc-network-acls.html")
def nacl(p):
    for n in p.all("ec2", "describe_network_acls", "NetworkAcls"):
        hit = set()
        for port in (22, 3389):
            for key, whole in (("CidrBlock", "0.0.0.0/0"), ("Ipv6CidrBlock", "::/0")):
                for e in sorted((e for e in n["Entries"] if not e["Egress"] and e.get(key) == whole), key=lambda e: e["RuleNumber"]):
                    r = e.get("PortRange") or {"From": 0, "To": 65535}
                    if e["Protocol"] == "-1" or e["Protocol"] == "6" and r["From"] <= port <= r["To"]:
                        if e["RuleAction"] == "allow":
                            hit.add(port)
                        break
        yield bad(n["NetworkAclId"], f"Lets everybody reach port {' and '.join(map(str, sorted(hit)))}. Network: {n['VpcId']}") if hit else good(n["NetworkAclId"])


@check("flow-logs", "Networks keep a record of their traffic", "medium", A, cis="4.7", aws="EC2.6",
       why="Flow logs show which machines talked to whom, which you need to follow an intruder.",
       fix=["In VPC, open the network, then Flow logs, and create one.", "Send it to a bucket, which costs less than CloudWatch Logs."],
       cli="aws ec2 create-flow-logs --region {region} --resource-type VPC --resource-ids {name} --traffic-type ALL --log-destination-type s3 --log-destination arn:aws:s3:::BUCKET", link=VPC + "flow-logs.html")
def flow_logs(p):
    on = {f["ResourceId"] for f in p.all("ec2", "describe_flow_logs", "FlowLogs") if f["FlowLogStatus"] == "ACTIVE"}
    for v in p.all("ec2", "describe_vpcs", "Vpcs"):
        yield good(v["VpcId"]) if v["VpcId"] in on else bad(v["VpcId"], "The default network has no flow log." if v.get("IsDefault") else "The network has no flow log.")


# ---- load balancers -------------------------------------------------------------
def balancers(p, *kinds: str) -> list[dict]:
    return [b for b in p.all("elbv2", "describe_load_balancers", "LoadBalancers") if not kinds or b["Type"] in kinds]


def attributes(p, b: dict) -> dict:
    return {a["Key"]: a["Value"] for a in p.get("elbv2", "describe_load_balancer_attributes", LoadBalancerArn=b["LoadBalancerArn"])["Attributes"]}


@check("elb-https", "Load balancers send visitors to HTTPS", "medium", W, aws="ELB.1",
       why="Over plain HTTP, anybody on the same network can read passwords and change pages.",
       fix=["Add an HTTPS listener with a certificate from AWS Certificate Manager, which is free.", "Change the HTTP listener's default action to a redirect to HTTPS."], link=ELB + "create-https-listener.html")
def elb_https(p):
    for b in balancers(p, "application"):
        plain = []
        for x in p.all("elbv2", "describe_listeners", "Listeners", LoadBalancerArn=b["LoadBalancerArn"]):
            if x["Protocol"] == "HTTP" and not all(a["Type"] == "redirect" and (a.get("RedirectConfig") or {}).get("Protocol") == "HTTPS" for a in x["DefaultActions"]):
                plain.append(x["Port"])
        yield bad(b["LoadBalancerArn"], f"Answers over plain HTTP on port {', '.join(map(str, plain))}.", b["LoadBalancerName"]) if plain else good(b["LoadBalancerArn"], b["LoadBalancerName"])


@check("elb-tls", "Load balancers refuse old TLS versions", "medium", W, aws="ELB.17",
       why="TLS 1.0 and 1.1 have known weaknesses, and browsers stopped using them years ago.",
       fix=["In EC2, open the load balancer and its HTTPS listener.", "Choose the security policy ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09."],
       cli="aws elbv2 modify-listener --region {region} --listener-arn {resource} --ssl-policy ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09", link=ELB + "describe-ssl-policies.html")
def elb_tls(p):
    policies = {}
    for b in balancers(p, "application", "network"):
        for x in p.all("elbv2", "describe_listeners", "Listeners", LoadBalancerArn=b["LoadBalancerArn"]):
            if x["Protocol"] in ("HTTPS", "TLS") and x.get("SslPolicy"):
                policies = policies or {s["Name"]: s["SslProtocols"] for s in p.all("elbv2", "describe_ssl_policies", "SslPolicies")}
                old = [v for v in policies.get(x["SslPolicy"], []) if v in ("SSLv3", "TLSv1", "TLSv1.1")]
                yield bad(x["ListenerArn"], f"Accepts {' and '.join(old)}.", f"{b['LoadBalancerName']}:{x['Port']}") if old else good(x["ListenerArn"], f"{b['LoadBalancerName']}:{x['Port']}")


@check("elb-logs", "Load balancers log their requests", "medium", W, cis="4.10~", aws="ELB.5",
       why="These logs show which addresses attacked your site and what they got.",
       fix=["Create a bucket whose policy lets Elastic Load Balancing write to it.", "In EC2, open the load balancer, then Attributes, and turn on access logs."],
       cli="aws elbv2 modify-load-balancer-attributes --region {region} --load-balancer-arn {resource} --attributes Key=access_logs.s3.enabled,Value=true Key=access_logs.s3.bucket,Value=BUCKET", link=ELB + "enable-access-logging.html")
def elb_logs(p):
    for b in balancers(p, "application"):
        yield good(b["LoadBalancerArn"], b["LoadBalancerName"]) if attributes(p, b).get("access_logs.s3.enabled") == "true" else bad(b["LoadBalancerArn"], "Access logs are off.", b["LoadBalancerName"])


@check("elb-headers", "Load balancers drop malformed headers", "low", W, aws="ELB.4",
       why="Malformed headers are used to smuggle requests past the checks of an application.",
       fix=["In EC2, open the load balancer, then Attributes.", "Turn on Drop invalid header fields."],
       cli="aws elbv2 modify-load-balancer-attributes --region {region} --load-balancer-arn {resource} --attributes Key=routing.http.drop_invalid_header_fields.enabled,Value=true", link=ELB + "application-load-balancers.html")
def elb_headers(p):
    for b in balancers(p, "application"):
        yield good(b["LoadBalancerArn"], b["LoadBalancerName"]) if attributes(p, b).get("routing.http.drop_invalid_header_fields.enabled") == "true" else bad(b["LoadBalancerArn"], "Malformed headers are passed on.", b["LoadBalancerName"])


@check("elb-deletion", "Load balancers cannot be deleted by accident", "low", W, aws="ELB.6",
       why="A deleted load balancer comes back with another address, and your site is offline until DNS is changed.",
       fix=["In EC2, open the load balancer, then Attributes.", "Turn on deletion protection."],
       cli="aws elbv2 modify-load-balancer-attributes --region {region} --load-balancer-arn {resource} --attributes Key=deletion_protection.enabled,Value=true", link=ELB + "application-load-balancers.html")
def elb_deletion(p):
    for b in balancers(p):
        yield good(b["LoadBalancerArn"], b["LoadBalancerName"]) if attributes(p, b).get("deletion_protection.enabled") == "true" else bad(b["LoadBalancerArn"], "Deletion protection is off.", b["LoadBalancerName"])


@check("certificates-ending", "Certificates are renewed in time", "high", W, aws="ACM.1",
       why="When a certificate runs out, browsers block your site with a warning.",
       fix=["If AWS issued it, check that the DNS record for its validation still exists. Then it renews itself.", "If you imported it, get a new one and import it over the old one, or let AWS issue it."], cli="aws acm describe-certificate --region {region} --certificate-arn {resource}",
       link="https://docs.aws.amazon.com/acm/latest/userguide/managed-renewal.html")
def acm(p):
    from .aws_identity import days
    for c in p.all("acm", "list_certificates", "CertificateSummaryList"):
        d = p.get("acm", "describe_certificate", CertificateArn=c["CertificateArn"])["Certificate"]
        if d.get("NotAfter") and (d.get("InUseBy") or d["Status"] == "ISSUED"):
            left = -days(d["NotAfter"]) - 1
            yield bad(c["CertificateArn"], f"Ends in {left} days." if left >= 0 else "Has run out.", c["DomainName"]) if left < 30 else good(c["CertificateArn"], c["DomainName"])


# ---- CloudFront and API Gateway ---------------------------------------------------
def distributions(p) -> list[dict]:
    return [p.get("cloudfront", "get_distribution_config", Id=d["Id"])["DistributionConfig"] | {"ARN": d["ARN"], "Id": d["Id"], "Name": ((d.get("Aliases") or {}).get("Items") or [d["DomainName"]])[0]} for d in p.distributions()]


@check("cloudfront-https", "CloudFront only answers over HTTPS", "medium", W, scope="account", aws="CloudFront.3",
       why="Over plain HTTP, anybody on the same network can read and change what visitors see.",
       fix=["In CloudFront, open the distribution, then Behaviors.", "Edit each one and choose Redirect HTTP to HTTPS."], link=CF + "using-https-viewers-to-cloudfront.html")
def cf_https(p):
    for d in distributions(p):
        plain = [b for b in [d["DefaultCacheBehavior"]] + ((d.get("CacheBehaviors") or {}).get("Items") or []) if b["ViewerProtocolPolicy"] == "allow-all"]
        yield bad(d["ARN"], f"{len(plain)} {'behaviour allows' if len(plain) == 1 else 'behaviours allow'} plain HTTP.", d["Name"]) if plain else good(d["ARN"], d["Name"])


@check("cloudfront-logs", "CloudFront logs its requests", "medium", W, scope="account", cis="4.10~", aws="CloudFront.5",
       why="These logs show attacks on your site and what they got.",
       fix=["In CloudFront, open the distribution, then Logging.", "Add a log destination, such as a bucket."], link=CF + "AccessLogs.html")
def cf_logs(p):
    sources = {a for s in p.all("logs", "describe_delivery_sources", "deliverySources", region="us-east-1") if s.get("logType") == "ACCESS_LOGS" for a in s.get("resourceArns") or []} if p.distributions() else set()
    for d in distributions(p):
        yield good(d["ARN"], d["Name"]) if (d.get("Logging") or {}).get("Enabled") or d["ARN"] in sources or d.get("RealtimeLogConfigArn") else bad(d["ARN"], "Requests are not logged.", d["Name"])


@check("cloudfront-waf", "CloudFront has a web application firewall", "medium", W, scope="account", aws="CloudFront.6",
       why="AWS WAF stops common attacks such as SQL injection, and can slow down bots. It is charged per rule and request.",
       fix=["In CloudFront, open the distribution, then Security.", "Turn on the protections, first in monitor mode, then in blocking mode."], link=CF + "distribution-web-awswaf.html")
def cf_waf(p):
    for d in distributions(p):
        yield good(d["ARN"], d["Name"]) if d.get("WebACLId") else bad(d["ARN"], "No firewall is attached.", d["Name"])


@check("cloudfront-origin", "Buckets behind CloudFront can only be read through it", "medium", W, scope="account", aws="CloudFront.13",
       why="Without origin access control the bucket has to be public, and visitors can go around CloudFront and its firewall.",
       fix=["In CloudFront, open the distribution, then Origins, and edit the bucket.", "Choose Origin access control, and copy the policy it shows into the bucket."], link=CF + "private-content-restricting-access-to-s3.html")
def cf_origin(p):
    for d in distributions(p):
        s3 = [o for o in d["Origins"]["Items"] if o.get("S3OriginConfig") is not None and ".s3" in o["DomainName"]]
        if s3:
            loose = [o["DomainName"] for o in s3 if not o.get("OriginAccessControlId") and not o["S3OriginConfig"].get("OriginAccessIdentity")]
            yield bad(d["ARN"], f"No access control for {', '.join(loose[:3])}.", d["Name"]) if loose else good(d["ARN"], d["Name"])


@check("api-logs", "API Gateway logs its requests", "medium", W, cis="4.10~", aws="APIGateway.9",
       why="Without these logs you cannot see who called your API and misused it.",
       fix=["In API Gateway, open the API, then Stages.", "Turn on access logging, and choose a log group."], link="https://docs.aws.amazon.com/apigateway/latest/developerguide/set-up-logging.html")
def api_logs(p):
    for a in p.all("apigateway", "get_rest_apis", "items"):
        for s in p.get("apigateway", "get_stages", restApiId=a["id"])["item"]:
            name = f"{a['name']}/{s['stageName']}"
            yield good(f"{a['id']}/{s['stageName']}", name) if (s.get("accessLogSettings") or {}).get("destinationArn") else bad(f"{a['id']}/{s['stageName']}", "Access logging is off for this stage.", name)
    for a in p.all("apigatewayv2", "get_apis", "Items"):
        for s in p.all("apigatewayv2", "get_stages", "Items", ApiId=a["ApiId"]):
            name = f"{a['Name']}/{s['StageName']}"
            yield good(f"{a['ApiId']}/{s['StageName']}", name) if (s.get("AccessLogSettings") or {}).get("DestinationArn") else bad(f"{a['ApiId']}/{s['StageName']}", "Access logging is off for this stage.", name)


@check("api-open", "API routes ask who is calling", "medium", W, aws="APIGateway.8",
       why="A route without authorisation can be called by anybody who finds the address.",
       fix=["In API Gateway, open the API, then Authorization.", "Attach an authorizer to the route, such as IAM, JWT or a Lambda function.", "If the route is meant to be public, accept the finding."], link="https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-access-control.html")
def api_open(p):
    for a in p.all("apigatewayv2", "get_apis", "Items"):
        for r in p.all("apigatewayv2", "get_routes", "Items", ApiId=a["ApiId"]):
            if a["ProtocolType"] == "WEBSOCKET" and r["RouteKey"] != "$connect":
                continue
            key = f"{a['ApiId']}/{r['RouteKey']}"
            yield bad(key, f"{r['RouteKey']} can be called without signing in.", a["Name"]) if r.get("AuthorizationType", "NONE") == "NONE" else good(key, a["Name"])
