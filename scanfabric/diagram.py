"""The flow diagram of an application and the map of a resource, as columns of boxes with lines between them."""

from __future__ import annotations

from collections import defaultdict

from .inventory import aws_kind, split_arn
from .relations import FLOW, MAY, PLAIN

SHOWN = 5        # boxes of one kind in a column. The rest becomes one box with a number
MOST = 400       # resources in the list
VISITORS = "visitors"
COLUMNS = {  # of the map, from the left
    "Network": {"VPC", "Subnet", "Internet gateway", "Route table", "Network/virtualNetworks"},
    "Access": {"Security group", "Elastic IP", "NAT gateway", "VPC endpoint", "Network interface", "IP address", "Network/networkSecurityGroups", "Network/publicIPAddresses", "Network/networkInterfaces", "Network/privateEndpoints", "Network/natGateways"},
    "Entry": {"CloudFront distribution", "CloudFront", "Load balancer", "Target group", "API Gateway", "API", "Forwarding rule", "HTTP proxy", "HTTPS proxy", "URL map", "Backend service", "Target pool", "Network/loadBalancers", "Network/applicationGateways", "Address"},
    "Runs here": {"EC2 instance", "Server", "Lambda function", "Function", "ECS cluster", "EKS cluster", "App Runner", "VM instance", "Instance group", "Kubernetes cluster", "Cloud Run", "App Engine", "Compute/virtualMachines", "Web/sites", "Web app", "Function app", "Container app", "App/containerApps", "Step Functions workflow"},
    "Data": {"RDS database", "RDS cluster", "DynamoDB table", "S3 bucket", "EBS volume", "EFS file system", "ElastiCache cluster", "SQS queue", "SNS topic", "Kinesis stream", "Disk", "Bucket", "SQL instance", "BigQuery dataset", "Pub/Sub topic", "Compute/disks", "Storage/storageAccounts", "Sql/servers", "Sql/servers/databases", "DocumentDB/databaseAccounts"},
}
HUBS = {"VPC", "Subnet", "Security group", "KMS key", "EC2 image", "Image", "Network/virtualNetworks", "Network/networkSecurityGroups", "Web/serverFarms", "Web/serverfarms"}  # many things share them, so a map does not go on behind them


def column(kind: str) -> str:
    return next((c for c, kinds in COLUMNS.items() if kind in kinds), "Also used")


def draw(columns: list[tuple[str, list[str]]], edges: list[dict], about: dict[str, dict], first: str) -> dict:
    """Boxes that are too many for a diagram become one."""
    stands, out = {}, []
    near = {e["a"] for e in edges if e["b"] == first} | {e["b"] for e in edges if e["a"] == first}
    for title, rids in columns:
        kinds: dict[str, list[str]] = defaultdict(list)
        for r in sorted(rids, key=lambda r: (r != first, r not in near, about[r]["name"].lower(), r)):
            kinds[about[r]["kind"]].append(r)
        boxes = []
        for kind, mine in kinds.items():
            shown = mine if len(mine) <= SHOWN + 1 else mine[:SHOWN]
            boxes += [{"key": r, **{k: about[r].get(k) for k in ("kind", "name", "rid")}, "main": r == first, "area": about[r]["area"]} for r in shown]
            stands.update({r: r for r in shown})
            if len(mine) > len(shown):
                key = f"more:{title}:{kind}"
                stands.update({r: key for r in mine[len(shown):]})
                boxes.append({"key": key, "kind": kind, "name": f"{len(mine) - len(shown)} more", "rid": None, "main": False, "area": about[mine[0]]["area"]})
        if boxes:
            out.append({"title": title, "nodes": boxes})
    lines: dict[tuple, dict] = {}
    for e in edges:
        a, b = stands.get(e["a"]), stands.get(e["b"])
        if a and b and a != b and (a, b) not in lines:
            lines[a, b] = {"a": a, "b": b, "what": e["what"], "flow": e["flow"]}
    return {"columns": out, "edges": list(lines.values())}


def layers(start: str, edges: list[dict], most: int = 7) -> dict[str, int]:
    """How many steps each resource is behind (or before) the first one, along the way that requests take."""
    after, before = defaultdict(list), defaultdict(list)
    for e in edges:
        if e["flow"] != PLAIN:
            after[e["a"]].append(e)
        if e["flow"] == FLOW:
            before[e["b"]].append(e)
    at = {start: 0}

    def walk(ways, other: str, step: int):
        turn = [start]
        while turn:
            following = []
            for r in turn:
                for e in ways[r]:
                    if e["flow"] == FLOW and e[other] not in at and abs(at[r]) < most:
                        at[e[other]] = at[r] + step
                        following.append(e[other])
            turn = following

    walk(after, "b", 1)  # first what comes behind it, so that a circle does not turn the picture around
    walk(before, "a", -1)
    maybe = [e["a"] for e in edges if e["flow"] == MAY and e["b"] == start and e["a"] not in at]
    for a in maybe:  # who may reach it, and how requests come there
        at[a] = -1
    turn = maybe
    while turn:
        turn = [e["a"] for r in turn for e in before[r] if e["a"] not in at and at[r] > -most and not at.update({e["a"]: at[r] - 1})]
    # What may only be reached is the end of its way. Otherwise one rule would pull in everything.
    for r, n in [(r, n) for r, n in at.items() if n >= 0]:
        for e in after[r]:
            if e["flow"] == MAY:
                at.setdefault(e["b"], n + 1)
    return at


