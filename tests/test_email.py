"""Email notifications, against a real SMTP server in this process and a stand-in for Microsoft 365."""

import datetime as dt
import json
import socket
import sqlite3
import ssl
import threading
import time
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from dbfabric import notify, security, sso, store
from dbfabric.app import create_app

HEAD = {"X-DBFabric": "1"}
ALL = [e["id"] for e in notify.EVENTS]


class Inbox:
    def __init__(self):
        self.mails, self.answer = [], "250 OK"

    async def handle_DATA(self, _server, _session, envelope):
        if self.answer.startswith("250"):
            self.mails.append((envelope.rcpt_tos, message_from_bytes(envelope.content, policy=policy.default)))
        return self.answer

    async def handle_RCPT(self, _server, _session, envelope, address, _options):
        if address.startswith("nobody"):
            return "550 No such person"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    def wait(self, n, seconds=10):
        end = time.monotonic() + seconds
        while len(self.mails) < n and time.monotonic() < end:
            time.sleep(0.02)
        assert len(self.mails) == n, [m["Subject"] for _, m in self.mails]
        return self.mails


@pytest.fixture
def cert(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1).not_valid_before(now - dt.timedelta(1))
            .not_valid_after(now + dt.timedelta(1)).add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
            .add_extension(x509.BasicConstraints(True, None), True).sign(key, hashes.SHA256()))
    file = tmp_path / "cert.pem"
    file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()) + made.public_bytes(serialization.Encoding.PEM))
    return file


def smtp(**options):
    inbox = Inbox()
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        inbox.port = free.getsockname()[1]
    c = Controller(inbox, hostname="127.0.0.1", port=inbox.port, **options)
    c.start()
    inbox.stop = c.stop
    return inbox


@pytest.fixture
def inbox():
    box = smtp()
    yield box
    box.stop()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DBFABRIC_DATA", str(tmp_path / "data"))
    s = store.Store()
    security.create_user(s, "boss", "boss password", "admin")
    with TestClient(create_app(s), headers=HEAD) as c:
        c.store = s
        c.post("/internal/login", json={"username": "boss", "password": "boss password"})
        yield c


def config(inbox, **more):
    return {"enabled": True, "method": "smtp", "host": "localhost", "port": inbox.port, "security": "none", "from_address": "fabric@example.com",
            "public_url": "https://data.example.com/", "recipients": [{"address": "asha@example.com", "events": ALL}], **more}


def turn_on(client, inbox, **more):
    r = client.put("/internal/email", json=config(inbox, **more))
    assert r.status_code == 200, r.text
    return r.json()


def databases(client, tmp_path):
    db = sqlite3.connect(tmp_path / "a.db")
    db.executescript("CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT); INSERT INTO people VALUES (1,'x'),(2,'y')")
    db.close()
    return [client.post("/internal/connections", json={"name": n, "engine": "sqlite", "config": {"path": str(tmp_path / f"{n}.db"), "create": True}}).json()["id"] for n in ("a", "b")]


def migration(client, a, b, table="people", name="Copy <b>people</b>"):
    r = client.post("/internal/migrations", json={"name": name, "source_id": a, "target_id": b, "spec": {"tables": [{"source": table, "target": table, "mode": "append"}]}})
    return r.json()["id"]


def text(mail):
    return mail.get_body(("plain",)).get_content()


def test_migration_results_are_emailed(client, inbox, tmp_path):
    a, b = databases(client, tmp_path)
    turn_on(client, inbox, recipients=[{"address": "asha@example.com", "events": ["run_done", "run_failed"]}, {"address": "ravi@example.com", "events": ["run_failed"]}])
    mid = migration(client, a, b)
    client.post(f"/internal/migrations/{mid}/run")
    to, mail = inbox.wait(1)[0]
    assert to == ["asha@example.com"] and mail["To"] == "asha@example.com" and mail["Subject"] == "[DB Fabric] Migration Copy <b>people</b> finished"
    assert "Rows written: 2" in text(mail) and "Started by: boss" in text(mail) and f"https://data.example.com/migrations/{mid}" in text(mail)
    page = mail.get_body(("html",)).get_content()
    assert "<b>people</b> finished" not in page and "&lt;b&gt;people" in page
    client.post(f"/internal/migrations/{mid}/run")  # the same rows again, so the key is taken
    for to, mail in inbox.wait(3)[1:]:
        assert len(to) == 1 and mail["Subject"].endswith("failed") and "UNIQUE" in text(mail)


def test_database_messages_can_be_left_out(client, inbox, tmp_path):
    a, b = databases(client, tmp_path)
    turn_on(client, inbox, details=False, recipients=[{"address": "asha@example.com", "events": ["run_failed"]}])
    mid = migration(client, a, b, table="nothing_here")
    client.post(f"/internal/migrations/{mid}/run")
    body = text(inbox.wait(1)[0][1])
    assert "Open the run in DB Fabric" in body and "no longer" not in body and "problems" not in body


