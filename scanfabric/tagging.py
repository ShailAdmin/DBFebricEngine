"""Adding the mandatory tags that are missing, from an Excel file.

A tag that is there already is never changed: each resource is looked at again right before its tags are added. In AWS
this uses the role for fixes, in Azure and Google Cloud a permission that only allows tags. An admin turns it on for each
account, as for fixes."""

from __future__ import annotations

import datetime as dt
import fnmatch
import io
import json
import logging
import time
import zipfile
from collections import Counter
from typing import Callable, Iterator

from botocore.exceptions import BotoCoreError, ClientError
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import aws, azure, gcp
from .inventory import AWS_TAGS, as_label, have, own_tags, rules
from .providers import Failed, Problem

log = logging.getLogger("scanfabric")
ROWS, SIZE, LARGEST = 50_000, 10_000_000, 120_000_000
FIXED = ("Platform", "Account", "Account name", "Region", "Type", "Name", "Resource ID")
OTHER = "Other tags (not read)"
MADE, LARGE, USED = "Created (not read)", "Size in GB (not read)", "Last used (not read)"
ACTIONS = sorted({"tag:GetResources", "tag:TagResources", *(a for v in AWS_TAGS.values() for a in v)})
GCP_RIGHTS = ["compute.addresses.setLabels", "compute.disks.setLabels", "compute.forwardingRules.setLabels", "compute.globalAddresses.setLabels", "compute.globalForwardingRules.setLabels", "compute.images.setLabels", "compute.instances.setLabels",
              "compute.snapshots.setLabels", "storage.buckets.get", "storage.buckets.update", "bigquery.datasets.get", "bigquery.datasets.update"]
CLOUD = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}


# ---- Excel --------------------------------------------------------------------------
def workbook(found: list[dict], wanted: list[dict]) -> bytes:
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Tags")
    bold, fill = Font(bold=True), PatternFill("solid", fgColor="FFF2CC")

    def cell(v: object, **style):
        c = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", str(v))[:32000] or None)
        if v:
            c.data_type = "s"  # names come from outside, and one that starts with = must not become a formula
        for k, s in style.items():
            setattr(c, k, s)
        return c
    heads = [*FIXED, *(r["key"] for r in wanted), OTHER, MADE, LARGE, USED]
    for i, h in enumerate(heads, 1):
        sheet.column_dimensions[get_column_letter(i)].width = 44 if h in ("Resource ID", OTHER, USED) else 24 if h == "Name" else 18
    sheet.freeze_panes = "A2"
    for i, r in enumerate(wanted, len(FIXED) + 1):
        if r["values"] and len(",".join(r["values"])) < 250 and not any(c in v for v in r["values"] for c in ',"'):
            choice = DataValidation("list", f'"{",".join(r["values"])}"', allow_blank=True)
            choice.add(f"{get_column_letter(i)}2:{get_column_letter(i)}{min(len(found), ROWS) + 1}")
            sheet.add_data_validation(choice)
    sheet.append([cell(h, font=bold) for h in heads])
    for r in found[:ROWS]:
        mine, line = set(), [cell(x) for x in (CLOUD[r["cloud"]], r["account"], r["account_name"], r["region"], r["kind"], r["name"], r["rid"])]
        for rule in wanted:
            got = have(r["tags"], rule["key"], r["cloud"])
            mine.add(got and got[0])
            line.append(cell(got[1] if got else "", **({} if got and got[1].strip() else {"fill": fill})))
        sheet.append([*line, cell(", ".join(f"{k}={v}" for k, v in own_tags(r["tags"]).items() if k not in mine)), cell(f"{dt.datetime.fromtimestamp(r['created'], dt.timezone.utc):%Y-%m-%d}" if r["created"] else ""), cell("" if r["size"] is None else f"{r['size'] / 1024 ** 3:.2f}"), cell(last_used(r))])
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(heads))}{min(len(found), ROWS) + 1}"
    help_ = book.create_sheet("How to use")
    help_.column_dimensions["A"].width = 110
    for text in ("Fill in the yellow cells on the sheet Tags. Leave a cell empty to skip it.", "Save the file and upload it on the Inventory page. You see what would change before anything does.", "Tags that a resource has already are never changed.",
                 "Do not change the columns Account and Resource ID. You can delete rows and sort them.", "Google Cloud allows only small letters, digits, _ and - in labels, so names and values are converted there.",
                 *(f"{r['key']}: only {', '.join(r['values'])}" for r in wanted if r["values"])):
        help_.append([cell_in(help_, text)])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def last_used(r: dict) -> str:
    state, at, note = r["used_state"], r["used_at"], r["used_note"]
    day = f"{dt.datetime.fromtimestamp(at, dt.timezone.utc):%Y-%m-%d}" if at else ""
    first = "Not looked up yet" if state is None else {"now": "In use now", "used": day, "idle": "Not in use now", "never": f"No use found since {day}" if day else "No use found"}.get(state, "Not available")
    out = f"{first}. {note}" if note else first
    if r["act_at"]:
        out += f". Last activity {dt.datetime.fromtimestamp(r['act_at'], dt.timezone.utc):%Y-%m-%d}"
    return f"{out}. {r['act_note']}" if r["act_note"] else out


