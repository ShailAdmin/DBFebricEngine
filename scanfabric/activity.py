"""The last thing that is known to have happened with a resource, for those where no cloud says when they were last used.

This is not the same as use, so it is kept apart and says what it is: a change that the cloud recorded, or stored data
that became more or less. The records go back 90 days in AWS (CloudTrail's event history, which is always on and free)
and 400 days in Google Cloud. Azure keeps the time of the last change with each resource. Who made a change is not kept."""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from collections import defaultdict
from dataclasses import replace
from typing import Any, NamedTuple

from .providers import Failed
from .relations import path_of, strings, tail
from .usage import CLOUDWATCH, stamp

log = logging.getLogger("scanfabric")
TRAIL, LOGS = 90, 400   # days
PAGES, SINGLE = 40, 40  # CloudTrail allows two requests a second in each region
WAIT = 0.5
OWN_ID = re.compile(r"[a-z]+-[0-9a-f]{8,}")  # such as vol-0a1b2c3d, which no other resource has


class Act(NamedTuple):
    at: float | None = None
    note: str = ""


def open_(x: Any) -> bool:
    """Whether nobody knows when it was last used."""
    return not x.use or x.use.state != "now" and not x.use.at


def put(items: list, found: dict[str, Act], rest: str) -> list:
    return [replace(x, act=found.get(x.rid) or Act(None, rest)) if open_(x) else x for x in items]


def safely(items: list, look, where: str) -> list:
    """What goes wrong here never stops the inventory."""
    if not any(open_(x) for x in items):
        return items
    try:
        return look()
    except Failed as exc:
        return put(items, {}, f"The last activity could not be read: {exc}"[:300])
    except Exception as exc:
        log.exception("the last activity broke in %s", where)
        return put(items, {}, f"Looking for the last activity stopped with an error ({type(exc).__name__}). Please report it.")


# ---- AWS ------------------------------------------------------------------------------
def events(p, key: str, value: str, pages: int):
    """Changes that succeeded, the newest first. Ends with None when there are more. Nothing is kept, because they are large."""
    from botocore.exceptions import BotoCoreError, ClientError

    from .aws import words
    more: dict[str, str] = {}
    for _ in range(pages):
        try:
            got = p.client("cloudtrail").lookup_events(LookupAttributes=[{"AttributeKey": key, "AttributeValue": value}], MaxResults=50, **more)
        except (ClientError, BotoCoreError) as exc:
            raise words(exc) from None
        for e in got.get("Events") or []:
            full = json.loads(e.get("CloudTrailEvent") or "{}")
            if str(e.get("ReadOnly", "false")).lower() != "true" and not full.get("errorCode"):
                yield e, full
        if not got.get("NextToken"):
            return
        more = {"NextToken": got["NextToken"]}
        time.sleep(WAIT)
    yield None


def changed_data(p, x) -> Act | None:
    """The last day on which a bucket had more or fewer objects, or another size, than on the day before."""
    now, last = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0), None
    for metric, kind in (("NumberOfObjects", "AllStorageTypes"), ("BucketSizeBytes", "StandardStorage")):
        got = p.get("cloudwatch", "get_metric_statistics", Namespace="AWS/S3", MetricName=metric, Dimensions=[{"Name": "BucketName", "Value": x.name}, {"Name": "StorageType", "Value": kind}],
                    StartTime=now - dt.timedelta(days=CLOUDWATCH - 1), EndTime=now + dt.timedelta(days=1), Period=86400, Statistics=["Average"])
        days = sorted((stamp(d["Timestamp"]), d["Average"]) for d in got.get("Datapoints") or [])
        last = max([last or 0, *(b[0] for a, b in zip(days, days[1:]) if a[1] != b[1])]) or None
    return Act(last, "The amount of stored data changed") if last else None


