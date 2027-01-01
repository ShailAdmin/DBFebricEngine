"""Web applications, looked at from outside, the way a visitor sees them.

Nothing is sent to an address before its owner proved that it is theirs, and the proof is looked for again before every
scan. Only GET, HEAD, OPTIONS and TRACE requests are made, slowly and not many of them."""

from __future__ import annotations

import http.client
import ipaddress
import re
import secrets as random
import socket
import ssl
import threading
import time
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import dns.exception
import dns.resolver

from .providers import Failed, Place, Problem

FIELDS = ("url",)
SECRETS: tuple = ()
AGENT = "ComplianceAndSecurity/1.0 (security scan that the owner of this site asked for)"
PAGES, REQUESTS, PAUSE, BODY = 25, 220, 0.12, 600_000
AVOID = re.compile(r"(log|sign)-?_?(out|off)|delete|remove|unsubscribe|cancel|destroy|logout|purge|reset|checkout|cart|buy|pay", re.I)


def clean(c: dict, secrets: dict, own: bool) -> tuple[dict, dict]:
    raw = str(c.get("url") or "").strip()
    u = urlsplit(raw if "://" in raw else "https://" + raw)
    try:
        port = u.port
    except ValueError:
        port = -1
    host = (u.hostname or "").rstrip(".")
    try:
        host = host.encode("idna").decode()
    except UnicodeError:
        host = ""
    if u.scheme not in ("http", "https") or not re.fullmatch(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,61}", host) or port == -1 or u.username or u.password:
        raise Problem("Enter the address of the site with its domain name, such as https://shop.example.com.")
    if port not in (None, 80, 443) and not own and not 1024 <= port <= 65535:
        raise Problem("This port cannot be scanned.")
    return {"url": f"{u.scheme}://{host}{f':{port}' if port else ''}{u.path or '/'}", "host": host}, {}


# ---- requests ------------------------------------------------------------------------
class Answer:
    def __init__(self, url: str, status: int, headers: list[tuple[str, str]], body: bytes):
        self.url, self.status, self.all, self.raw = url, status, headers, body
        self.headers = {k.lower(): v for k, v in reversed(headers)}
        self.text = body.decode("utf-8", "replace")

    def cookies(self) -> list[str]:
        return [v for k, v in self.all if k.lower() == "set-cookie"]

    @property
    def html(self) -> bool:
        return "html" in self.headers.get("content-type", "")


