"""Web applications: what can be seen from outside. Groups follow the OWASP Top 10 in plain words."""

from __future__ import annotations

import datetime as dt
import re
import secrets as random
import socket
import ssl
from urllib.parse import urljoin, urlsplit

from cryptography import x509

from . import bad, good
from . import check as _check

TLS, HEAD, LEAK, CODE = "Encryption", "Protection in the browser", "Things that should not be public", "Flaws in the application"
MDN = "https://developer.mozilla.org/docs/Web/HTTP/Reference/Headers/"
OWASP = "https://cheatsheetseries.owasp.org/cheatsheets/"


def check(id, title, severity, area, **kw):
    return _check("web-" + id, title, severity, area, provider="web", scope="account", **kw)


# ---- encryption --------------------------------------------------------------------------
def tls_port(p) -> int | None:
    u = urlsplit(p.start)
    return (u.port or 443) if u.scheme == "https" else 443 if u.port in (None, 80) else None


def shake(p, context: ssl.SSLContext):
    from ..web import addresses
    port = tls_port(p)
    if port is None:
        return None, None
    for at in addresses(p.host, port, p.own)[:2]:
        try:
            with socket.create_connection((at, port), timeout=10) as raw, context.wrap_socket(raw, server_hostname=p.host) as s:
                return s.getpeercert(True), s.version()
        except ssl.SSLCertVerificationError as exc:
            raise exc
        except OSError:
            continue
    return None, None


@check("https", "The site is only served over HTTPS", "high", TLS, why="Over plain HTTP, anybody on the same network can read passwords and change pages.",
       fix=["Get a certificate. Let's Encrypt gives them for free, and certbot sets them up.", "Redirect every HTTP address to HTTPS with status 301."], link="https://certbot.eff.org/")
def https(p):
    u = urlsplit(p.start)
    if u.scheme == "http" and tls_port(p) is None:
        yield bad(p.host, "The address you gave uses plain HTTP.")
        return
    if u.port not in (None, 80, 443):
        yield good(p.host)
        return
    try:
        r = p.ask(f"http://{p.host}/")
    except p.Failed as exc:
        if exc.code != "NoAnswer":
            raise
        yield good(p.host)
        return
    to = r.headers.get("location", "")
    yield good(p.host) if r.status in (301, 302, 307, 308) and to.startswith("https://") else bad(p.host, "Plain HTTP answers without sending visitors to HTTPS.")


@check("certificate", "The certificate is valid and has time left", "critical", TLS, why="With a certificate that browsers do not trust, visitors see a warning, or learn to click it away.",
       fix=["Renew the certificate, and check that the server sends the whole chain.", "Set up automatic renewal."], cli="sudo certbot renew", link="https://letsencrypt.org/docs/")
def certificate(p):
    context = ssl.create_default_context()
    context.check_hostname = p.own_name
    try:
        raw, _ = shake(p, context)
    except ssl.SSLCertVerificationError as exc:
        yield bad(p.host, f"Browsers do not accept the certificate: {exc.verify_message}.")
        return
    if raw:
        left = (x509.load_der_x509_certificate(raw).not_valid_after_utc - dt.datetime.now(dt.timezone.utc)).days
        yield bad(p.host, f"The certificate ends in {left} days.") if left < 10 else good(p.host)


@check("old-tls", "Old TLS versions are off", "medium", TLS, why="TLS 1.0 and 1.1 have known weaknesses, and no current browser needs them.",
       fix=["Allow only TLS 1.2 and 1.3 in the web server or load balancer.", "For nginx: ssl_protocols TLSv1.2 TLSv1.3;"], link="https://ssl-config.mozilla.org/")
def old_tls(p):
    import warnings
    accepted = []
    for v, name in ((ssl.TLSVersion.TLSv1, "TLS 1.0"), (ssl.TLSVersion.TLSv1_1, "TLS 1.1")):
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                c.set_ciphers("ALL:@SECLEVEL=0")
                c.minimum_version = c.maximum_version = v
            except (ssl.SSLError, ValueError):
                raise p.Failed("Cannot", "This installation cannot speak old TLS versions, so it cannot try them.") from None
            if shake(p, c)[1]:
                accepted.append(name)
    if tls_port(p) is not None:
        yield bad(p.host, f"Accepts {' and '.join(accepted)}.") if accepted else good(p.host)