def test_a_run_cut_short_by_a_restart_is_reported(client, inbox, tmp_path):
    a, b = databases(client, tmp_path)
    mid = migration(client, a, b)
    turn_on(client, inbox)
    client.store.run("INSERT INTO runs(migration_id, status, created, started, tables) VALUES (?,'running',1,1,'[]')", mid)
    with TestClient(create_app(client.store), headers=HEAD):
        assert "restarted" in text(inbox.wait(1)[0][1])


def test_changes_are_emailed(client, inbox, tmp_path):
    turn_on(client, inbox)
    a, b = databases(client, tmp_path)
    mid = migration(client, a, b, name="M")
    client.put(f"/internal/migrations/{mid}", json={"name": "M", "source_id": a, "target_id": b, "spec": {"tables": [{"source": "people"}]}})
    client.delete(f"/internal/migrations/{mid}")
    e = {"name": "People", "method": "GET", "path": "/people", "connection_id": a, "spec": {"mode": "table", "table": "people", "fields": [{"column": "id"}], "result": "list", "public": True}}
    eid = client.post("/internal/endpoints", json=e).json()["id"]
    client.put(f"/internal/endpoints/{eid}", json=e)
    key = client.post("/internal/keys", json={"name": "App"}).json()
    client.delete(f"/internal/keys/{key['id']}")
    client.delete(f"/internal/endpoints/{eid}")
    user = client.post("/internal/users", json={"username": "rita", "role": "reader"}).json()
    client.put(f"/internal/users/{user['id']}", json={"role": "admin", "disabled": True})
    reset = client.post(f"/internal/users/{user['id']}/reset").json()
    client.delete(f"/internal/users/{user['id']}")
    client.delete(f"/internal/connections/{b}")
    mails = inbox.wait(16)
    subjects = [m["Subject"].removeprefix("[DB Fabric] ") for _, m in mails]
    assert subjects == ["Database connection added: a", "Database connection added: b", "Migration created: M", "Migration changed: M", "Migration deleted: M",
                        "API endpoint created: People (GET /api/people)", "API endpoint changed: People (GET /api/people)", "API key created: App", "API key revoked: App",
                        "API endpoint deleted: People (GET /api/people)", "User added as reader: rita", "Role changed from reader to admin: rita", "User turned off: rita",
                        "Password reset: rita", "User deleted: rita", "Database connection deleted: b"]
    everything = "".join(m.as_string() for _, m in mails)
    for secret in (user["password"], reset["password"], key["key"]):
        assert secret not in everything
    assert all("Changed by: boss" in text(m) for _, m in mails)


def test_a_failing_endpoint_is_emailed_once_an_hour(client, inbox, tmp_path):
    a, _ = databases(client, tmp_path)
    e = {"name": "People", "method": "GET", "path": "/people", "connection_id": a, "spec": {"mode": "table", "table": "people", "fields": [{"column": "id"}], "result": "list", "public": True}}
    client.post("/internal/endpoints", json=e)
    turn_on(client, inbox)
    assert client.get("/api/people").status_code == 200 and client.get("/api/people?limit=x").status_code == 400
    db = sqlite3.connect(tmp_path / "a.db")
    db.execute("DROP TABLE people")
    db.close()
    assert [client.get("/api/people").status_code for _ in range(3)] == [502] * 3
    assert "status 502" in text(inbox.wait(1)[0][1])
    time.sleep(0.2)
    inbox.wait(1)


def test_retries_and_refusals(client, inbox):
    turn_on(client, inbox, recipients=[{"address": a, "events": ["keys"]} for a in ("asha@example.com", "nobody@example.com")])
    inbox.answer = "451 Busy"
    client.post("/internal/keys", json={"name": "App"})

    def rows(ready):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            found = {r["recipient"].split("@")[0]: r for r in client.get("/internal/email/log").json()}
            if ready(found):
                return found
            time.sleep(0.02)
        raise AssertionError(found)
    found = rows(lambda f: all(r["attempts"] for r in f.values()))
    assert found["nobody"]["status"] == "failed" and "No such person" in found["nobody"]["error"]
    assert found["asha"]["status"] == "queued" and "Busy" in found["asha"]["error"]
    inbox.answer = "250 OK"
    turn_on(client, inbox)  # saving tries again at once
    assert rows(lambda f: f["asha"]["status"] == "sent")["asha"]["error"] is None
    inbox.wait(1)


def test_gives_up_after_the_last_try(client, inbox, monkeypatch):
    monkeypatch.setattr(notify, "RETRY_AFTER", [0, 0])
    turn_on(client, inbox)
    inbox.answer = "451 Busy"
    client.post("/internal/keys", json={"name": "App"})
    end = time.monotonic() + 10
    while (row := client.get("/internal/email/log").json()[0])["status"] != "failed" and time.monotonic() < end:
        time.sleep(0.02)
    assert row["status"] == "failed" and row["attempts"] == 3


