#!/usr/bin/env python3
"""Builds the website from src/ and settings.json. Needs only Python 3.9 or later.

Usage: python3 site/build.py [OPTIONS] [OUTPUT FOLDER]      (default: site/dist)

--app-port  test version only: "Sign in" opens the app on this port of the server the page came from
--app-signup    the app takes sign-ups, so "Create an account" opens its sign-up page. Without it, signup.html says it is not open yet
--scan-port, --scan-signup    the same for Compliance and Security, which is a separate app
"""
import argparse
import hashlib
import html
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

import docs

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
PAGES = {
    "index.html": ("Info Solution Pvt Ltd: software that moves your data and checks your security",
                   "DB Fabric moves data between databases and serves it as APIs. Compliance and Security finds weak spots in clouds, servers and web applications."),
    "db-fabric.html": ("DB Fabric: move data between databases and serve it as an API",
                   "Choose tables and columns, copy them between database engines once, on a schedule or live, and serve the same data through APIs you define."),
    "cloud-security.html": ("Compliance and Security: find and fix weak spots in clouds, servers and web applications",
                            "Check cloud accounts, Linux servers and web applications for security problems, and get the steps to fix each one."),
    "privacy.html": ("Privacy policy", "What personal data this website and our services handle, and why."),
    "terms.html": ("Terms of service", "The terms for using our services."),
    "refunds.html": ("Cancellation and refunds", "How to cancel a plan and when money is returned."),
    "signup.html": ("Create an account", "Sign-up for DB Fabric is not open yet."),
    "cloud-security-signup.html": ("Create an account", "Sign-up for Compliance and Security is not open yet."),
    "404.html": ("Page not found", "This page does not exist."),
}
ENGINES = [
    ("Your own servers", ["PostgreSQL", "MySQL", "MariaDB", "SQL Server", "Oracle Database", "IBM Db2", "MongoDB", "Apache Cassandra",
                          "CockroachDB", "ClickHouse", "Elasticsearch", "OpenSearch", "Redis or Valkey"], ["TimescaleDB"], ["YugabyteDB", "TiDB"]),
    ("Amazon Web Services", [], ["RDS for PostgreSQL", "RDS for MySQL", "RDS for MariaDB", "RDS for SQL Server", "RDS for Oracle", "RDS for Db2",
                                 "Aurora PostgreSQL", "Aurora MySQL", "DynamoDB", "DocumentDB", "OpenSearch Service", "ElastiCache", "MemoryDB"], ["Redshift", "Keyspaces"]),
    ("Microsoft Azure", [], ["Azure SQL Database", "Azure SQL Managed Instance", "Azure Database for PostgreSQL", "Azure Database for MySQL",
                             "Cosmos DB for MongoDB", "Azure Cache for Redis"], []),
    ("Google Cloud", [], ["Cloud SQL for PostgreSQL", "Cloud SQL for MySQL", "Cloud SQL for SQL Server", "AlloyDB", "Memorystore"], ["BigQuery"]),
    ("Other cloud services", [], ["MongoDB Atlas", "Oracle Autonomous Database", "ClickHouse Cloud", "Elastic Cloud", "Supabase", "Neon"], ["Snowflake", "PlanetScale"]),
]
ABOUT = {"db-fabric.html": "fabric", "signup.html": "fabric", "cloud-security.html": "security", "cloud-security-signup.html": "security"}  # pages about one product
PARTS = {  # the second row of links, on the pages about one product
    "fabric": ("DB Fabric", "db-fabric.html", [("copy", "Copy data"), ("apis", "APIs"), ("databases", "Databases"), ("access", "Access"), ("pricing", "Pricing"), ("questions", "Questions")]),
    "security": ("Compliance and Security", "cloud-security.html", [("checks", "What it checks"), ("standards", "Standards"), ("costs", "Costs"), ("permission", "Permission"), ("pricing", "Pricing"), ("questions", "Questions")]),
}
esc = html.escape