@check("hsts", "Browsers are told to always use HTTPS", "medium", TLS, why="Without this header, the first visit can still be caught on plain HTTP.",
       fix=["Make sure that every part of the site works over HTTPS.", "Send Strict-Transport-Security: max-age=31536000. Start with a short time and raise it."], link=MDN + "Strict-Transport-Security")
def hsts(p):
    r = p.home()
    if r.url.startswith("https"):
        m = re.search(r"max-age=\"?(\d+)", r.headers.get("strict-transport-security", ""))
        yield bad(p.host, f"The header only lasts {int(m[1]) // 86400} days." if m else "The header Strict-Transport-Security is missing.") if not m or int(m[1]) < 15_552_000 else good(p.host)


@check("mixed", "Pages load nothing over plain HTTP", "medium", TLS, why="A script loaded over plain HTTP can be changed on the way, and then controls the page.", fix=["Change the addresses in the page to https://."], link="https://developer.mozilla.org/docs/Web/Security/Mixed_content")
def mixed(p):
    hit = {u: r.url for r, page in p.pages() if r.url.startswith("https") for tag, u, rel in page.parts if u.startswith("http://") and (tag != "link" or "stylesheet" in rel)}
    hit |= {f["action"]: r.url for r, page in p.pages() if r.url.startswith("https") for f in page.forms if f["action"].startswith("http://")}
    for u, at in list(hit.items())[:20]:
        yield bad(u, f"Used on {at}.")
    if not hit:
        yield good(p.host)


# ---- headers and cookies ---------------------------------------------------------------------
@check("csp", "A content security policy limits what pages may run", "medium", HEAD, why="It is the second fence against cross-site scripting. An injected script does not run if the policy does not allow it.",
       fix=["Start with Content-Security-Policy-Report-Only: default-src 'self', and look at what it reports.", "Allow what your pages need, without 'unsafe-inline' for scripts, then send it as Content-Security-Policy."], link=MDN + "Content-Security-Policy")
def csp(p):
    v = p.home().headers.get("content-security-policy", "")
    scripts = next((d for n in ("script-src", "default-src") for d in v.lower().split(";") if d.strip().startswith(n + " ")), "")
    if not v or not scripts:
        yield bad(p.host, "The header is missing." if not v else "The policy does not limit scripts.")
    elif "'unsafe-inline'" in scripts and "'nonce-" not in scripts and "'sha256-" not in scripts and "'strict-dynamic'" not in scripts or re.search(r"\s\*(\s|$)", scripts):
        yield bad(p.host, "The policy still allows any inline script or any source.")
    else:
        yield good(p.host)


@check("framing", "Other sites cannot put the pages in a frame", "medium", HEAD, why="Otherwise a hidden frame can make people click on things in your site without knowing.", fix=["Send Content-Security-Policy: frame-ancestors 'self'."], link=MDN + "Content-Security-Policy/frame-ancestors")
def framing(p):
    h = p.home().headers
    yield good(p.host) if "frame-ancestors" in h.get("content-security-policy", "") or h.get("x-frame-options", "").upper() in ("DENY", "SAMEORIGIN") else bad(p.host, "Neither frame-ancestors nor X-Frame-Options is sent.")


@check("sniffing", "Browsers do not guess file types", "low", HEAD, why="Guessing can turn an uploaded picture or text into a script.", fix=["Send X-Content-Type-Options: nosniff."], link=MDN + "X-Content-Type-Options")
def sniffing(p):
    yield good(p.host) if p.home().headers.get("x-content-type-options", "").lower() == "nosniff" else bad(p.host, "The header X-Content-Type-Options is missing.")


@check("cookies", "Cookies are protected", "medium", HEAD, why="Without Secure a cookie can travel over plain HTTP. Without HttpOnly an injected script can steal a sign-in. Without SameSite other sites can act in the visitor's name.",
       fix=["Set Secure, HttpOnly and SameSite=Lax on every cookie for signing in.", "Cookies that scripts have to read cannot have HttpOnly. Accept the finding for those."], link=OWASP + "Session_Management_Cheat_Sheet.html")
def cookies(p):
    seen = {}
    for r, _ in p.pages():
        for c in r.cookies():
            name, attributes = c.split("=", 1)[0].strip()[:100], [a.strip().lower() for a in c.split(";")[1:]]
            lacks = [w for w, there in (("Secure", "secure" in attributes), ("HttpOnly", "httponly" in attributes), ("SameSite", any(a.startswith("samesite=") for a in attributes))) if not there]
            seen[name] = lacks
    for name, lacks in seen.items():
        yield bad(name, f"The cookie {name} has no {', '.join(lacks)}.") if lacks else good(name)


