"""Emails about finished activities, sent through the owner's mail server or Microsoft 365."""

from __future__ import annotations

import html
import json
import logging
import re
import smtplib
import socket
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from urllib.parse import quote, urlsplit

import requests

from . import COMPANY, sso
from .store import Store

log = logging.getLogger("dbfabric.notify")
SETTING = "email"
GRAPH = "https://graph.microsoft.com"
TIMEOUT = 20
RETRY_AFTER = [60, 300, 1800, 7200]  # seconds; after the last one the email is given up
ENDPOINT_QUIET = 3600  # an endpoint that keeps failing is reported once in this many seconds
KEEP = 500
EVENTS = [
    {"id": "run_done", "label": "A migration finishes"},
    {"id": "run_failed", "label": "A migration fails, its check finds a problem, or a live sync stops working"},
    {"id": "run_stopped", "label": "A migration is stopped"},
    {"id": "endpoint_error", "label": "An API endpoint fails (at most one email an hour for each)"},
    {"id": "connections", "label": "A database connection is added, changed or deleted"},
    {"id": "migrations", "label": "A migration is created, changed or deleted"},
    {"id": "endpoints", "label": "An API endpoint is created, changed or deleted"},
    {"id": "keys", "label": "An API key is created or revoked"},
    {"id": "users", "label": "A user, a role or single sign-on changes"},
]
EVENT_IDS = {e["id"] for e in EVENTS}
DEFAULTS = {"enabled": False, "method": "smtp", "host": "", "port": 587, "security": "starttls", "username": "", "password": "",
            "tenant": "", "client_id": "", "client_secret": "", "from_address": "", "from_name": "DB Fabric", "public_url": "", "details": True, "recipients": []}
SECRETS = ("password", "client_secret")
ADDRESS = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")


class EmailError(Exception):
    """A problem in words for the admin. `final` means that trying again cannot help."""

    def __init__(self, message: str, final: bool = False):
        super().__init__(message)
        self.final = final


def settings(store: Store) -> dict:
    if store.host:
        return {**DEFAULTS, "method": "included", **(store.setting(SETTING) or {}), "public_url": store.host.address}
    return {**DEFAULTS, **(store.setting(SETTING) or {})}


def shown(store: Store) -> dict:
    """The settings without their secrets, for the browser."""
    c = settings(store)
    return {**{k: v for k, v in c.items() if k not in SECRETS}, "has_password": bool(c["password"]), "has_client_secret": bool(c["client_secret"]), "events": EVENTS}


def with_saved_secrets(new: dict, old: dict) -> dict:
    """Empty secrets keep their saved value, but a saved secret never goes to a different server or app."""
    out = dict(new)
    if not out.get("password") and all(str(out.get(k)).strip() == str(old[k]) for k in ("host", "port")):
        out["password"] = old["password"]
    if not out.get("client_secret") and all(str(out.get(k)).strip() == old[k] for k in ("tenant", "client_id")):
        out["client_secret"] = old["client_secret"]
    return out


def address(value: object, what: str) -> str:
    text = str(value or "").strip()
    if len(text) > 254 or not ADDRESS.match(text) or ".." in text:
        raise EmailError(f"{what} is not a valid email address: {text or 'it is empty'}")
    return text


