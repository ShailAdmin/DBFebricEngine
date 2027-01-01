"""Findings as a spreadsheet and as a page to print."""

from __future__ import annotations

import csv
import html
import io
import shlex
import time

from . import COMPANY, PRODUCT, benchmark, standards
from .checks import ALL, SEVERITIES
from .engine import OPEN, narrowed, summary
from .providers import LABELS
from .store import Store


def command(row: dict) -> str:
    """The command that fixes a finding, with its names filled in. Names come from outside, so each one is quoted."""
    if row["fix"]:
        return row["fix"]
    cli = ALL[row["check_id"]].cli
    fill = {k: shlex.quote(str(v)) for k, v in (("name", row["name"]), ("resource", row["resource"]), ("region", row["region"]), ("account", row["account"]))}
    return cli.format(**fill) if cli else ""


def rows(store: Store, org: int, target: int | None, limit: int = 50_000, account: str = "") -> list[dict]:
    where, args = narrowed(org, target, account)
    with store.lock:
        found = store.db.execute(f"SELECT * FROM findings WHERE {where} AND {OPEN} ORDER BY severity, check_id, account, region, name LIMIT {int(limit)}", args).fetchall()
    return [dict(r) for r in found if r["check_id"] in ALL]


def cell(v: object) -> str:
    """Spreadsheets run cells that start like a formula, and names come from outside."""
    s = str(v)
    return "'" + s if s[:1] in "=+-@\t\r" else s


def to_fix(store: Store, org: int, target: int, account: str, cis: bool) -> list[dict]:
    """What is open in one account, the worst first, with the steps, the command and the provider's own page."""
    groups: dict[str, list[dict]] = {}
    for r in rows(store, org, target, account=account):
        groups.setdefault(r["check_id"], []).append(r)
    out = []
    for cid, rs in groups.items():
        c = ALL[cid]
        out.append({"id": cid, "title": c.title, "severity": SEVERITIES[min(r["severity"] for r in rs)], "area": c.area, "why": c.why, "fix": c.fix, "link": c.link, "aws": c.aws, "cis": [n.rstrip("~") for n in c.cis] if cis else [],
                    "n": len(rs), "found": [{"id": r["id"], "name": r["title"] or r["name"], "region": r["region"], "detail": r["detail"], "command": command(r)} for r in rs[:5]]})
    return sorted(out, key=lambda x: (SEVERITIES.index(x["severity"]), -x["n"]))


def as_csv(store: Store, org: int, target: int | None, cis: bool, account: str = "") -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Severity", "Platform", "Account", "Account name", "Region", "Area", "Finding", "Resource", "Name", "Detail", "Since", "How to fix", "Command", "Documentation"] + (["CIS control"] if cis else []))
    for r in rows(store, org, target, account=account):
        c = ALL[r["check_id"]]
        w.writerow([cell(x) for x in [SEVERITIES[r["severity"]], LABELS[c.provider], r["account"], r["account_name"], r["region"], c.area, r["title"] or f"Not met: {c.title}", r["resource"], r["name"], r["detail"],
                                      time.strftime("%Y-%m-%d", time.gmtime(r["first_seen"])), " ".join(f"{i}. {s}" for i, s in enumerate(c.fix, 1)), command(r), c.link] + ([" ".join(n.rstrip("~") for n in c.cis)] if cis else [])])
    return "\ufeff" + out.getvalue()