@check("cors", "Other sites cannot read answers in the visitor's name", "high", HEAD, why="A page elsewhere could read what your site shows to a signed-in visitor.", fix=["Compare the Origin header with a fixed list of your own sites.", "Never send back whatever Origin came in together with Access-Control-Allow-Credentials."], link=MDN + "Access-Control-Allow-Origin")
def cors(p):
    odd = f"https://{random.token_hex(6)}.example"
    r = p.ask(p.home().url, headers={"Origin": odd})
    if r.headers.get("access-control-allow-origin") == odd:
        with_cookies = r.headers.get("access-control-allow-credentials", "").lower() == "true"
        yield bad(p.host, "Every site may read the answers" + (", with the visitor's cookies." if with_cookies else "."))
    else:
        yield good(p.host)


# ---- leaks --------------------------------------------------------------------------------------
FILES = [("/.git/HEAD", r"^ref: refs/|^[0-9a-f]{40}\s*$", "the whole source code"), ("/.svn/entries", r"^\d+\s*$", "source code"), ("/.env", r"(?m)^[A-Z][A-Z0-9_]{2,}=", "passwords and keys"), ("/.env.local", r"(?m)^[A-Z][A-Z0-9_]{2,}=", "passwords and keys"),
         ("/.env.production", r"(?m)^[A-Z][A-Z0-9_]{2,}=", "passwords and keys"), ("/wp-config.php.bak", r"DB_PASSWORD", "the database password"), ("/wp-config.php~", r"DB_PASSWORD", "the database password"), ("/config.php.bak", r"<\?php", "source code"),
         ("/backup.sql", r"(?i)(create table|insert into|mysqldump|postgresql database dump)", "the database"), ("/dump.sql", r"(?i)(create table|insert into|mysqldump|postgresql database dump)", "the database"),
         ("/database.sql", r"(?i)(create table|insert into|mysqldump|postgresql database dump)", "the database"), ("/.aws/credentials", r"aws_access_key_id", "cloud keys"), ("/id_rsa", r"BEGIN .*PRIVATE KEY", "a private key"),
         ("/.htpasswd", r"(?m)^[^:\s]+:(\$|\{SHA)", "passwords"), ("/phpinfo.php", r"phpinfo\(\)|PHP Version", "details of the server"), ("/info.php", r"phpinfo\(\)|PHP Version", "details of the server"),
         ("/server-status", r"Apache Server Status", "the requests of other visitors"), ("/actuator/env", r"\"propertySources\"", "the application's settings"), ("/actuator/heapdump", r"^JAVA PROFILE", "the application's memory"),
         ("/debug/pprof/", r"Types of profiles available", "the application's inner workings"), ("/.DS_Store", r"^\x00\x00\x00\x01Bud1", "names of files"), ("/elmah.axd", r"Error Log for", "error reports")]


@check("files", "No private files can be downloaded", "critical", LEAK, why="Robots try these addresses on every site all day. A file with passwords is found within hours.",
       fix=["Delete the file from the web folder, or block it in the web server.", "Change every password and key that was in it, because others may have it already.", "Publish only the built site, not the whole project folder."])
def files(p):
    found = False
    for path, looks, what in FILES:
        r = p.ask(urljoin(p.start, path))
        if r.status == 200 and re.search(looks, r.text[:200_000]) and not (r.html and path.endswith((".env", ".sql", "HEAD"))):
            found = True
            yield bad(path, f"Everybody can download it. It contains {what}.")
    if not found:
        yield good(p.host)


@check("listing", "Folders do not list their files", "medium", LEAK, why="A list leads straight to backups, uploads and forgotten files.", fix=["Turn listing off: autoindex off for nginx, Options -Indexes for Apache."])
def listing(p):
    folders = {urlsplit(u).path.rsplit("/", 1)[0] + "/" for _, page in p.pages() for _, u, _ in page.parts if p.same(u)} - {"/"}
    hit = [f for f in sorted(folders)[:8] if (r := p.ask(urljoin(p.start, f))).status == 200 and re.search(r"<title>(Index of /|Directory listing for)", r.text, re.I)]
    for f in hit:
        yield bad(f, "The folder shows a list of its files.")
    if not hit:
        yield good(p.host)