def cell_in(sheet, text: str):
    c = WriteOnlyCell(sheet, text)
    c.data_type = "s"
    return c


def text_of(v: object) -> str:
    """Excel turns what people type into numbers and dates."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time() else v.isoformat(sep=" ", timespec="seconds")
    return str(v).strip()


def fitting(cloud: str, key: str, value: str) -> tuple[str, str]:
    """The tag as this cloud takes it, or a Problem."""
    if cloud == "gcp":
        return as_label(key), as_label(value)
    if len(value) > 256:
        raise Problem("The value is longer than 256 characters.")
    if cloud == "aws" and any(not (ch.isalnum() or ch.isspace() or ch in "_.:/=+-@") for ch in value):
        raise Problem("AWS allows only letters, digits, spaces and _ . : / = + - @ in tags.")
    return key, value


def read(store, org: dict, raw: bytes) -> dict:
    """What an uploaded file would change: {changes: [...], problems: [...], ...}. Changes nothing."""
    wanted = rules(store, org)
    if not wanted:
        raise Problem("Choose the mandatory tags first.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if sum(f.file_size for f in z.infolist()) > LARGEST:
                raise Problem("This file is too large. Split it into several files.")
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        sheet = book["Tags"] if "Tags" in book.sheetnames else book.worksheets[0]
        sheet.reset_dimensions()  # some programs write a wrong size into the file
        lines = sheet.iter_rows(values_only=True)
        heads = [text_of(h) for h in next(lines, ())]
    except Problem:
        raise
    except Exception:
        raise Problem("This is not an Excel file that can be read. Save it as .xlsx and try again.") from None
    if "Resource ID" not in heads or "Account" not in heads:
        raise Problem("The first row needs the columns Account and Resource ID. Start from the file that you download here.")
    columns = [(heads.index(r["key"]), r) for r in wanted if r["key"] in heads]
    if not columns:
        raise Problem("The file has no column for a mandatory tag. Start from the file that you download here.")
    at, who = heads.index("Resource ID"), heads.index("Account")
    there: dict[tuple, list[dict]] = {}
    for r in store.all("SELECT target_id, cloud, account, account_name, region, kind, rid, name, tags, here FROM resources WHERE org_id=? ORDER BY EXISTS (SELECT 1 FROM fixing f WHERE f.target_id=resources.target_id AND f.account=resources.account) DESC, target_id", org["id"]):
        there.setdefault((r["account"], r["rid"]), []).append(r)
    changes, problems, seen, kept, lines_read = [], [], set(), 0, 0

    def wrong(n: int, name: str, text: str) -> None:
        problems.append({"row": n, "name": name, "text": text})
    try:
        for n, line in enumerate(lines, 2):
            line = (*line, *[None] * (len(heads) - len(line)))
            rid, account = text_of(line[at]), text_of(line[who])
            if not rid:
                continue
            lines_read += 1
            if lines_read > ROWS:
                raise Problem(f"The file has more than {ROWS:,} rows. Split it into several files.")
            if account.isdigit():
                account = account.zfill(12)  # Excel drops leading zeros from account IDs
            found = there.get((account, rid))
            filled = [(text_of(line[i]), r) for i, r in columns if text_of(line[i])]
            if not filled:
                continue
            if not found:
                wrong(n, rid, "This resource is not in the inventory. It may have been deleted, or the ID was changed.")
                continue
            r = found[0]
            if (account, rid) in seen:
                wrong(n, r["name"], "This resource is in the file twice. Only the first row counts.")
                continue
            seen.add((account, rid))
            tags, add = json.loads(r["tags"]), {}
            for value, rule in filled:
                got = have(tags, rule["key"], r["cloud"])
                try:
                    if got and got[1].strip():
                        if got[1] != value and got[1] != fitting(r["cloud"], rule["key"], value)[1]:
                            wrong(n, r["name"], f"{rule['key']} is {got[1]} already, and stays so.")
                        kept += 1
                        continue
                    if rule["values"] and value not in rule["values"]:
                        raise Problem(f"{value} is not allowed for {rule['key']}. Allowed: {', '.join(rule['values'])}.")
                    k, v = fitting(r["cloud"], rule["key"], value)
                    add[got[0] if got else k] = v
                except Problem as exc:
                    wrong(n, r["name"], str(exc))
            if add and not r["here"]:
                wrong(n, r["name"], f"Tags for {r['kind']} cannot be added from here. Add them in {CLOUD[r['cloud']]}.")
            elif add:
                changes.append({**{k: r[k] for k in ("target_id", "cloud", "account", "account_name", "region", "kind", "rid", "name")}, "tags": add})
    except Problem:
        raise
    except Exception:
        log.exception("an uploaded file could not be read")
        raise Problem("The file is damaged and could not be read to its end.") from None
    return {"changes": changes, "problems": problems, "kept": kept, "rows": lines_read}


# ---- getting in -----------------------------------------------------------------------
AZURE_NEEDS = "The app registration needs the role Tag Contributor on this subscription. A new role can take a few minutes to work."


def azure_ready(config: dict, secrets: dict, account: str) -> None:
    p = azure.AzurePlace(azure.tokens(config, secrets), account, "", "global", ())
    try:
        got = p.pages(f"{azure.ARM}/subscriptions/{account}/providers/Microsoft.Authorization/permissions?api-version=2022-04-01", "value", lambda g, _: g.get("nextLink"))
    except Failed as exc:
        raise Problem(f"Azure refused: {exc}") from None
    fits = lambda patterns: any(fnmatch.fnmatchcase("microsoft.resources/tags/write", x.lower()) for x in patterns or [])  # noqa: E731
    if not any(fits(x.get("actions")) and not fits(x.get("notActions")) for x in got):
        raise Problem(AZURE_NEEDS)


def gcp_ready(config: dict, secrets: dict, account: str) -> None:
    p = gcp.GcpPlace(gcp.tokens(secrets), account, "", "global", ())
    try:
        got = p.ask(f"https://cloudresourcemanager.googleapis.com/v1/projects/{account}:testIamPermissions", "POST", {"permissions": GCP_RIGHTS})
    except Failed as exc:
        raise Problem(f"Google refused: {exc}") from None
    left = sorted(set(GCP_RIGHTS) - set(got.get("permissions") or []))
    if left:
        raise Problem(f"The service account may not do this yet: {', '.join(left[:3])}{' and more' if len(left) > 3 else ''}. A new role can take a few minutes to work.")


def ready(kind: str, config: dict, secrets: dict, external_id: str, account: str) -> None:
    from . import fixes
    if kind == "aws":
        fixes.ready(config, secrets, external_id, account)
    elif kind == "azure":
        azure_ready(config, secrets, account)
    elif kind == "gcp" and not account.startswith("organizations/"):
        gcp_ready(config, secrets, account)
    else:
        raise Problem("Nothing can be changed here from this service.")


# ---- adding ---------------------------------------------------------------------------------
def still_missing(now: dict[str, str], add: dict[str, str], cloud: str) -> dict[str, str]:
    return {k: v for k, v in add.items() if not ((got := have(now, k, cloud)) and got[1].strip())}


def refused(exc: Exception) -> str:
    from . import fixes
    if isinstance(exc, ClientError) and exc.operation_name != "AssumeRole" and exc.response["Error"].get("Code") in aws.DENIED:
        return f"The role {fixes.ROLE} may not add tags in this account yet. Update the stack with the newest template, and keep AllowFixes set to Yes."
    return fixes.words(exc)


Result = tuple[dict, dict[str, str], str]  # (change, tags that were added, why not)


def aws_add(config: dict, secrets: dict, external_id: str, account: str, changes: list[dict]) -> Iterator[Result]:
    from . import fixes
    try:
        base, _ = aws.enter(config, secrets, external_id)
        session = fixes.tag_session(base, account, external_id, ACTIONS)
    except (ClientError, BotoCoreError) as exc:
        raise Problem(refused(exc)) from None
    regions: dict[str, list[dict]] = {}
    for c in changes:
        regions.setdefault(c["region"], []).append(c)
    for region, mine in regions.items():
        client = aws._client(session, "resourcegroupstaggingapi", region)
        for i in range(0, len(mine), 100):
            part, groups = mine[i:i + 100], {}
            try:
                got = client.get_resources(ResourceARNList=[c["rid"] for c in part])["ResourceTagMappingList"]
            except (ClientError, BotoCoreError) as exc:
                yield from ((c, {}, refused(exc)) for c in part)
                continue
            now = {x["ResourceARN"]: {t["Key"]: t["Value"] for t in x.get("Tags") or []} for x in got}
            for c in part:
                add = still_missing(now.get(c["rid"], {}), c["tags"], "aws")
                if add:
                    groups.setdefault(json.dumps(add, sort_keys=True), []).append(c)
                else:
                    yield c, {}, ""
            for tags, same in groups.items():
                for j in range(0, len(same), 20):  # AWS takes 20 at a time
                    few = same[j:j + 20]
                    try:
                        failed = client.tag_resources(ResourceARNList=[c["rid"] for c in few], Tags=json.loads(tags)).get("FailedResourcesMap") or {}
                    except (ClientError, BotoCoreError) as exc:
                        yield from ((c, {}, refused(exc)) for c in few)
                        continue
                    for c in few:
                        bad = failed.get(c["rid"])
                        yield c, {} if bad else json.loads(tags), f"AWS refused: {bad.get('ErrorMessage') or bad.get('ErrorCode')}"[:400] if bad else ""


def azure_add(config: dict, secrets: dict, external_id: str, account: str, changes: list[dict]) -> Iterator[Result]:
    p = azure.AzurePlace(azure.tokens(config, secrets), account, "", "global", ())
    for c in changes:
        url = f"{azure.ARM}{c['rid']}/providers/Microsoft.Resources/tags/default?api-version=2021-04-01"
        try:
            add = still_missing((p.ask(url).get("properties") or {}).get("tags") or {}, c["tags"], "azure")
            if add:
                p.change("PATCH", url, {"operation": "Merge", "properties": {"tags": add}})
            yield c, add, ""
        except Failed as exc:
            yield c, {}, AZURE_NEEDS if exc.denied else f"Azure refused: {exc}"


def gcp_add(config: dict, secrets: dict, external_id: str, account: str, changes: list[dict]) -> Iterator[Result]:
    p = gcp.GcpPlace(gcp.tokens(secrets), account, "", "global", ())
    for c in changes:
        host, _, path = c["rid"].removeprefix("https://").removeprefix("//").partition("/")
        url = {"storage.googleapis.com": f"https://storage.googleapis.com/storage/v1/b/{path}", "bigquery.googleapis.com": f"https://bigquery.googleapis.com/bigquery/v2/{path}"}.get(host, c["rid"])
        try:
            now = p.ask(url)
            labels = now.get("labels") or {}
            add = still_missing(labels, c["tags"], "gcp")
            if add and "/compute/v1/" in url:  # the fingerprint makes Google refuse when somebody else changed the labels meanwhile
                p.change("POST", f"{url}/setLabels", {"labels": {**labels, **add}, "labelFingerprint": now["labelFingerprint"]})
            elif add:
                p.change("PATCH", url, {"labels": {**labels, **add}} if host == "bigquery.googleapis.com" else {"labels": add}, now.get("etag") if host == "bigquery.googleapis.com" else None)
            yield c, add, ""
        except Failed as exc:
            yield c, {}, f"The service account may not do this: {exc}" if exc.denied else f"Google refused: {exc}"


ADD: dict[str, Callable[..., Iterator[Result]]] = {"aws": aws_add, "azure": azure_add, "gcp": gcp_add}


def run(store, job: int) -> None:
    """Carry out a file that an admin confirmed."""
    about = store.one("SELECT * FROM tag_jobs WHERE id=?", job)
    org = store.one("SELECT * FROM orgs WHERE id=?", about["org_id"])
    groups: dict[tuple, list[dict]] = {}
    for c in store.all("SELECT * FROM tag_changes WHERE job_id=? AND status='waiting' ORDER BY id", job):
        groups.setdefault((c["target_id"], c["account"]), []).append({**c, "tags": json.loads(c["tags"])})

    def finish(c: dict, added: dict[str, str], error: str) -> None:
        with store.together():
            store.db.execute("UPDATE tag_changes SET status=?, tags=?, error=? WHERE id=?", ("failed" if error else "done" if added else "kept", json.dumps(added or c["tags"]), error or None, c["id"]))
            if added:
                for r in store.db.execute("SELECT id, tags FROM resources WHERE org_id=? AND account=? AND rid=?", (org["id"], c["account"], c["rid"])).fetchall():
                    store.db.execute("UPDATE resources SET tags=? WHERE id=?", (json.dumps({**json.loads(r["tags"]), **added}, sort_keys=True), r["id"]))
    for (tid, account), mine in groups.items():
        left = {c["id"]: c for c in mine}
        try:
            target = store.one("SELECT * FROM targets WHERE id=? AND org_id=?", tid, org["id"])
            if not target or not store.one("SELECT 1 FROM fixing WHERE target_id=? AND account=? AND org_id=?", tid, account, org["id"]):
                raise Problem("Changes from here are off for this account.")
            for c, added, error in ADD[target["kind"]](json.loads(target["config"]), store.unseal(target["secrets"]), org["external_id"], account, mine):
                finish(c, added, error)
                left.pop(c["id"], None)
        except Problem as exc:
            for c in left.values():
                finish(c, {}, str(exc))
        except Exception as exc:
            log.exception("tags for account %s in job %s broke", account, job)
            for c in left.values():
                finish(c, {}, f"This stopped with an error ({type(exc).__name__}). The next scan shows whether the tags were added.")
    n = Counter(r["status"] for r in store.all("SELECT status FROM tag_changes WHERE job_id=?", job))
    store.run("UPDATE tag_jobs SET status=?, finished=? WHERE id=?", "done" if not n["failed"] else "partial" if n["done"] or n["kept"] else "failed", time.time(), job)


__all__ = ["ACTIONS", "read", "ready", "run", "workbook"]