def addresses(host: str, port: int, inside: bool) -> list[str]:
    """Where a name leads. Addresses inside a network are refused, so that nobody scans our own servers through us."""
    try:
        found = list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except OSError:
        raise Failed("NoAnswer", f"The name {host} was not found.") from None
    for a in found:
        ip = ipaddress.ip_address(a.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        carries_v4 = ip.version == 6 and (ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/32"))
        if not inside and (not ip.is_global or ip.is_multicast or carries_v4) or ip.is_link_local:
            raise Failed("Inside", "This name leads to an address inside a network. Only sites on the internet can be scanned.")
    return found


def lenient() -> ssl.SSLContext:
    """Reads sites with a bad certificate too. A check of its own reports the certificate."""
    c = ssl.create_default_context()
    c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
    return c


def fetch(url: str, inside: bool, method: str = "GET", headers: dict | None = None, most: int = BODY) -> Answer:
    """One request, straight to an address that was looked at first, so that the name cannot change in between."""
    u = urlsplit(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    last: Exception | None = None
    for at in addresses(u.hostname or "", port, inside)[:3]:
        try:
            sock = socket.create_connection((at, port), timeout=10)
        except OSError as exc:
            last = exc
            continue
        try:
            sock.settimeout(15)
            if u.scheme == "https":
                sock = lenient().wrap_socket(sock, server_hostname=u.hostname)
            c = http.client.HTTPConnection(u.hostname or "", port, timeout=15)
            c.sock = sock
            c.request(method, (u.path or "/") + (f"?{u.query}" if u.query else ""), headers={"User-Agent": AGENT, "Accept": "*/*", "Connection": "close", **(headers or {})})
            r = c.getresponse()
            return Answer(url, r.status, r.getheaders(), r.read(most))
        except (OSError, http.client.HTTPException, ValueError) as exc:
            last = exc
        finally:
            sock.close()
    raise Failed("NoAnswer", f"{u.hostname} did not answer on port {port} ({type(last).__name__}).")


# ---- proof ----------------------------------------------------------------------------
def proof(host: str, token: str) -> dict:
    return {"record": f"_scanfabric.{host}", "value": f"scanfabric={token}", "file": f"/.well-known/scanfabric-{token[:16]}.txt", "content": token}


def proven(config: dict, token: str, own: bool) -> bool:
    """Whether the DNS record or the file is there now."""
    want = proof(config["host"], token)
    try:
        for r in dns.resolver.resolve(want["record"], "TXT", lifetime=8):
            if b"".join(r.strings).decode("ascii", "replace").strip() == want["value"]:
                return True
    except (dns.exception.DNSException, OSError):
        pass
    try:
        r = fetch(urljoin(config["url"], want["file"]), own, most=300)
        return r.status == 200 and r.text.strip() == token
    except Failed:
        return False


def test(*_: object) -> dict:
    return {"accounts": [], "unreachable": []}


# ---- looking ------------------------------------------------------------------------------
class Page(HTMLParser):
    def __init__(self, base: str, text: str):
        super().__init__()
        self.base, self.links, self.scripts, self.forms, self.parts = base, [], [], [], []
        try:
            self.feed(text)
        except (AssertionError, ValueError):
            pass

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        try:
            if tag == "a" and a.get("href"):
                self.links.append(urljoin(self.base, a["href"]))
            elif tag == "script" and a.get("src"):
                self.scripts.append((urljoin(self.base, a["src"]), a))
            elif tag == "form":
                self.forms.append({"action": urljoin(self.base, a.get("action") or ""), "method": (a.get("method") or "get").lower(), "fields": [], "password": False})
            elif tag in ("input", "textarea", "select") and self.forms:
                if a.get("name"):
                    self.forms[-1]["fields"].append(a["name"])
                self.forms[-1]["password"] |= a.get("type") == "password"
            if tag in ("img", "iframe", "link", "script", "video", "audio", "source"):
                self.parts.append((tag, urljoin(self.base, a.get("src") or a.get("href") or ""), a.get("rel") or ""))
        except ValueError:  # an address that cannot be read
            pass


class WebPlace(Place):
    def __init__(self, config: dict, own: bool):
        super().__init__(config["host"], config["host"], "web", ("account",))
        self.start, self.host, self.own, self.count = config["url"], config["host"], own, 0
        self.own_name = config.get("own_name", True)  # false when the name belongs to the cloud, and no certificate can be for it
        self.gate = threading.Lock()

    def same(self, url: str) -> bool:
        u, s = urlsplit(url), urlsplit(self.start)
        return u.scheme in ("http", "https") and u.hostname == self.host and (u.port in (None, 80, 443) if s.port in (None, 80, 443) else u.port == s.port)

    def ask(self, url: str, method: str = "GET", headers: dict | None = None) -> Answer:
        if not self.same(url):
            raise Failed("Elsewhere", "This address belongs to another site.")

        def go():
            with self.gate:  # one at a time, with a pause
                if self.count >= REQUESTS:
                    raise Failed("Enough", "The scan reached its limit of requests for one site.")
                self.count += 1
                time.sleep(PAUSE)
                return fetch(url, self.own, method, headers)
        return self.once((method, url, str(headers)), go)

    def home(self) -> Answer:
        """The first page, after following redirects within the site."""
        def go():
            at = self.start
            for _ in range(6):
                r = self.ask(at)
                to = r.headers.get("location")
                if r.status not in (301, 302, 303, 307, 308) or not to:
                    return r
                at = urljoin(at, to)
                if not self.same(at):
                    raise Failed("Elsewhere", f"The site sends visitors to {urlsplit(at).hostname}. Add that address as its own web application.")
            raise Failed("Loop", "The site redirects in circles.")
        return self.once("home", go)

    def pages(self) -> list[tuple[Answer, Page]]:
        """Some pages of the site, found by following its links."""
        def go():
            first = self.home()
            out, todo, seen = [], [first.url], set()
            while todo and len(out) < PAGES:
                url = todo.pop(0).split("#")[0]
                shape = re.sub(r"\d+", "0", url.split("?")[0]) + "?" + "&".join(sorted(k for k, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)))
                if shape in seen or not self.same(url) or url != first.url and AVOID.search(url) or re.search(r"\.(jpe?g|png|gif|webp|svg|pdf|zip|mp4|ico|css|js|woff2?)$", urlsplit(url).path, re.I):
                    continue
                seen.add(shape)
                try:
                    r = self.ask(url)
                except Failed as exc:
                    if exc.code == "Enough":
                        break
                    continue
                if r.html and r.status < 400:
                    page = Page(url, r.text)
                    out.append((r, page))
                    todo += page.links
            return out
        return self.once("pages", go)

    def probes(self) -> list[tuple[str, str]]:
        """Addresses with a value that could be tried out: (address without the value, name of the value)."""
        out = {}
        for _, page in self.pages():
            for link in page.links:
                if self.same(link) and not AVOID.search(link):
                    q = parse_qsl(urlsplit(link).query, keep_blank_values=True)
                    for name, _ in q:
                        out.setdefault((urlsplit(link).path, name), (link, name))
            for f in page.forms:
                if f["method"] == "get" and self.same(f["action"]) and not AVOID.search(f["action"]) and not f["password"]:
                    for name in f["fields"]:
                        out.setdefault((urlsplit(f["action"]).path, name), (f["action"].split("?")[0] + "?" + urlencode({n: "1" for n in f["fields"]}), name))
        return list(out.values())[:25]

    def tried(self, url: str, name: str, value: str) -> Answer:
        u = urlsplit(url)
        q = [(k, value if k == name else v) for k, v in parse_qsl(u.query, keep_blank_values=True)]
        return self.ask(u._replace(query=urlencode(q), fragment="").geturl())

    def missing_page(self) -> Answer:
        return self.once("missing", lambda: self.ask(urljoin(self.start, f"/{random.token_hex(8)}")))


def places(config: dict, secrets: dict, external_id: str, own: bool, limit: int | None = None):
    if not config["sure"] and not proven(config, config["token"], own):
        raise Problem("The proof that this site is yours was not found any more, so nothing was scanned. Put the DNS record or the file back.")

    def enter():
        p = WebPlace(config, own)
        try:
            p.home()
        except Failed as exc:
            raise Problem(str(exc)) from None
        return [p]
    return [(config["host"], config["host"], enter)]