def around(rid: str, edges: list[dict]) -> tuple[dict[str, int], list[dict]]:
    """For what no request goes through, such as a network or a key: the ways through those that belong to it."""
    mine = [e for e in edges if e["flow"] == PLAIN and rid in (e["a"], e["b"])]
    members = {e["b"] if e["a"] == rid else e["a"] for e in mine}
    flows = [e for e in edges if e["flow"] != PLAIN]
    near = members | {e["a"] for e in flows if e["b"] in members and e["flow"] == FLOW} | {e["b"] for e in flows if e["a"] in members}
    way = [e for e in flows if e["a"] in near and e["b"] in near and (e["a"] in members or e["b"] in members)]
    at, turn = {r: 1 for r in near}, 0
    while turn < 7:  # each one stands to the right of what comes before it. A circle stops this after a few rounds
        moved = [e for e in way if at[e["b"]] <= at[e["a"]] < 7]
        for e in moved:
            at[e["b"]] = at[e["a"]] + 1
        turn = turn + 1 if moved else 7
    used = sorted(set(at.values()))  # no empty columns
    return {rid: 0, **{r: used.index(n) + 1 for r, n in at.items()}}, [*mine, *way]


def picture(store, org: int, target: int, account: str, rid: str) -> dict | None:
    args = (org, target, account)
    edges = store.all("SELECT a, b, what, flow FROM resource_links WHERE org_id=? AND target_id=? AND account=?", *args)
    doors = store.all("SELECT id, rid, name, kind, url, wide, since, since_note, first_seen, region FROM applications WHERE org_id=? AND target_id=? AND account=? ORDER BY url", *args)
    known = {r["rid"]: r for r in store.all("SELECT rid, kind, name, region FROM link_ends WHERE org_id=? AND target_id=? AND account=?", *args)}
    known |= {r["rid"]: r for r in store.all("SELECT id, rid, kind, name, region, created, size, size_note, used_state, used_at, used_note, act_at, act_note FROM resources WHERE org_id=? AND target_id=? AND account=?", *args)}
    for d in doors:
        known.setdefault(d["rid"], {k: d[k] for k in ("rid", "kind", "name", "region")})
    if rid not in known:
        return None

    def about(r: str) -> dict:
        x = known.get(r)
        if not x:  # in another account, or of a type that is not listed
            if r.startswith("host:"):
                x = {"rid": None, "kind": "Address", "name": r[5:], "region": ""}
            elif r.startswith("arn:"):
                service, kind, name = split_arn(r)
                x = {"rid": None, "kind": aws_kind(service, kind), "name": name, "region": r.split(":")[3]}
            else:
                x = {"rid": None, "kind": "Resource", "name": r.rsplit("/", 1)[-1], "region": ""}
        return {**x, "area": column(x["kind"])}

    at = layers(rid, edges)
    way = [e for e in edges if e["flow"] != PLAIN and e["a"] in at and e["b"] in at]
    open_ = {d["rid"] for d in doors if d["rid"] in at}
    shape = "way"
    if not way and not open_:
        at, way = around(rid, edges)
        shape = "around" if way else "alone"
    info = {r: about(r) for r in at} | {VISITORS: {"rid": None, "kind": "The internet", "name": "Visitors", "area": "Entry"}}
    steps = defaultdict(list)
    for r, n in at.items():
        steps[n].append(r)
    first = min(at.values())
    if open_:
        steps[first - 1].append(VISITORS)
    flow = draw([("", steps[n]) for n in sorted(steps)], [*({"a": VISITORS, "b": r, "what": "send requests to", "flow": FLOW} for r in sorted(open_)), *way], info, rid)

    beside = defaultdict(list)
    for e in edges:
        beside[e["a"]].append(e)
        beside[e["b"]].append(e)
    kind = {r: about(r)["kind"] for r in {e[k] for e in edges for k in "ab"} | {rid}}
    core = {r for r in at if r == rid or kind.get(r) not in HUBS}
    here = set(core)
    for r in core:
        here |= {e["b"] if e["a"] == r else e["a"] for e in beside[r] if kind[e["b"] if e["a"] == r else e["a"]] in HUBS or r == rid or len(beside[r]) < 200}
    for r in [r for r in here if kind.get(r) == "Subnet"]:  # the network around a subnet
        here |= {e["b"] for e in beside[r] if e["a"] == r and kind[e["b"]] == "VPC"}
    lines = [e for e in edges if e["a"] in here and e["b"] in here]
    info = {r: about(r) for r in here}
    order = [*COLUMNS, "Also used"]
    places = draw([(c, [r for r in here if info[r]["area"] == c]) for c in order], lines, info, rid) if len(here) > 1 else None

    ties = defaultdict(list)
    for e in lines:
        ties[e["a"]].append({"to": info[e["b"]]["name"], "what": e["what"], "out": True})
        ties[e["b"]].append({"to": info[e["a"]]["name"], "what": e["what"], "out": False})
    listed = sorted((r for r in here if r != rid), key=lambda r: (order.index(info[r]["area"]), info[r]["kind"], info[r]["name"].lower()))
    mine = [d for d in doors if d["rid"] == rid]
    return {"resource": {**known[rid], "area": column(known[rid]["kind"])}, "doors": mine, "flow": flow, "shape": shape, "map": places, "n": len(listed),
            "connected": [{**{k: info[r].get(k) for k in ("id", "rid", "kind", "name", "region", "created", "size", "size_note")}, "ties": ties[r][:4], "n_ties": len(ties[r])} for r in listed[:MOST]],
            "errors": store.all("SELECT kind, error, count(*) AS n FROM link_errors WHERE org_id=? AND target_id=? AND account=? GROUP BY kind, error ORDER BY n DESC LIMIT 8", *args)}