@check("versions", "The server does not tell its exact version", "low", LEAK, why="It saves an attacker the work of finding out which known flaws fit.", fix=["Set server_tokens off for nginx, ServerTokens Prod for Apache, expose_php = Off for PHP."])
def versions(p):
    h = p.home().headers
    said = [f"{k}: {h[k]}" for k in ("server", "x-powered-by", "x-aspnet-version", "x-aspnetmvc-version", "x-generator") if re.search(r"\d+\.\d", h.get(k, ""))]
    yield bad(p.host, f"Says {'; '.join(said)[:200]}.") if said else good(p.host)


ERRORS = r"Traceback \(most recent call last\)|at [\w$.]+\([\w$]+\.java:\d+\)|Whoops, looks like something went wrong|<b>(Fatal error|Warning|Parse error)</b>:.* on line <b>\d+|DEBUG = True|System\.\w+Exception:|Werkzeug Debugger|<title>Action Controller: Exception"


@check("errors", "Error pages keep inner details to themselves", "medium", LEAK, why="Error reports show file names, queries and sometimes passwords.", fix=["Turn off debug mode on the live site.", "Show a simple error page, and write the details to a log."])
def errors(p):
    hit = next((r.url for r in [p.missing_page()] + [r for r, _ in p.pages()] if re.search(ERRORS, r.text)), None)
    yield bad(p.host, f"{urlsplit(hit).path} shows an error report from inside the application.") if hit else good(p.host)


@check("trace", "The TRACE method is off", "low", LEAK, why="TRACE sends back everything the browser sent, and has no use on a live site.", fix=["Turn it off: TraceEnable Off for Apache."])
def trace(p):
    mark = random.token_hex(6)
    try:
        r = p.ask(urljoin(p.start, "/"), "TRACE", {"X-Scan": mark})
    except p.Failed as exc:
        if exc.code != "NoAnswer":
            raise
        yield good(p.host)
        return
    yield bad(p.host, "The server answers TRACE requests.") if r.status == 200 and mark in r.text else good(p.host)


# ---- flaws ------------------------------------------------------------------------------------------
@check("xss", "Values from the address are not put into the page as code", "high", CODE, why="With a prepared link, an attacker can run a script in your visitor's browser, and act as them. This is called cross-site scripting.",
       fix=["Escape every value when it is put into a page. Most template engines do this by default, so look for places where that was turned off.", "Add a content security policy as a second fence."], link=OWASP + "Cross_Site_Scripting_Prevention_Cheat_Sheet.html")
def xss(p):
    probes = p.probes()
    for url, name in probes:
        mark = "sf" + random.token_hex(4)
        r = p.tried(url, name, f"{mark}'\"><{mark}>")
        where = f"{urlsplit(url).path}?{name}="
        yield bad(where, f"The value of {name} comes back in the page without being escaped.") if r.html and f"<{mark}>" in r.text else good(where)


SQL = r"You have an error in your SQL syntax|valid MySQL result|PG::SyntaxError|unterminated quoted string at or near|syntax error at or near \"|ORA-0(0933|1756|0921)|Unclosed quotation mark after the character string|SQLite3?::(SQLException|query)|sqlite3\.OperationalError|SQLSTATE\[(42000|HY000)\]|quoted string not properly terminated"


@check("sql", "Values from the address do not reach the database as commands", "critical", CODE, why="With SQL injection, an attacker can read and change the whole database.",
       fix=["Use parameters (prepared statements) in every query, and never put values into the text of a query.", "Look for the same pattern in the rest of the code.", "Check the logs for signs that somebody used it."], link=OWASP + "SQL_Injection_Prevention_Cheat_Sheet.html")
def sql(p):
    for url, name in p.probes():
        where = f"{urlsplit(url).path}?{name}="
        before, after = p.tried(url, name, "1"), p.tried(url, name, "1'")
        yield bad(where, f"A quote in {name} causes a database error.") if re.search(SQL, after.text) and not re.search(SQL, before.text) else good(where)


@check("redirect", "The site does not send visitors wherever a link says", "medium", CODE, why="Attackers use such links to make a fake sign-in page look like yours.", fix=["Only redirect to addresses inside your site, or to a fixed list."], link=OWASP + "Unvalidated_Redirects_and_Forwards_Cheat_Sheet.html")
def redirect(p):
    for url, name in p.probes():
        if re.search(r"url|next|return|redirect|goto|dest|continue|target", name, re.I):
            r = p.tried(url, name, "https://example.org/")
            where = f"{urlsplit(url).path}?{name}="
            yield bad(where, f"The value of {name} can send visitors to any site.") if r.status in (301, 302, 303, 307, 308) and r.headers.get("location", "").startswith("https://example.org") else good(where)


