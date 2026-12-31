"""AWS: Amazon Bedrock. Regions where nothing uses Bedrock are left out."""

from __future__ import annotations

from . import bad, check, good
from .aws_logging import fields, logging_on, selectors, trails

A = "AI services"
BR = "https://docs.aws.amazon.com/bedrock/latest/userguide/"


def in_use(p) -> bool:
    """Whether models were called in the last two weeks, or Bedrock resources exist in this region."""
    return bool(p.all("cloudwatch", "list_metrics", "Metrics", Namespace="AWS/Bedrock") or p.all("bedrock", "list_guardrails", "guardrails") or p.all("bedrock-agent", "list_knowledge_bases", "knowledgeBaseSummaries"))


def guardrails(p) -> list[dict]:
    return [p.get("bedrock", "get_guardrail", guardrailIdentifier=g["id"]) for g in p.all("bedrock", "list_guardrails", "guardrails")]


@check("bedrock-logging", "Calls to AI models are logged", "medium", A, cis="7.4.2",
       why="Without these logs you cannot see what was asked, what was answered, or that somebody uses your models with a stolen key. Logs hold the full text, so protect them like the data itself.",
       fix=["In Bedrock, open Settings in this region.", "Turn on model invocation logging, and choose a bucket or log group that few people can read."], link=BR + "model-invocation-logging.html")
def invocation_logs(p):
    if in_use(p):
        c = p.get("bedrock", "get_model_invocation_logging_configuration").get("loggingConfig") or {}
        there = (c.get("s3Config") or {}).get("bucketName") or (c.get("cloudWatchConfig") or {}).get("logGroupName")
        yield good(p.region) if there else bad(p.region, "Models are used in this region, and their calls are not logged.")


@check("bedrock-guardrail", "Guardrails filter harmful content and prompt attacks", "medium", A, cis="7.2.4",
       why="A guardrail without these filters lets through insults, instructions for harm, and texts that trick the model into ignoring your rules.",
       fix=["In Bedrock, open Guardrails and the guardrail, and edit the content filters.", "Give every category a strength for prompts and answers, and turn on prompt attack detection.", "Save it as a new version, and use that one in your application."], link=BR + "guardrails-content-filters.html")
def guardrail(p):
    for g in guardrails(p):
        f = {x["type"]: x for x in (g.get("contentPolicy") or {}).get("filters") or []}
        weak = [k.lower().replace("_", " ") for k in ("HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT", "PROMPT_ATTACK")
                if f.get(k, {}).get("inputStrength", "NONE") == "NONE" or k != "PROMPT_ATTACK" and f[k].get("outputStrength", "NONE") == "NONE"]
        yield bad(g["guardrailArn"], f"No filter for {', '.join(weak)}.", g["name"]) if weak else good(g["guardrailArn"], g["name"])


@check("bedrock-events", "CloudTrail records the use of Bedrock agents and knowledge bases", "low", A, scope="account", cis="7.4.1",
       why="CloudTrail leaves these calls out unless you ask for them.",
       fix=["In CloudTrail, open the trail and edit Data events, with advanced event selectors.", "Add the Bedrock resource types you use, such as agent alias and knowledge base."], link=BR + "logging-using-cloudtrail.html")
def bedrock_events(p):
    if not any(in_use(r) for r in p.places()):
        return
    for t in trails(p):
        if logging_on(p, t) and any(f.get("eventCategory") == ["Data"] and f.get("resources.type", [""])[0].startswith("AWS::Bedrock") for f in map(fields, selectors(p, t).get("AdvancedEventSelectors") or [])):
            yield good(p.account)
            return
    yield bad(p.account, "Bedrock is used, and no trail records its data events.")


@check("bedrock-kb-logs", "Knowledge bases log what they take in", "low", A, cis="7.4.4",
       why="These logs show which documents were read, and which failed or came from an unexpected place.",
       fix=["In Bedrock, open the knowledge base and edit its log deliveries.", "Add a destination for application logs."], link=BR + "knowledge-bases-logging.html")
def kb_logs(p):
    kbs = p.all("bedrock-agent", "list_knowledge_bases", "knowledgeBaseSummaries")
    if not kbs:
        return
    live = {d["deliverySourceName"] for d in p.all("logs", "describe_deliveries", "deliveries") if d.get("deliveryDestinationArn")}
    on = {a for s in p.all("logs", "describe_delivery_sources", "deliverySources") if s["logType"] == "APPLICATION_LOGS" and s["name"] in live for a in s.get("resourceArns") or []}
    for k in kbs:
        arn = f"arn:aws:bedrock:{p.region}:{p.account}:knowledge-base/{k['knowledgeBaseId']}"
        yield good(arn, k["name"]) if arn in on else bad(arn, "Application logs are not delivered anywhere.", k["name"])


@check("bedrock-endpoint", "Bedrock is reached over a private connection", "low", A, cis="7.5.1~",
       why="With a VPC endpoint, prompts and answers do not leave the AWS network, and the endpoint's policy says who may use which model.",
       fix=["In VPC, open Endpoints and create one for bedrock-runtime, in the networks that call models.", "Turn on private DNS, and replace the default policy with one that names roles and actions."], link=BR + "vpc-interface-endpoints.html")
def endpoint(p):
    if in_use(p):
        on = [e for e in p.all("ec2", "describe_vpc_endpoints", "VpcEndpoints") if "bedrock" in e["ServiceName"] and e["State"].lower() == "available"]
        yield good(p.region) if on else bad(p.region, "Models are used in this region, and no network has a private endpoint for Bedrock.")