def validate(config: dict, sending: bool | None = None, included: bool = False) -> dict:
    """Check settings typed in by an admin and return them tidied up."""
    c = {k: (v.strip() if isinstance(v, str) and k not in SECRETS else v) for k, v in {**DEFAULTS, **config}.items() if k in DEFAULTS}
    c["enabled"], c["details"] = bool(c["enabled"]), bool(c["details"])
    for k, default in DEFAULTS.items():
        if isinstance(default, str) and not isinstance(c[k], str):
            raise EmailError(f"The value for {k} has to be text.")
    if c["method"] not in ("smtp", "microsoft", *(["included"] if included else [])) or c["security"] not in ("starttls", "tls", "none"):
        raise EmailError("Choose how emails are sent.")
    try:
        c["port"] = int(c["port"])
    except (TypeError, ValueError):
        raise EmailError("The port has to be a number.") from None
    if not 0 < c["port"] < 65536:
        raise EmailError("The port has to be between 1 and 65535.")
    c["from_name"] = re.sub(r"[\r\n]+", " ", c["from_name"])[:100]
    c["public_url"] = c["public_url"].rstrip("/")
    url = urlsplit(c["public_url"])
    if c["public_url"] and (url.scheme not in ("http", "https") or not url.hostname or url.path or url.query):
        raise EmailError("The address of this app has to look like https://data.example.com, with nothing after the name.")
    if not isinstance(c["recipients"], list) or len(c["recipients"]) > 100:
        raise EmailError("Enter at most 100 recipients.")
    people, seen = [], set()
    for r in c["recipients"]:
        if not isinstance(r, dict) or not isinstance(r.get("events"), list):
            raise EmailError("Each recipient needs an address and a list of activities.")
        to = address(r.get("address"), "A recipient")
        if to.lower() in seen:
            raise EmailError(f"{to} is listed twice.")
        seen.add(to.lower())
        people.append({"address": to, "events": [e["id"] for e in EVENTS if e["id"] in r["events"]]})
    c["recipients"] = people
    if not (c["enabled"] if sending is None else sending):
        return c
    if c["method"] != "included":
        c["from_address"] = address(c["from_address"], "The sender")
    if c["method"] == "smtp":
        if not c["host"] or re.search(r"[\s/]", c["host"]):
            raise EmailError("Enter the name of your mail server, such as smtp.example.com.")
        if c["username"] and c["security"] == "none":
            raise EmailError("A user name and password can only be sent over an encrypted connection. Choose STARTTLS or TLS, or leave the user name empty.")
    elif c["method"] == "microsoft":
        if not sso.TENANT_RE.match(c["tenant"]) or c["tenant"].lower() in sso.SHARED_TENANTS:
            raise EmailError("Enter your own directory (tenant) ID.")
        if not c["client_id"] or not c["client_secret"]:
            raise EmailError("Enter the application (client) ID and the client secret value.")
    if sending is None and not people:
        raise EmailError("Add at least one recipient, or turn email off.")
    return c


# ---- sending ----------------------------------------------------------------
def deliver(c: dict, to: str, subject: str, text: str, page: str) -> None:
    (_microsoft if c["method"] == "microsoft" else _smtp)(c, to, subject, text, page)


def _smtp(c: dict, to: str, subject: str, text: str, page: str) -> None:
    m = EmailMessage()
    m["Subject"], m["From"], m["To"], m["Date"] = subject, formataddr((c["from_name"], c["from_address"])), to, formatdate()
    m["Message-ID"] = make_msgid(domain=c["from_address"].split("@")[1])
    m["Auto-Submitted"] = "auto-generated"  # stops out-of-office replies
    m.set_content(text)
    m.add_alternative(page, subtype="html")
    where = f"{c['host']}:{c['port']}"
    try:
        safe = ssl.create_default_context()
        server = smtplib.SMTP_SSL(c["host"], c["port"], timeout=TIMEOUT, context=safe) if c["security"] == "tls" else smtplib.SMTP(c["host"], c["port"], timeout=TIMEOUT)
        with server:
            if c["security"] == "starttls":
                server.starttls(context=safe)
            if c["username"]:
                server.login(c["username"], c["password"])
            server.send_message(m)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailError(f"The mail server refused the user name or password: {_said(exc.smtp_error)}") from None
    except smtplib.SMTPNotSupportedError as exc:
        raise EmailError("The mail server does not offer STARTTLS on this port." if "STARTTLS" in str(exc) else f"The mail server does not support this: {exc}") from None
    except smtplib.SMTPRecipientsRefused as exc:
        code, said = next(iter(exc.recipients.values()))
        raise EmailError(f"The mail server refused the address {to}: {_said(said)}", final=code >= 500) from None
    except smtplib.SMTPResponseException as exc:
        raise EmailError(f"The mail server refused the email: {_said(exc.smtp_error)}") from None
    except ssl.SSLCertVerificationError as exc:
        raise EmailError(f"The certificate of {where} is not trusted: {exc.verify_message}. If your company issues its own certificates, add its root certificate to this server.") from None
    except ssl.SSLError:
        raise EmailError(f"No encrypted connection with {where}. TLS usually uses port 465 and STARTTLS port 587.") from None
    except socket.gaierror:
        raise EmailError(f"There is no server called {c['host']}.") from None
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailError(f"{where} could not be reached or closed the connection: {str(exc) or type(exc).__name__}. Many cloud providers block port 25.") from None


def _said(raw: bytes | str) -> str:
    return " ".join((raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)).split())[:300]