def as_html(store: Store, org: dict, target: dict | None, cis: bool, account: str = "") -> str:
    e = html.escape
    s = summary(store, org["id"], target and target["id"], account)
    groups: dict[str, list[dict]] = {}
    found = rows(store, org["id"], target and target["id"], 20_000, account)
    for r in found:
        groups.setdefault(r["check_id"], []).append(r)
    body = []
    for cid, rs in sorted(groups.items(), key=lambda g: (min(r["severity"] for r in g[1]), -len(g[1]))):
        c = ALL[cid]
        refs = ", ".join([f"AWS {n}" for n in c.aws] + ([f"CIS {n.rstrip('~')}" for n in c.cis] if cis else []))
        items = "".join(f"<tr><td>{e(r['name'])}<small>{e(r['account_name'])} · {e(r['region'])}</small></td><td>{e(r['title'] + '. ' if r['title'] else '')}{e(r['detail'])}</td></tr>" for r in rs[:60])
        more = f"<p>And {len(rs) - 60} more. The spreadsheet has all of them.</p>" if len(rs) > 60 else ""
        cli = command(rs[0])
        body.append(f"<section><h2><b class='{c.severity}'>{c.severity.capitalize()}</b> {e(c.title)}</h2><p class='refs'>{e(LABELS[c.provider])}, {e(c.area.lower())}{'. ' + e(refs) if refs else ''}. {len(rs)} open.</p><p>{e(c.why)}</p>"
                    f"<h3>How to fix it</h3><ol>{''.join(f'<li>{e(x)}</li>' for x in c.fix)}</ol>{f'<pre>{e(cli)}</pre>' if cli else ''}{f'<p>Documentation: <a href="{e(c.link)}">{e(c.link)}</a></p>' if c.link else ''}<table>{items}</table>{more}</section>")
    levels = "".join(f"<div><b class='{k}'>{v}</b><span>{k}</span></div>" for k, v in s["levels"].items())
    where = f"{org['name']}, {target['name']}" if target else org["name"]
    if account:
        where += f", account {store.one('SELECT max(account_name) AS n FROM results WHERE org_id=? AND account=?', org['id'], account)['n'] or account}"
    of = benchmark.score(controls(store, org["id"], target and target["id"], account)) if cis and (not target or target["kind"] == "aws") else None
    benchmark_score = f"<div><b>{of['score']}</b><span>CIS score, {of['met']} of {of['met'] + of['failed']} controls met</span></div>" if of else ""
    of_standards = "".join(f"<tr><td>{e(x['name'])}<small>{e(x['version'])}</small></td><td>{x['score']} of 100</td><td>{x['fine']} of {x['fine'] + x['open']} checked {e(x['unit'])} without gaps</td></tr>" for x in standards.review(store, org["id"], target and target["id"], account) if x["score"] is not None)
    note = f"Control numbers refer to the {benchmark.NAME} {benchmark.VERSION}. This report is not a certification." if cis else "This report is not a certification."
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Security report, {e(where)}</title><style>
body{{font:14px/1.5 system-ui,sans-serif;color:#12343b;max-width:900px;margin:40px auto;padding:0 24px}}h1{{font-size:28px;margin:0;color:#07474f}}h2{{font-size:17px;margin:0 0 4px;color:#07474f}}h3{{font-size:14px;margin:14px 0 4px}}
section{{border-top:1px solid #d5e6e8;padding:20px 0;}}h2,h3{{break-after:avoid}}tr{{break-inside:avoid}}table{{width:100%;border-collapse:collapse;margin-top:12px}}td{{border-top:1px solid #e0ecee;padding:6px 12px 6px 0;vertical-align:top;overflow-wrap:anywhere}}td:first-child{{width:42%}}small{{display:block;color:#4f6a72}}
pre{{background:#f1f9f9;padding:10px 12px;white-space:pre-wrap;overflow-wrap:anywhere;border-radius:6px;font-size:12px}}.refs,header p,footer{{color:#4f6a72}}.top{{display:flex;gap:36px;margin:24px 0}}.top div{{display:grid}}.top b{{font-size:28px;line-height:1.2}}
.critical{{color:#8f1230}}.high{{color:#b5480c}}.medium{{color:#8a5600}}.low{{color:#4a5a86}}h2 b{{margin-right:6px}}</style>
<header><h1>Security report</h1><p>{e(where)}. {time.strftime('%d %B %Y')}. Made with {PRODUCT} by {COMPANY}.</p></header>
<div class="top"><div><b>{'–' if s['score'] is None else s['score']}</b><span>best practice score of 100</span></div>{benchmark_score}{levels}</div>
<p>{s['passed']} checks have nothing open and {s['failed']} do.{f" {s['unknown']} could not be carried out." if s['unknown'] else ''} Findings that your team accepted are left out.</p>{f'<h2>Security standards</h2><p>Only what a scan can check.</p><table>{of_standards}</table>' if of_standards else ''}{''.join(body) or '<p>Nothing is open.</p>'}<footer><p>{note}</p></footer></html>"""


def controls(store: Store, org: int, target: int | None = None, account: str = "") -> list[dict]:
    """Every control of the benchmark, with what the checks and the people say about it."""
    where, args = narrowed(org, target, account)
    with store.lock:
        wrong = {r[0]: r[1] for r in store.db.execute(f"SELECT check_id, count(*) FROM findings WHERE {where} AND {OPEN} GROUP BY check_id", args)}
        looked = {r["check_id"]: dict(r) for r in store.db.execute(f"SELECT check_id, sum(passed+failed) AS n, sum(error IS NOT NULL) AS errors FROM results WHERE {where} GROUP BY check_id", args)}
    reviews = {r["control"]: r for r in store.all("SELECT control, met, note, actor, at FROM reviews WHERE org_id=?", org)}
    by: dict[str, list] = {}
    for c in ALL.values():
        for n in c.cis:
            by.setdefault(n.rstrip("~"), []).append((c, n.endswith("~")))
    out = []
    for number, level, name, how in benchmark.CONTROLS:
        checks, review = by.get(number, []), reviews.get(number)
        bad = sum(wrong.get(c.id, 0) for c, _ in checks)
        seen = [looked[c.id] for c, _ in checks if c.id in looked]
        if account and number.startswith("2.1.") and not seen:
            continue  # about the organisation, which only the management account answers for
        partly = not checks or any(p for _, p in checks)
        if bad:
            state = "failed"
        elif review and partly:
            state = "met" if review["met"] else "failed"
        elif any(s["errors"] for s in seen):
            state = "unknown"
        elif partly:
            state = "review"
        else:
            state = "met" if any(s["n"] for s in seen) else "nothing" if seen else "unscanned"
        out.append({"number": number, "section": benchmark.SECTIONS[number.split(".")[0]], "level": level, "name": name, "how": how, "state": state, "open": bad,
                    "checks": [{"id": c.id, "title": c.title, "open": wrong.get(c.id, 0)} for c, _ in checks], "review": review, "reviewable": partly})
    return out