def aws(p, items: list) -> list:
    def look():
        pending = {x.rid: x for x in items if open_(x)}
        names: dict[str, list[str]] = defaultdict(list)
        short = {rid: x.name if x.name and x.name in rid else tail(rid) for rid, x in pending.items()}  # the name of a server is only a tag
        for rid in pending:
            for n in {rid, short[rid]}:
                names[n].append(rid)
        found: dict[str, Act] = {}

        def note(e: dict, full: dict) -> None:
            source, at = e.get("EventSource", "").split(".")[0], stamp(e["EventTime"])
            source = {"monitoring": "cloudwatch"}.get(source, source)
            said = {r.get("ResourceName") or "" for r in e.get("Resources") or []} | set(strings([full.get("requestParameters"), full.get("responseElements")], ()))
            for n in said & names.keys():
                for rid in names[n]:
                    # The same name can belong to a function and a queue. So a name counts only when its own service reports it.
                    if (n == rid or OWN_ID.fullmatch(n) or rid.split(":")[2] == source) and (rid not in found or at > found[rid].at):
                        found[rid] = Act(at, f"Last recorded change: {e.get('EventName', 'not known')}")
        all_seen = True
        for got in events(p, "ReadOnly", "false", PAGES):
            if got is None:
                all_seen = False
            else:
                note(*got)
                if len(found) == len(pending):
                    break
        seen = set()
        if not all_seen:  # a busy account: ask for each of those that are left
            for rid in sorted((r for r in pending if r not in found), key=lambda r: bool(pending[r].use and pending[r].use.state))[:SINGLE]:
                time.sleep(WAIT)
                ended = True
                for got in events(p, "ResourceName", short[rid], 1):
                    ended = got is not None
                    if got:
                        note(*got)
                if ended:
                    seen.add(rid)
        for x in pending.values():
            if x.kind == "S3 bucket":
                try:
                    data = changed_data(p, x)
                except Failed:
                    data = None
                if data and (x.rid not in found or data.at > found[x.rid].at):
                    found[x.rid] = data
        nothing = f"AWS recorded no change in the last {TRAIL} days"
        out = put(items, found, nothing)
        return out if all_seen else [replace(x, act=Act(None, f"No change among the latest {PAGES * 50:,} that AWS recorded in this region")) if x.act and x.act.note == nothing and x.rid not in seen else x for x in out]
    return safely(items, look, f"{p.account} {p.region}")


# ---- Azure ------------------------------------------------------------------------------
def azure(p, items: list, changed: dict[str, float | None]) -> list:
    """`changed`: resource ID -> when Azure last saw a change"""
    def look():
        found = {}
        for x in items:
            at, note = changed.get(x.rid), "Last change that Azure recorded"
            if x.kind == "Resource group":
                at = max((t for rid, t in changed.items() if t and rid.lower().startswith(x.rid.lower() + "/")), default=None)
                note = "Last change to something in this group"
            if at:
                found[x.rid] = Act(at, note)
        return put(items, found, "Azure has no record of a change")
    return safely(items, look, p.account)


# ---- Google Cloud --------------------------------------------------------------------------
def gcp(p, items: list) -> list:
    def look():
        pending = {path_of(x.rid).replace("//storage.googleapis.com/", "_/buckets/"): x.rid for x in items if open_(x)}
        found: dict[str, Act] = {}
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=LOGS)
        body = {"resourceNames": [f"projects/{p.account}"], "orderBy": "timestamp desc", "pageSize": 1000,
                "filter": f'logName="projects/{p.account}/logs/cloudaudit.googleapis.com%2Factivity" AND timestamp>="{since:%Y-%m-%dT00:00:00Z}"'}
        for n in range(10):
            got = p.ask("https://logging.googleapis.com/v2/entries:list?fields=nextPageToken,entries(timestamp,protoPayload(resourceName,methodName,status))", "POST", body)
            for e in got.get("entries") or []:
                what = e.get("protoPayload") or {}
                name = re.sub(r"^projects/", "", what.get("resourceName") or "")
                if (what.get("status") or {}).get("code"):
                    continue  # it was refused or failed
                while name:  # a change to an object in a bucket is one to the bucket too
                    if name in pending:
                        found.setdefault(pending[name], Act(stamp(e["timestamp"]), f"Last recorded change: {what.get('methodName', 'not known')}"))
                        break
                    name = name.rpartition("/")[0]
            if not got.get("nextPageToken") or len(found) == len(pending):
                return put(items, found, f"Google Cloud recorded no change in the last {LOGS} days")
            body = {**body, "pageToken": got["nextPageToken"]}
        return put(items, found, "No change among the latest that Google Cloud recorded in this project")
    return safely(items, look, p.account)