def _microsoft(c: dict, to: str, subject: str, _text: str, page: str) -> None:
    try:
        r = requests.post(f"{sso.AUTHORITY}/{c['tenant']}/oauth2/v2.0/token", timeout=TIMEOUT, data={
            "grant_type": "client_credentials", "client_id": c["client_id"], "client_secret": c["client_secret"], "scope": f"{GRAPH}/.default"})
        answer = r.json()
        if r.status_code != 200 or "access_token" not in answer:
            raise EmailError("Microsoft refused this app: " + str(answer.get("error_description") or answer.get("error") or r.status_code).splitlines()[0][:300])
        r = requests.post(f"{GRAPH}/v1.0/users/{quote(c['from_address'])}/sendMail", timeout=TIMEOUT, headers={"Authorization": f"Bearer {answer['access_token']}"}, json={
            "message": {"subject": subject, "body": {"contentType": "HTML", "content": page}, "toRecipients": [{"emailAddress": {"address": to}}]},
            "saveToSentItems": False})
        if r.status_code == 202:
            return
        if r.status_code == 403:
            raise EmailError(f"Microsoft does not let this app send as {c['from_address']}. Give it the application permission Mail.Send and grant admin consent.")
        if r.status_code == 404:
            raise EmailError(f"Microsoft 365 has no mailbox called {c['from_address']}.")
        raise EmailError("Microsoft refused the email: " + _said((r.json().get("error") or {}).get("message") or str(r.status_code)))
    except (requests.RequestException, ValueError):
        raise EmailError("Microsoft could not be reached from this server. It has to be able to open login.microsoftonline.com and graph.microsoft.com.") from None


# ---- writing ----------------------------------------------------------------
def compose(title: str, facts: list[tuple[str, str]], tables: list[tuple[str, str, str]] | None = None, link: str | None = None, tone: str = "#0a5f68") -> tuple[str, str]:
    """The same email as plain text and as HTML. Everything that comes from a database or a person is escaped."""
    lines = [title, ""] + [f"{k}: {v}" for k, v in facts]
    if tables:
        lines += ["", "Tables"] + [f"- {name}: {state}" + (f". {note}" if note else "") for name, state, note in tables]
    if link:
        lines += ["", f"Open in DB Fabric: {link}"]
    lines += ["", "An admin chooses who gets these emails, under Notifications in DB Fabric.", "", COMPANY]
    e = html.escape
    cell = "padding:6px 16px 6px 0;vertical-align:top;"
    rows = "".join(f'<tr><td style="{cell}color:#4f6a72;white-space:nowrap">{e(k)}</td><td style="{cell}">{e(v)}</td></tr>' for k, v in facts)
    more = "".join(f'<tr><td style="{cell}border-top:1px solid #d5e6e8"><b>{e(n)}</b></td><td style="{cell}border-top:1px solid #d5e6e8">{e(s)}'
                   + (f'<br><span style="color:#4f6a72">{e(x)}</span>' if x else "") + "</td></tr>" for n, s, x in tables or [])
    page = (f'<div style="font:15px/1.5 Poppins,-apple-system,Segoe UI,Arial,sans-serif;color:#12343b;max-width:640px;margin:0 auto;padding:24px">'
            f'<h1 style="font-size:20px;line-height:1.3;margin:0 0 16px;padding-left:12px;border-left:4px solid {tone}">{e(title)}</h1>'
            f'<table style="border-collapse:collapse;font-size:15px">{rows}</table>'
            + (f'<table style="border-collapse:collapse;font-size:15px;margin-top:20px;width:100%">{more}</table>' if more else "")
            + (f'<p style="margin:24px 0"><a href="{e(link)}" style="color:#0a5f68;font-weight:600">Open in DB Fabric</a></p>' if link else "")
            + '<p style="color:#4f6a72;font-size:13px;margin-top:24px">An admin chooses who gets these emails, under Notifications in DB Fabric.<br>' + e(COMPANY) + "</p></div>")
    return "\n".join(lines) + "\n", page


