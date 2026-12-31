"""Web applications, against a small site with every flaw, and the refusals that keep the scanner from being misused."""

import html
import http.server
import socket
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from scanlab import ScanLab

from scanfabric import web
from scanfabric.providers import Failed, Problem

TOKEN = "a" * 40
ASKED = []


class Site(http.server.BaseHTTPRequestHandler):
    server_version, sys_version, safe = "Apache/2.4.1", "", False

    def log_message(self, *a):
        pass

    def do_TRACE(self):
        self.send_response(405 if self.safe else 200)
        self.end_headers()
        if not self.safe:
            self.wfile.write(str(self.headers).encode())

    def do_GET(self):
        ASKED.append(self.path)
        u, q = urlsplit(self.path), {k: v[0] for k, v in parse_qs(self.path.partition("?")[2]).items()}
        status, more, kind = 200, [], "text/html"
        show = html.escape if self.safe else str
        if u.path == f"/.well-known/scanfabric-{TOKEN[:16]}.txt":
            text, kind = TOKEN, "text/plain"
        elif u.path == "/":
            text = "<a href='/search?q=hi'>s</a><a href='/item?id=1'>i</a><a href='/go?next=/a'>g</a><a href='/logout'>x</a><a href='https://other.example/'>o</a><form method=post action=/save><input name=email></form>" \
                   "<script src='https://cdn.example/jquery-1.12.4.min.js'></script><img src='/files/a.png'><img src='http://cdn.example/x.png'>"
            if self.safe:
                text = "<a href='/search?q=hi'>s</a><a href='/item?id=1'>i</a><form method=post action=/save><input name=csrf_token></form>"
                more = [("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; script-src 'self'; object-src 'none'"), ("X-Content-Type-Options", "nosniff")]
            else:
                more = [("Set-Cookie", "session=1"), ("Access-Control-Allow-Origin", self.headers.get("Origin", "*")), ("Access-Control-Allow-Credentials", "true")]
        elif u.path == "/search":
            text = f"<p>You looked for {show(q.get('q', ''))}</p>"
        elif u.path == "/item":
            text = "sqlite3.OperationalError: unrecognized token" if "'" in q["id"] and not self.safe else "<p>item</p>"
        elif u.path == "/go" and not self.safe:
            status, text, more = 302, "", [("Location", q["next"])]
        elif u.path == "/.env" and not self.safe:
            text, kind = "DB_PASSWORD=x\n", "text/plain"
        elif u.path == "/files/" and not self.safe:
            text = "<title>Index of /files</title>"
        else:
            status, text = 404, "no" if self.safe else "Traceback (most recent call last)"
        self.send_response(status)
        for k, v in [("Content-Type", kind), *more]:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(text.encode())


@pytest.fixture
def site(monkeypatch):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: real("127.0.0.1" if host == "shop.test" else host, port, *a, **k))
    monkeypatch.setattr(web, "PAUSE", 0)
    monkeypatch.setattr(web.dns.resolver, "resolve", lambda *a, **k: (_ for _ in ()).throw(web.dns.exception.Timeout()))
    ASKED.clear()
    Site.safe, Site.server_version = False, "Apache/2.4.1"
    yield f"http://shop.test:{s.server_port}/"
    s.shutdown()


def test_site(site, tmp_path):
    lab = ScanLab(tmp_path)
    config, _ = web.clean({"url": site}, {}, True)
    tid = lab.target("web", config, token=TOKEN)
    s = lab.scan(tid)
    assert s["status"] == "done", s["error"]
    found = lab.found(tid)
    assert not lab.errors(tid)
    want = {f"web-{x}" for x in "https csp framing sniffing cookies cors files listing versions errors trace xss sql redirect forms libraries integrity".split()}
    assert want <= set(found), want - set(found)
    assert found["web-files"] == {"/.env"} and found["web-xss"] == {"/search?q="} and found["web-sql"] == {"/item?id="}
    assert "/logout" not in ASKED and len(ASKED) < web.REQUESTS
    Site.safe, Site.server_version = True, "Apache"
    lab.scan(tid)
    assert set(lab.found(tid)) == {"web-https"}, lab.found(tid)


def test_no_proof_no_scan(site, tmp_path):
    lab = ScanLab(tmp_path)
    config, _ = web.clean({"url": site}, {}, True)
    s = lab.scan(lab.target("web", config, token="b" * 40))
    assert s["status"] == "failed" and "proof" in s["error"]
    assert all(".well-known" in p for p in ASKED)


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:10.0.0.1", "100.64.0.1", "0.0.0.0", "fd00::1", "64:ff9b::a9fe:a9fe", "2002:a00:1::1", "224.0.0.1"])
def test_inside_addresses_are_refused(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (address, 80))])
    with pytest.raises(Failed) as e:
        web.fetch("http://customer.example/", False)
    assert e.value.code == "Inside"


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost/", "https://user:pw@a.example/", "ftp://a.example/", "http://[::1]/", "https://a.example:22/", "", "http://0x7f.1/"])
def test_addresses_that_are_not_sites(url):
    with pytest.raises(Problem):
        web.clean({"url": url}, {}, False)