@check("forms", "Forms that change something carry a secret token", "medium", CODE, why="Without it, another site can send the form in your visitor's name. This is called cross-site request forgery. The check looks for a field with a usual name, so it can miss other protections. Accept the finding if yours is protected.",
       fix=["Turn on the protection of your framework, which adds a hidden token to each form.", "Set SameSite=Lax on the sign-in cookie."], link=OWASP + "Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html")
def forms(p):
    seen = {}
    for r, page in p.pages():
        for f in page.forms:
            if f["method"] == "post" and p.same(f["action"]) and f["fields"]:
                seen[urlsplit(f["action"]).path or "/"] = any(re.search(r"csrf|xsrf|token|nonce|authenticity|__RequestVerification|_wpnonce|captcha", n, re.I) for n in f["fields"])
    for path, safe in seen.items():
        yield good(path) if safe else bad(path, "The form has no field that looks like a token.")


LIBRARIES = [("jQuery", r"jquery[.-](?:min[.-])?v?(\d+\.\d+(?:\.\d+)?)|jquery/(\d+\.\d+\.\d+)", r"jQuery (?:JavaScript Library )?v(\d+\.\d+\.\d+)", (3, 5, 0)), ("Bootstrap", r"bootstrap[@/.-]v?(\d+\.\d+\.\d+)", r"Bootstrap v(\d+\.\d+\.\d+)", (4, 3, 1)),
             ("AngularJS", r"angular(?:js)?[@/.-]v?(1\.\d+\.\d+)", r"AngularJS v(1\.\d+\.\d+)", (2, 0, 0)), ("Lodash", r"lodash(?:\.js)?[@/.-]v?(\d+\.\d+\.\d+)", r"@license\s+Lodash[^*]{0,80}(\d+\.\d+\.\d+)", (4, 17, 21)),
             ("Moment.js", r"moment(?:\.js)?[@/.-]v?(\d+\.\d+\.\d+)", r"//! version : (\d+\.\d+\.\d+)", (2, 29, 4)), ("Handlebars", r"handlebars(?:\.js)?[@/.-]v?(\d+\.\d+\.\d+)", r"handlebars v(\d+\.\d+\.\d+)", (4, 7, 7)),
             ("DOMPurify", r"dompurify[@/.-]v?(\d+\.\d+\.\d+)", r"DOMPurify (\d+\.\d+\.\d+)", (3, 1, 3))]


@check("libraries", "JavaScript libraries have no well-known flaws", "medium", CODE, why="The flaws of old library versions are public, and some can be used through your pages. Only the most common libraries are recognised.",
       fix=["Update the library, and test the pages that use it.", "Remove it if a current browser can do the same by itself."], link="https://owasp.org/www-project-top-ten/")
def libraries(p):
    seen: dict[str, str] = {}
    for _, page in p.pages():
        for u, _ in page.scripts:
            seen.setdefault(u, "")
    for u in list(seen)[:12]:
        text = ""
        if p.same(u):
            try:
                text = p.ask(u).text[:4000]
            except p.Failed:
                pass
        for name, by_name, by_text, safe in LIBRARIES:
            m = re.search(by_name, u, re.I) or re.search(by_text, text)
            if m:
                v = next(g for g in m.groups() if g)
                old = tuple(map(int, (v + ".0.0").split(".")[:3])) < safe
                yield bad(u, f"{name} {v} has known flaws. " + ("It gets no more updates." if name == "AngularJS" else f"They are fixed in {'.'.join(map(str, safe))}."), name) if old else good(u, name)


@check("integrity", "Scripts from other sites are pinned", "low", CODE, why="If the other site is broken into, its changed script runs in your pages.", fix=["Add integrity and crossorigin to the script tag, or keep a copy on your own site.", "Scripts that change by design, such as analytics, cannot be pinned. Accept the finding for those."], link="https://developer.mozilla.org/docs/Web/Security/Subresource_Integrity")
def integrity(p):
    seen = {u: bool(a.get("integrity")) for _, page in p.pages() for u, a in page.scripts if not p.same(u) and u.startswith("http")}
    for u, safe in seen.items():
        yield good(u) if safe else bad(u, "Loaded from another site without an integrity value.", urlsplit(u).hostname or u)