def test_nothing_is_sent_when_off(client, inbox):
    turn_on(client, inbox, enabled=False)
    client.post("/internal/keys", json={"name": "App"})
    assert client.get("/internal/email/log").json() == []


@pytest.mark.parametrize("mode", ["starttls", "tls"])
def test_encrypted_with_sign_in(client, cert, monkeypatch, mode):
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert)

    def check(_server, _session, _envelope, _mechanism, data):
        return AuthResult(success=(data.login, data.password) == (b"me", b"pw"), handled=False)
    plain = {"authenticator": check, "auth_required": True}
    if mode == "starttls":
        box = smtp(tls_context=context, require_starttls=True, **plain)
    else:
        box = smtp(ssl_context=context, auth_require_tls=False, **plain)
    body = {"to": "x@example.com", "settings": config(box, security=mode, username="me", password="pw")}
    r = client.post("/internal/email/test", json=body)
    assert r.status_code == 400 and "not trusted" in r.json()["detail"]  # our certificate is unknown so far
    trusted = ssl.create_default_context(cafile=cert)
    monkeypatch.setattr(notify.ssl, "create_default_context", lambda: trusted)
    r = client.post("/internal/email/test", json=body)
    assert r.status_code == 200, r.text
    box.wait(1)
    body["settings"]["password"] = "wrong"
    assert "user name or password" in client.post("/internal/email/test", json=body).json()["detail"]
    box.stop()


def test_saved_secrets_stay_here(client, inbox):
    shown = turn_on(client, inbox, security="starttls", username="me", password="top-secret-1")
    assert shown["has_password"] and "top-secret-1" not in json.dumps(shown) and "top-secret-1" not in client.get("/internal/email").text
    assert b"top-secret-1" not in client.store.one("SELECT value FROM settings WHERE name='email'")["value"]
    assert turn_on(client, inbox, security="starttls", username="me")["has_password"]  # empty keeps it
    assert not turn_on(client, inbox, security="starttls", username="me", host="other.example.com")["has_password"]


@pytest.mark.parametrize("bad", [{"host": ""}, {"port": "x"}, {"port": 0}, {"from_address": "me"}, {"recipients": []}, {"username": "me"}, {"method": "pigeon"}, {"host": 5}, {"recipients": ["x"]},
                                 {"public_url": "javascript:alert(1)"}, {"recipients": [{"address": "a@b.c\r\nBcc: x@y.z", "events": []}]},
                                 {"recipients": [{"address": "a@b.c", "events": []}, {"address": "A@b.c", "events": []}]}, {"method": "microsoft", "tenant": "common"}])
def test_settings_are_checked(client, inbox, bad):
    assert client.put("/internal/email", json=config(inbox) | bad).status_code == 400


def test_problems_are_explained(client, inbox):
    def ask(**more):
        return client.post("/internal/email/test", json={"to": "x@example.com", "settings": config(inbox, **more)}).json()["detail"]
    assert "does not offer STARTTLS" in ask(security="starttls")
    assert "No encrypted connection" in ask(security="tls")
    assert "could not be reached" in ask(port=1)


def test_microsoft_365(client, inbox, monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            if self.path.endswith("/oauth2/v2.0/token"):
                form = {k: v[0] for k, v in parse_qs(body).items()}
                ok = form["client_secret"] == "s" and form["grant_type"] == "client_credentials" and form["scope"].endswith("/.default")
                status, answer = (200, {"access_token": "tok"}) if ok else (401, {"error": "invalid_client", "error_description": "AADSTS7000215: Invalid client secret"})
            else:
                assert self.headers["Authorization"] == "Bearer tok"
                seen.append((self.path, json.loads(body)))
                status, answer = (202, None) if "fabric" in self.path else (403, {"error": {"message": "Access is denied"}})
            data = json.dumps(answer).encode() if answer else b""
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(sso, "AUTHORITY", address)
    monkeypatch.setattr(notify, "GRAPH", address)
    base = config(inbox, method="microsoft", tenant="1111-2222", client_id="app", client_secret="s")

    def ask(**more):
        return client.post("/internal/email/test", json={"to": "x@example.com", "settings": base | more})
    assert ask().status_code == 200
    path, sent = seen[0]
    assert path == "/v1.0/users/fabric%40example.com/sendMail" and sent["message"]["toRecipients"] == [{"emailAddress": {"address": "x@example.com"}}]
    assert "Invalid client secret" in ask(client_secret="no").json()["detail"]
    assert "Mail.Send" in ask(from_address="other@example.com").json()["detail"]
    server.shutdown()