def money(currency, amount):
    if currency == "usd":
        return f"${amount:,}"
    digits = str(amount)  # Indian grouping: 1,59,990
    head, tail = digits[:-3], digits[-3:]
    return "₹" + (re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," if head else "") + tail


def check(s):
    """Stops a real site from going out with details that were only for testing."""
    if s["test"]:
        return
    text = json.dumps(s, ensure_ascii=False)
    left = [w for w in ("example.com", "00000 00000", "U00000XX", "Test Street", "Test City", "Test Name") if w in text]
    if left:
        sys.exit("settings.json still has test details: " + ", ".join(left) + ".\nReplace them, or set \"test\" back to true.")
    empty = [k for k in ("domain", "app_url", "company", "cin", "address", "email", "phone", "contact_person", "courts") if not s.get(k)]
    if empty:
        sys.exit("Fill these in settings.json: " + ", ".join(empty))


def engines():
    out = []
    for where, tested, same, new in ENGINES:
        items = [(n, "tested", "Tested") for n in tested] + [(n, "", "") for n in same] + [(n, "new", "New") for n in new]
        rows = "".join(f'<li class="{c}">{esc(n)}{f"<small>{label}</small>" if label else ""}</li>' for n, c, label in items)
        out.append(f'<section class="where"><h3>{esc(where)}</h3><ul>{rows}</ul></section>')
    return "".join(out)


def from_price(s):
    """The cheapest plan that costs something, for the home page."""
    paid = min((p for p in s["plans"] if p["inr"] and p["inr"][0]), key=lambda p: p["inr"][0])
    return f'Free plan, or from <b>{money("inr", paid["inr"][0])}</b> or {money("usd", paid["usd"][0])} a month'


def plans(s, email, product, signup):
    out = []
    for p in s["plans"]:
        if p["inr"] is None:
            price = '<p class="price"><b>Ask us</b><span>We agree the limits and the price with you</span></p>'
            link = f'<a class="btn" href="mailto:{esc(email)}?subject={quote(product + " " + p["name"])}">Email us</a>'
        else:
            data = " ".join(f'data-{c}-{t}="{money(c, p[c][i])}"' for c in ("inr", "usd") for i, t in enumerate(("month", "year")))
            note = "a month" if p["inr"][0] else "No card needed"
            trial = f"<span>Free for the first {p['trial_days']} days</span>" if p.get("trial_days") else ""
            price = f'<p class="price"><b {data}>{money("inr", p["inr"][0])}</b><span class="{"per" if p["inr"][0] else ""}">{note}</span>{trial}</p>'
            word = "Start free" if not p["inr"][0] else f"Choose {p['name']}"
            link = f'<a class="btn{" main" if p["id"] == "business" else ""}" href="{signup(p["id"])}">{esc(word)}</a>'
        if isinstance(p["limits"], str):
            limits = f'<p class="terms">{esc(p["limits"])}</p>'
        else:
            limits = "<dl>" + "".join(f"<div><dt>{esc(n)}</dt><dd>{esc(v)}</dd></div>" for n, v in zip(s["limit_names"], p["limits"])) + "</dl>"
        out.append(f'<article class="plan {esc(p["id"])}"><h3>{esc(p["name"])}</h3><p class="for">{esc(p["for"])}</p>{price}{link}{limits}</article>')
    return "".join(out)


def stamp(out):
    """Adds a code made from its content to the address of every file a page uses. A changed file then has a new
    address, so a browser never shows a new page with the old stylesheet it still has."""
    def stamped(m):
        file = out / m[2]
        if file.suffix == ".html" or not file.is_file():
            return m[0]
        return f"{m[1]}{m[2]}?v={hashlib.sha256(file.read_bytes()).hexdigest()[:10]}{m[3]}"
    css = out / "site.css"  # first, because the pages need the code of the finished stylesheet
    css.write_text(re.sub(r"(url\()([\w./-]+)(\))", stamped, css.read_text("utf-8")), "utf-8")
    for page in out.glob("*.html"):
        page.write_text(re.sub(r'((?:src|href)=")([\w./-]+)((?:#[\w-]+)?")', stamped, page.read_text("utf-8")), "utf-8")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--app-port", type=int)
    args.add_argument("--app-signup", "--signup", dest="signup", action="store_true")
    args.add_argument("--scan-port", type=int)
    args.add_argument("--scan-signup", action="store_true")
    args.add_argument("out", nargs="?", type=Path, default=HERE / "dist")
    args = args.parse_args()
    s = json.loads((HERE / "settings.json").read_text("utf-8"))
    check(s)
    out = args.out
    scan = s["scanner"]

    def signup(plan=""):
        if not args.signup:
            return "signup.html"
        return esc(s["app_url"]) + "/signup" + (f"?plan={esc(plan)}" if plan else "")

    def scan_signup(plan=""):
        if not args.scan_signup:
            return "cloud-security-signup.html"
        return esc(scan["app_url"]) + "/signup" + (f"?plan={esc(plan)}" if plan else "")

    def on_port(name, url, port):
        return f' data-{name}="{esc(url)}" data-{name}-port="{port}"' if port and s["test"] else ""

    if out.exists():
        if any(out.iterdir()) and not (out / "404.html").exists():
            sys.exit(f"{out} has other files in it, so nothing was written.")
        shutil.rmtree(out)
    shutil.copytree(SRC, out, ignore=shutil.ignore_patterns("*.html"))
    values = {
        **{k: esc(v) for k, v in s.items() if isinstance(v, str)},
        "phone_link": re.sub(r"[^+\d]", "", s["phone"]),
        "address_line": esc(", ".join(s["address"])), "address_block": "<br>".join(map(esc, s["address"])),
        "place": esc(", ".join([re.sub(r"[ 0-9]+$", "", s["address"][-2]), s["address"][-1]]) if len(s["address"]) > 1 else s["address"][0]),
        "n_engines": str(len(ENGINES[0][1])), "n_guides": "",
        "n_checks": str(sum(map(int, re.findall(r"<td>(\d+)</td>", (SRC / "cloud-security.html").read_text("utf-8"))))),
        "engines": engines(), "plans": plans(s, s["email"], "DB Fabric", signup), "signup_free": signup("free"),
        "from_price": from_price(s), "scan_from_price": from_price(scan),
        "scan_url": esc(scan["app_url"]), "scan_plans": plans(scan, s["email"], "Compliance and Security", scan_signup), "scan_signup_free": scan_signup("free"),
        "app_port": on_port("app", s["app_url"], args.app_port) + on_port("scan", scan["app_url"], args.scan_port),
        "test_note": '<p class="test"><b>Test version.</b> The contact details, company number, prices and policies are not final.</p>' if s["test"] else "",
        "robots": '<meta name="robots" content="noindex">' if s["test"] else "",
    }
    layout = (SRC / "layout.html").read_text("utf-8")

    def fill(text, extra):
        def one(m):
            if m[1] not in extra and m[1] not in values:
                sys.exit(f"Unknown name in a page: {m[1]}")
            return extra.get(m[1], values.get(m[1]))
        return re.sub(r"\{\{(\w+)\}\}", one, text)

    guides, pictures = docs.pages()
    written = {product for *_, product in guides}
    if guides:
        values["n_guides"] = f'<div><dt><a href="docs.html">step-by-step guides</a></dt><dd>{len(guides) - 1}</dd></div>'
    values["docs_link"] = '<li><a href="docs.html">Documentation</a></li>' if guides else ""
    for product in PARTS:
        values[f"{product}_docs"] = f'<a href="docs.html#{product}">Documentation</a>' if product in written else ""
    for product, folder in pictures:
        shutil.copytree(folder, out / "img" / f"docs-{product}")
    pages = [(name, title, description, fill((SRC / name).read_text("utf-8"), {}), "") for name, (title, description) in PAGES.items()]
    for name, title, description, body, product in pages + guides:
        full = title if ":" in title else f"{title} | {s['company']}"
        product = product or ABOUT.get(name, "")
        menu = ([("docs.html", "Documentation")] if guides else []) + [("index.html#company", "Company")]
        nav = "\n    ".join(f'<a href="{link.removeprefix(name) or name}">{label}</a>' for link, label in menu)
        subnav = ""
        if product:
            label, home, parts = PARTS[product]
            links = [(f"{home}#{part}", text) for part, text in parts] + ([(f"docs.html#{product}", "Documentation")] if product in written else [])
            subnav = (f'<nav class="parts" aria-label="{label}"><a href="{home}"><b>{label}</b></a>'
                      + "".join(f'<a href="{link.removeprefix(name)}">{text}</a>' for link, text in links) + "</nav>")
        create = {"fabric": signup(), "security": scan_signup()}.get(product, "index.html#products".removeprefix(name))
        page = fill(layout, {"nav": nav, "subnav": subnav, "signup": create,
                             "on_fabric": ' aria-current="true"' if product == "fabric" else "", "on_scanner": ' aria-current="true"' if product == "security" else "",
                             "title": esc(full), "description": esc(description), "body": body,
                             "path": "" if name == "index.html" else name})
        (out / name).write_text(page, "utf-8")
    stamp(out)
    (out / "robots.txt").write_text("User-agent: *\nDisallow: /\n" if s["test"] else f"User-agent: *\nAllow: /\nSitemap: https://{s['domain']}/sitemap.xml\n")
    urls = "".join(f"<url><loc>https://{esc(s['domain'])}/{'' if n == 'index.html' else n}</loc></url>" for n in [p[0] for p in pages + guides] if n not in ("404.html", "signup.html", "cloud-security-signup.html"))
    (out / "sitemap.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')
    print(f"Website written to {out}" + (" (test version)" if s["test"] else ""))


if __name__ == "__main__":
    main()