def letter(title: str, paragraphs: list[str], link: str = "", label: str = "", sign: str = COMPANY) -> tuple[str, str]:
    """A plain message to one person, as text and as HTML."""
    e = html.escape
    text = "\n\n".join([title, *paragraphs, *([f"{label}: {link}"] if link else []), sign]) + "\n"
    page = ('<div style="font:15px/1.55 Poppins,-apple-system,Segoe UI,Arial,sans-serif;color:#12343b;max-width:560px;margin:0 auto;padding:24px">'
            f'<h1 style="font-size:20px;line-height:1.3;margin:0 0 16px">{e(title)}</h1>' + "".join(f'<p style="margin:0 0 14px">{e(p)}</p>' for p in paragraphs)
            + (f'<p style="margin:22px 0"><a href="{e(link)}" style="background:#c94b0b;color:#fff;padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:600">{e(label)}</a></p>'
               f'<p style="color:#4f6a72;font-size:13px;overflow-wrap:anywhere">If the button does not work, open this address: {e(link)}</p>' if link else "")
            + f'<p style="color:#4f6a72;font-size:13px;margin-top:24px">{e(sign)}</p></div>')
    return text, page


def _clock(at: float) -> str:
    return time.strftime("%d %b %Y, %H:%M UTC", time.gmtime(at))


def _length(seconds: float) -> str:
    s = round(seconds)
    return f"{seconds:.1f} seconds" if s < 60 else f"{s // 60} min {s % 60} s" if s < 3600 else f"{s // 3600} h {s % 3600 // 60} min"


class Notifier:
    """Writes emails to a queue in the app's own database and sends them in the background,
    so a slow or broken mail server never holds up a migration or an API call."""

    def __init__(self, store: Store):
        self.store = store
        self.wake, self.stopping = threading.Event(), False
        self.thread: threading.Thread | None = None
        self.reported: dict[int, float] = {}
        self.lock = threading.Lock()

    # ---- what happened ------------------------------------------------------
    def emit(self, event: str, title: str, facts: list[tuple[str, str]], path: str = "", tables: list[tuple[str, str, str]] | None = None, tone: str = "#0a5f68") -> None:
        """Queue an email for everyone who asked for this. Never raises: a notification must not break the work it is about."""
        try:
            c = settings(self.store)
            people = [r["address"] for r in c["recipients"] if event in r["events"]] if c["enabled"] else []
            if not people:
                return
            title = _said(title)[:200]
            text, page = compose(title, facts, tables, c["public_url"] + path if c["public_url"] else None, tone)
            for to in people:
                new = self.store.run("INSERT INTO emails(created, event, recipient, subject, text, page, status, next_try) VALUES (?,?,?,?,?,?,'queued',?)",
                                     time.time(), event, to, f"[DB Fabric] {title}", text, page, time.time())
            self.store.run("DELETE FROM emails WHERE id<=? AND status<>'queued'", new - KEEP)
            self.wake.set()
        except Exception:
            log.exception("could not queue an email about %s", event)

    def changed(self, event: str, who: str, what: str, name: str, path: str = "") -> None:
        self.emit(event, f"{what}: {name}", [("Changed by", who), ("When", _clock(time.time()))], path)

    def run_finished(self, rid: int) -> None:
        r = self.store.one("SELECT r.*, m.name, m.retry_at, s.name AS source, t.name AS target FROM runs r JOIN migrations m ON m.id=r.migration_id "
                           "JOIN connections s ON s.id=m.source_id JOIN connections t ON t.id=m.target_id WHERE r.id=?", rid)
        if not r:
            return
        details = settings(self.store)["details"]
        event, words, tone = {"done": ("run_done", "finished", "#2c7a4b"), "partial": ("run_failed", "finished with failed tables", "#b7791f"),
                              "mismatch": ("run_failed", "finished, but the check found a problem", "#b7791f"),
                              "cancelled": ("run_stopped", "was stopped", "#4f6a72")}.get(r["status"], ("run_failed", "failed", "#b3362b"))
        states = json.loads(r["tables"])
        facts = [("From", r["source"]), ("To", r["target"]), ("Rows written", f"{sum(t['written'] for t in states):,}")]
        if r["actor"]:
            facts.append(("Started by", r["actor"]))
        facts.append(("Ended", _clock(r["finished"])))
        if r["started"]:
            facts.append(("Took", _length(r["finished"] - r["started"])))
        if r["error"] and r["status"] in ("failed", "partial", "mismatch"):
            facts.append(("Reason", r["error"][:500] if details else "Open the run in DB Fabric to see it."))
        if r["retry_at"]:
            facts.append(("Next try", _clock(r["retry_at"])))
        word = {"done": "Done", "failed": "Failed", "cancelled": "Not finished"}
        tables = [(t["source"] if t["source"] == t["target"] else f"{t['source']} to {t['target']}",
                   f"{word.get(t['status'], 'Not finished')}, {t['written']:,} rows written", ((t.get("error") or "")[:300] if details else "") or (t.get("check") or {}).get("text") or t.get("note") or "") for t in states[:50]]
        if len(states) > 50:
            tables.append((f"{len(states) - 50} more tables", "See the run in DB Fabric", ""))
        self.emit(event, f"Migration {r['name']} {words}", facts, f"/migrations/{r['migration_id']}", tables, tone)

    def sync_changed(self, mid: int, name: str, good: bool, text: str) -> None:
        c = settings(self.store)
        facts = [("Live sync", name), ("When", _clock(time.time()))]
        if good:
            self.emit("run_done", f"Live sync {name} works again", facts, f"/migrations/{mid}", tone="#2c7a4b")
        else:
            facts += [("Reason", text[:500] if c["details"] else "Open the migration in DB Fabric to see it."), ("Next", "The app keeps trying, and catches up by itself.")]
            self.emit("run_failed", f"Live sync {name} is not working", facts, f"/migrations/{mid}", tone="#b3362b")

    def endpoint_failed(self, e: dict, status: int, error: str | None) -> None:
        with self.lock:
            now = time.monotonic()
            if now - self.reported.get(e["id"], -ENDPOINT_QUIET) < ENDPOINT_QUIET:
                return
            self.reported[e["id"]] = now
        c = settings(self.store)
        facts = [("Endpoint", f"{e['method']} /api{e['path']}"), ("Answered with", f"status {status}"), ("When", _clock(time.time()))]
        facts.append(("Reason", (error or "Unknown")[:500] if c["details"] else "Open the endpoint in DB Fabric to see it."))
        facts.append(("Next email", "Further failures of this endpoint are not emailed for an hour."))
        self.emit("endpoint_error", f"API endpoint {e['name']} failed", facts, f"/endpoints/{e['id']}", tone="#b3362b")

    def test(self, c: dict, to: str) -> None:
        text, page = compose("Email from DB Fabric works", [("Sent to", to), ("When", _clock(time.time()))], link=c["public_url"] or None, tone="#2c7a4b")
        self.post(c, to, "[DB Fabric] Test email", text, page)

    def post(self, c: dict, to: str, subject: str, text: str, page: str) -> None:
        if c["method"] == "included":
            self.store.host.post(to, subject, text, page)
        else:
            deliver(c, to, subject, text, page)

    # ---- the queue ----------------------------------------------------------
    def save(self, c: dict) -> None:
        self.store.save_setting(SETTING, c)
        if c["enabled"]:  # the new settings may have fixed what was wrong
            self.store.run("UPDATE emails SET next_try=? WHERE status='queued'", time.time())
        else:
            self.store.run("UPDATE emails SET status='failed', error='Email was turned off before this was sent.' WHERE status='queued'")
        self.wake.set()

    def recent(self) -> list[dict]:
        return self.store.all("SELECT id, created, recipient, subject, status, attempts, sent, error FROM emails ORDER BY id DESC LIMIT 50")

    def start(self) -> None:
        self.thread = threading.Thread(target=self._loop, name="email", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stopping = True
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)  # anything unsent stays queued for the next start

    def _loop(self) -> None:
        while not self.stopping:
            self.wake.clear()
            try:
                row = self.store.one("SELECT * FROM emails WHERE status='queued' AND next_try<=? ORDER BY next_try, id LIMIT 1", time.time())
                if row:
                    self._send(row)
                    continue
            except Exception:
                log.exception("the email queue had a problem")
            self.wake.wait(15)

    def _send(self, row: dict) -> None:
        tries = row["attempts"] + 1
        try:
            self.post(settings(self.store), row["recipient"], row["subject"], row["text"], row["page"])
        except Exception as exc:
            known = isinstance(exc, EmailError)
            if not known:
                log.warning("email %s failed", row["id"], exc_info=True)
            give_up = known and exc.final or tries > len(RETRY_AFTER)
            self.store.run("UPDATE emails SET attempts=?, status=?, next_try=?, error=? WHERE id=? AND status='queued'", tries, "failed" if give_up else "queued",
                           time.time() + (0 if give_up else RETRY_AFTER[tries - 1]), str(exc) if known else "The email could not be sent. The server log has the reason.", row["id"])
        else:
            self.store.run("UPDATE emails SET attempts=?, status='sent', sent=?, error=NULL WHERE id=?", tries, time.time(), row["id"])
