"""The hosted service: many customer organisations in one running app.

Every organisation has a folder of its own with its own settings database, encryption key and backups, and
its own copy of the app from app.py, found under /o/<name>. They share no tables, so a mistake in a query
cannot show one customer the data of another. This module keeps the list of organisations, their plans and
what they used, and decides what each may do. front.py has the pages for signing up and for the operator.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import anyio.to_thread
from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse

from . import COMPANY, backup, notify, security
from .connectors import ConnectorError
from .store import UPGRADES, Store

log = logging.getLogger("dbfabric.cloud")
DAY = 86400
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])")
WEB = Path(__file__).parent / "static"
# What a plan can limit. The ones with a table are counted in the organisation's own database.
LIMITS = {
    "users": ("users", "users"), "databases": ("database connections", "connections"), "migrations": ("migrations", "migrations"), "endpoints": ("API endpoints", "endpoints"),
    "api_calls": ("API calls a month", ""), "rows": ("rows copied a month", ""), "data": ("GB of data sent out a month", ""), "syncs": ("live syncs", ""), "jobs": ("migrations running at once", ""),
}
GB = 10**9
NOTHING = {"api_calls": 0, "rows": 0, "data": 0}  # what is counted each month. Data is counted in bytes, and its limit is in GB
TABLES = {k: t for k, (_, t) in LIMITS.items() if t}
AT_ONCE = 24          # requests of one organisation answered at the same time, so that it cannot hold up the others
EMAILS_A_DAY = 300    # through the service's own mail account, for each organisation
# What a test service starts with (install.sh --saas --test): people can sign up before there is a mail account.
TEST = {"mode": "open", "confirm_email": False}
DEFAULTS = {"mode": "closed", "confirm_email": True, "public_url": "", "support_email": "", "support_phone": "", "sites": [], "grace_days": 7, "server_ip": "", "terms_url": "", "privacy_url": ""}

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, name TEXT NOT NULL, about TEXT NOT NULL, price_month REAL, price_year REAL, currency TEXT NOT NULL,
  trial_days INTEGER NOT NULL, limits TEXT NOT NULL, public INTEGER NOT NULL DEFAULT 1, place INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS orgs (id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, folder TEXT UNIQUE NOT NULL, status TEXT NOT NULL,
  plan TEXT NOT NULL REFERENCES plans(id), extra TEXT NOT NULL DEFAULT '{}', until REAL, trial INTEGER NOT NULL DEFAULT 0, contact TEXT NOT NULL, email TEXT NOT NULL,
  phone TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', told TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS usage (org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, month TEXT NOT NULL, api_calls INTEGER NOT NULL DEFAULT 0,
  rows INTEGER NOT NULL DEFAULT 0, data INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (org_id, month));
CREATE TABLE IF NOT EXISTS payments (id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE, at REAL NOT NULL, amount REAL NOT NULL,
  currency TEXT NOT NULL, reference TEXT NOT NULL, plan TEXT NOT NULL, until REAL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS signups (token TEXT PRIMARY KEY, email TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, org_id INTEGER REFERENCES orgs(id) ON DELETE SET NULL, name TEXT NOT NULL,
  email TEXT NOT NULL, phone TEXT NOT NULL, company TEXT NOT NULL, plan TEXT NOT NULL, message TEXT NOT NULL, done REAL, done_by TEXT);
"""


def this_month(now: float | None = None) -> str:
    return time.strftime("%Y-%m", time.gmtime(now or time.time()))


def next_month(now: float | None = None) -> str:
    return "1 " + calendar.month_name[time.gmtime(now or time.time()).tm_mon % 12 + 1]


def in_gb(n: int) -> float:
    return round(n / GB, 2)


def tidy_limits(given: Any, partial: bool = False) -> dict:
    """Limits typed in by the operator. None means no limit."""
    if not isinstance(given, dict):
        raise ValueError("The limits are missing.")
    out: dict[str, Any] = {}
    for k, (label, _) in LIMITS.items():
        if k not in given:
            if partial:
                continue
            raise ValueError(f"Enter how many {label} the plan includes, or leave it empty for no limit.")
        v = given[k]
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10**15):
            raise ValueError(f"The number of {label} has to be a whole number.")
        out[k] = v
    if "sso" in given or not partial:
        out["sso"] = bool(given.get("sso"))
    return out


class Org:
    """One organisation as its own copy of the app sees it. Set as `store.host`."""

    def __init__(self, cloud: "Cloud", oid: int):
        self.cloud, self.id = cloud, oid
        self.lock = threading.Lock()
        self.store: Store | None = None
        self.app = None
        self.busy = 0          # requests being answered
        self.turns = 0         # migrations running now
        self.month, self.used, self.unsaved = "", dict(NOTHING), dict(NOTHING)
        self.wire = self.wire_counted = 0  # bytes of requests and answers. The first is only touched on the event loop
        self.mails: list[float] = []
        self.reload()
        self._month()

    # ---- who it is ---------------------------------------------------------
    def reload(self) -> None:
        """Read the organisation and its plan again, after the operator changed something."""
        row = self.cloud.db.one("SELECT o.*, p.name AS plan_name, p.limits, p.price_month FROM orgs o JOIN plans p ON p.id=o.plan WHERE o.id=?", self.id)
        self.row, self.name, self.slug, self.plan_name = row, row["name"], row["slug"], row["plan_name"]
        self.limits: dict[str, Any] = {**json.loads(row["limits"]), **json.loads(row["extra"])}
        self.prefix = f"/o/{self.slug}"

    @property
    def origin(self) -> str:
        return self.cloud.settings()["public_url"] or "http://localhost"

    @property
    def address(self) -> str:
        return self.origin + self.prefix

    # ---- what it may do ----------------------------------------------------
    def state(self) -> str:
        """active, late (past its date, still working) or stopped (past its date for too long)."""
        until = self.row["until"]
        if until is None or time.time() < until:
            return "active"
        return "late" if time.time() < until + self.cloud.settings()["grace_days"] * DAY else "stopped"

    def why_stopped(self) -> str:
        what = "trial" if self.row["trial"] else "plan"
        return f"The {what} of {self.name} has ended. An admin can choose a plan under Plan and usage." if self.state() == "stopped" else ""

    def _month(self) -> None:
        """Start counting from zero in a new month. Call with the lock held, or before anyone else can see this."""
        wire = self.wire
        self._add("data", wire - self.wire_counted)
        self.wire_counted = wire
        now = this_month()
        if now != self.month:
            if self.month:
                self._write()
            row = self.cloud.db.one("SELECT api_calls, rows, data FROM usage WHERE org_id=? AND month=?", self.id, now)
            self.month, self.used = now, dict(row) if row else dict(NOTHING)

    def _write(self) -> None:
        if any(self.unsaved.values()):
            self.cloud.db.run("INSERT INTO usage(org_id, month, api_calls, rows, data) VALUES (?,?,?,?,?) ON CONFLICT(org_id, month) DO UPDATE SET "
                              "api_calls=api_calls+excluded.api_calls, rows=rows+excluded.rows, data=data+excluded.data", self.id, self.month, *self.unsaved.values())
            self.unsaved = dict(NOTHING)

    def flush(self) -> None:
        with self.lock:
            self._month()
            self._write()

    def _add(self, what: str, n: int) -> None:
        self.used[what] += n
        self.unsaved[what] += n

    def _full_of_data(self, more: int = 0) -> bool:
        most = self.limits.get("data")
        return most is not None and (self.used["data"] + more > most * GB or self.used["data"] >= most * GB)

    def _over(self, what: str) -> str:
        return f"Your plan includes {self.limits[what]:,} {LIMITS[what][0]}, and they are used up. They start again on {next_month()}, or choose a larger plan under Plan and usage."

    def count_call(self) -> tuple[str, int] | None:
        """Count one API call, or say why it is refused."""
        if why := self.why_stopped():
            return why, 403
        with self.lock:
            self._month()
            most = self.limits.get("api_calls")
            if most is not None and self.used["api_calls"] >= most:
                return self._over("api_calls"), 429
            if self._full_of_data():
                return self._over("data"), 429
            self._add("api_calls", 1)
        return None

    def may_copy(self) -> None:
        if why := self.why_stopped():
            raise ConnectorError(why)
        with self.lock:
            self._month()
            most = self.limits.get("rows")
            if most is not None and self.used["rows"] >= most:
                raise ConnectorError(self._over("rows"))
            if self._full_of_data():
                raise ConnectorError(self._over("data"))

    def may_look(self) -> None:
        """For the pages that show rows of a customer's database."""
        with self.lock:
            self._month()
            if self._full_of_data():
                raise HTTPException(429, self._over("data"))

    def spend(self, rows: int, size: int = 0) -> None:
        """Count rows and their bytes before they are written. Rows are negative when they were undone. Their bytes
        stay counted, because they were sent."""
        with self.lock:
            self._month()
            most = self.limits.get("rows")
            if rows > 0 and most is not None and self.used["rows"] + rows > most:
                raise ConnectorError(f"This would copy more rows than your plan includes. {most - self.used['rows']:,} of {most:,} are left this month. They start again on {next_month()}, "
                                     "or choose a larger plan under Plan and usage.")
            if size and self._full_of_data(size):
                raise ConnectorError(f"This would send more data than your plan includes, which is {self.limits['data']:,} GB a month. It starts again on {next_month()}, or choose a larger plan under Plan and usage.")
            self._add("rows", max(rows, -self.used["rows"]))
            self._add("data", size)

    def count(self, what: str) -> int:
        if what == "syncs":
            return self.store.one("SELECT count(*) AS n FROM syncs WHERE running=1")["n"]
        return self.store.one(f"SELECT count(*) AS n FROM {TABLES[what]}")["n"]

    def full(self, what: str, have: int | None = None) -> str:
        """Why one more of something is refused, or an empty text."""
        most = self.limits.get(what)
        if most is None or (self.count(what) if have is None else have) < most:
            return ""
        label = LIMITS[what][0]
        return f"Your plan does not include {label}. Choose another plan under Plan and usage." if most == 0 else \
            f"Your plan includes {most:,} {label if most != 1 else label.removesuffix('s')}, and you have reached that. Delete one, or choose a larger plan under Plan and usage."

    def take_turn(self, wait: float) -> bool:
        """A place among the migrations that run at the same time, for this organisation and for the whole service."""
        most = self.limits.get("jobs")
        with self.lock:
            free = most is None or self.turns < max(most, 1)
            if free:
                self.turns += 1
        if not free:
            time.sleep(wait)
            return False
        if self.cloud.jobs.acquire(timeout=wait):
            return True
        with self.lock:
            self.turns -= 1
        return False

    def end_turn(self) -> None:
        self.cloud.jobs.release()
        with self.lock:
            self.turns -= 1

    def check_backup(self, data: bytes) -> None:
        """A backup must not bring in more than the plan includes."""
        raw, _ = backup.unpack(data, len(UPGRADES))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "look.sqlite3").write_bytes(raw)
            db = sqlite3.connect(Path(tmp) / "look.sqlite3")
            try:
                counts = {k: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for k, t in TABLES.items()}
            finally:
                db.close()
        if over := self._too_many(counts, self.limits):
            raise HTTPException(402, f"This backup holds more than your plan includes: {over}.")

    @staticmethod
    def _too_many(counts: dict[str, int], limits: dict) -> str:
        return ", ".join(f"{n} {LIMITS[k][0]} where {limits[k]} are included" for k, n in counts.items() if limits.get(k) is not None and n > limits[k])

    # ---- email through the service --------------------------------------------
    def letter(self, to: str, title: str, paragraphs: list[str], link: str = "", label: str = "") -> bool:
        return self._within() and self.cloud.letter(to, title, paragraphs, link, label)

    def _within(self) -> bool:
        with self.lock:
            now = time.time()
            self.mails = [t for t in self.mails if t > now - DAY]
            if len(self.mails) >= EMAILS_A_DAY:
                return False
            self.mails.append(now)
            return True

    def check_recipients(self, people: list[str]) -> None:
        """Our mail account only writes to people who have an account, so that nobody can use it for spam."""
        known = {v.lower() for u in self.store.all("SELECT username, email FROM users WHERE disabled=0") for v in (u["username"], u["email"]) if v}
        for p in people:
            if p.lower() not in known:
                raise notify.EmailError(f"{p} is not the email address of a user here. Add the person under Users and sign-in, or send with your own mail server.")

    def post(self, to: str, subject: str, text: str, page: str) -> None:
        self.check_recipients([to])
        c = notify.settings(self.cloud.db)
        if not c["enabled"]:
            raise notify.EmailError("The service cannot send email at the moment.")
        if not self._within():
            raise notify.EmailError(f"At most {EMAILS_A_DAY} emails a day can be sent this way. Use your own mail server for more.")
        notify.deliver(c, to, subject, text, page)

    # ---- for the pages ------------------------------------------------------
    def shown(self, role: str | None) -> dict:
        s = self.cloud.settings()
        out = {"name": self.name, "slug": self.slug, "terms": s["terms_url"], "privacy": s["privacy_url"], "email": self.cloud.can_mail()}
        if role:
            out |= {"plan": self.plan_name, "state": self.state(), "until": self.row["until"], "trial": bool(self.row["trial"]), "grace_days": s["grace_days"], "ip": s["server_ip"]}
        return out

    def report(self) -> dict:
        with self.lock:
            self._month()
            used = {**self.used, "data": in_gb(self.used["data"])}
        used |= {k: self.count(k) for k in (*TABLES, "syncs")} | {"jobs": self.turns}
        db, s = self.cloud.db, self.cloud.settings()
        return {"org": self.shown("admin"), "plan": self.row["plan"], "address": self.address, "resets": next_month(),
                "limits": [{"id": k, "label": label, "most": self.limits.get(k), "used": used[k]} for k, (label, _) in LIMITS.items()], "sso": bool(self.limits.get("sso")),
                "plans": self.cloud.plans(True), "support_email": s["support_email"], "support_phone": s["support_phone"],
                "waiting": db.one("SELECT plan, at FROM requests WHERE org_id=? AND kind='plan' AND done IS NULL ORDER BY id DESC LIMIT 1", self.id),
                "payments": db.all("SELECT at, amount, currency, reference, plan, until FROM payments WHERE org_id=? ORDER BY id DESC LIMIT 24", self.id)}

    def choose(self, plan: str, message: str, me: dict) -> str:
        """An admin picks another plan. A free one starts at once, and for the others the operator is asked."""
        p = next((p for p in self.cloud.plans(True) if p["id"] == plan), None)
        if not p:
            raise HTTPException(400, "That plan does not exist.")
        if p["price_month"] == 0:
            if over := self._too_many({k: self.count(k) for k in TABLES}, p["limits"]):
                raise HTTPException(409, f"You have more than the {p['name']} plan includes: {over}. Delete some first.")
            self.cloud.db.run("UPDATE orgs SET plan=?, until=NULL, trial=0, extra='{}' WHERE id=?", plan, self.id)
            self.reload()
            self.cloud.db.record(f"{me['username']} of {self.name}", "Plan changed", self.name, p["name"])
            return "changed"
        self.cloud.db.run("UPDATE requests SET done=?, done_by='replaced' WHERE org_id=? AND kind='plan' AND done IS NULL", time.time(), self.id)
        self.cloud.ask("plan", me["full_name"] or me["username"], self.row["email"], self.row["phone"], self.name, plan, message, self.id)
        return "asked"


class Cloud:
    """The ASGI app of the hosted service. Sends each request to the organisation it is for."""

    def __init__(self, folder: Path, jobs: int = 8):
        from .front import create_front
        self.folder = folder
        for name in ("platform", "orgs"):
            (folder / name).mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = Store(folder / "platform")
        fresh = not self.db.one("SELECT 1 FROM sqlite_master WHERE name='plans'")
        self.db.db.executescript(SCHEMA)
        if not fresh:
            self._upgrade()
        if fresh:
            for n, p in enumerate(json.loads((Path(__file__).parent / "plans.json").read_text())):
                self.save_plan({**p, "public": True}, n)
        self.jobs = threading.BoundedSemaphore(jobs)
        self.lock = threading.RLock()
        self.orgs: dict[str, Org] = {}
        self._settings: dict | None = None
        self.mail = notify.Notifier(self.db)
        self.stopping = threading.Event()
        self.threads: list[threading.Thread] = []
        backup.MOST = 200_000_000
        self.front = create_front(self)

    def _upgrade(self) -> None:
        """Bring what an earlier version saved up to date. Limits an operator set stay as they are."""
        if "data" not in {c["name"] for c in self.db.all("PRAGMA table_info(usage)")}:
            self.db.run("ALTER TABLE usage ADD COLUMN data INTEGER NOT NULL DEFAULT 0")
        ours = {p["id"]: p["limits"]["data"] for p in json.loads((Path(__file__).parent / "plans.json").read_text())}
        for p in self.db.all("SELECT id, limits FROM plans"):
            limits = json.loads(p["limits"])
            if "data" not in limits:
                self.db.run("UPDATE plans SET limits=? WHERE id=?", json.dumps({**limits, "data": ours.get(p["id"])}), p["id"])

    # ---- settings, plans -----------------------------------------------------
    def settings(self) -> dict:
        if self._settings is None:
            self._settings = {**DEFAULTS, **(TEST if os.environ.get("DBFABRIC_TEST") == "1" else {}), **(self.db.setting("cloud") or {})}
        return self._settings

    def save_settings(self, new: dict) -> None:
        self.db.save_setting("cloud", new)
        self._settings = None

    def can_mail(self) -> bool:
        return notify.settings(self.db)["enabled"]

    def plans(self, public: bool = False) -> list[dict]:
        out = self.db.all(f"SELECT * FROM plans {'WHERE public=1' if public else ''} ORDER BY place, id")
        for p in out:
            p["limits"], p["public"] = json.loads(p["limits"]), bool(p["public"])
        return out

    def save_plan(self, p: dict, place: int | None = None) -> None:
        if place is None:
            old = self.db.one("SELECT place FROM plans WHERE id=?", p["id"])
            place = old["place"] if old else self.db.one("SELECT coalesce(max(place), 0) + 1 AS n FROM plans")["n"]
        self.db.run("INSERT INTO plans(id, name, about, price_month, price_year, currency, trial_days, limits, public, place) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "name=excluded.name, about=excluded.about, price_month=excluded.price_month, price_year=excluded.price_year, currency=excluded.currency, "
                    "trial_days=excluded.trial_days, limits=excluded.limits, public=excluded.public, place=excluded.place",
                    p["id"], p["name"], p["about"], p["price_month"], p["price_year"], p["currency"], p["trial_days"], json.dumps(tidy_limits(p["limits"])), int(p["public"]), place)

    # ---- email and requests ------------------------------------------------------
    def letter(self, to: str, title: str, paragraphs: list[str], link: str = "", label: str = "") -> bool:
        """Queue an email to one person. False when the service cannot send email."""
        if not self.can_mail():
            return False
        text, page = notify.letter(title, paragraphs, link, label)
        # Finished letters are deleted within the hour, because some hold links that open an account.
        self.db.run("INSERT INTO emails(created, event, recipient, subject, text, page, status, next_try) VALUES (?,'letter',?,?,?,?,'queued',?)", time.time(), to, f"[DB Fabric] {title}", text, page, time.time())
        self.mail.wake.set()
        return True

    def ask(self, kind: str, name: str, email: str, phone: str, company: str, plan: str, message: str, oid: int | None = None) -> None:
        """Something the operator has to answer: a question from the website, a wish for a plan, a new sign-up."""
        self.db.run("INSERT INTO requests(at, kind, org_id, name, email, phone, company, plan, message) VALUES (?,?,?,?,?,?,?,?,?)", time.time(), kind, oid, name, email, phone, company, plan, message)
        s = self.settings()
        if s["support_email"]:
            what = {"plan": f"{company} asks for the plan {plan}", "approve": f"{company} signed up and waits for your approval", "contact": f"{name} sent a message"}[kind]
            self.letter(s["support_email"], what, [f"From: {name}, {email}" + (f", {phone}" if phone else "") + (f", {company}" if company else ""), *([message] if message else [])],
                        s["public_url"] + "/operator/requests" if s["public_url"] else "", "Open the requests")

    # ---- organisations ---------------------------------------------------------
    def free_slug(self, wish: str) -> str:
        """An address made from a company name that nobody has yet."""
        base = re.sub(r"[^a-z0-9]+", "-", wish.lower()).strip("-")[:34].strip("-")
        base = base if len(base) >= 3 else (base + "-org").strip("-")
        for n in range(1, 10000):
            slug = base if n == 1 else f"{base}-{n}"
            if not self.db.one("SELECT 1 FROM orgs WHERE slug=?", slug):
                return slug
        raise HTTPException(409, "Choose another name.")

    def create(self, name: str, slug: str, plan: str, person: str, email: str, phone: str, password: str | None, status: str = "active", until: float | None = None, trial: bool = False) -> Org:
        """A new organisation with its first admin. Without a password, that person needs a link to choose one."""
        folder = secrets.token_hex(8)
        path = self.folder / "orgs" / folder
        path.mkdir(mode=0o700)
        try:
            store = Store(path)
            uid = security.create_user(store, email, password or secrets.token_urlsafe(24), "admin")
            store.run("UPDATE users SET full_name=?, email=?, phone=? WHERE id=?", person, email, phone, uid)
            store.record(email, "Organisation created", name)
            store.db.close()
            oid = self.db.run("INSERT INTO orgs(slug, name, folder, status, plan, until, trial, contact, email, phone, created) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              slug, name, folder, status, plan, until, int(trial), person, email, phone, time.time())
        except BaseException as exc:
            shutil.rmtree(path, ignore_errors=True)
            if isinstance(exc, sqlite3.IntegrityError):
                raise HTTPException(409, f"The address {slug} is taken. Choose another one.") from None
            raise
        return Org(self, oid)

    def open(self, slug: str) -> Org | None:
        """The organisation at an address, started if it was not running yet."""
        org = self.orgs.get(slug)
        if org:
            return org
        with self.lock:
            if slug in self.orgs:
                return self.orgs[slug]
            row = self.db.one("SELECT id, folder, status FROM orgs WHERE slug=?", slug)
            if not row or row["status"] != "active" or self.stopping.is_set():
                return None
            from .app import create_app
            org = Org(self, row["id"])
            org.store = Store(self.folder / "orgs" / row["folder"])
            org.store.host = org
            org.app = create_app(org.store)
            org.app.state.start()
            self.orgs[slug] = org
            return org

    def close(self, slug: str) -> None:
        with self.lock:
            org = self.orgs.pop(slug, None)
            if org:
                try:
                    org.app.state.stop()
                finally:
                    org.flush()
                    org.store.db.close()

    def changed(self, oid: int) -> None:
        """Apply a new plan, name, date or status at once."""
        row = self.db.one("SELECT slug, status FROM orgs WHERE id=?", oid)
        for slug, org in list(self.orgs.items()):
            if org.id == oid:
                if row and row["status"] == "active" and row["slug"] == slug:
                    org.reload()
                    org.app.state.syncer.fit()
                else:
                    self.close(slug)

    def delete(self, oid: int) -> None:
        row = self.db.one("SELECT slug, folder FROM orgs WHERE id=?", oid)
        self.db.run("UPDATE orgs SET status='closed' WHERE id=?", oid)  # nobody can open it again meanwhile
        self.close(row["slug"])
        shutil.rmtree(self.folder / "orgs" / row["folder"], ignore_errors=True)
        self.db.run("DELETE FROM orgs WHERE id=?", oid)

    def usage(self, oid: int, months: int = 12) -> list[dict]:
        for org in list(self.orgs.values()):
            if org.id == oid:
                org.flush()
        return [{**u, "data": in_gb(u["data"])} for u in self.db.all("SELECT month, api_calls, rows, data FROM usage WHERE org_id=? ORDER BY month DESC LIMIT ?", oid, months)]

    def of_person(self, email: str) -> list[dict]:
        """The organisations in which someone has an account."""
        found = []
        for o in self.db.all("SELECT slug, name, folder FROM orgs WHERE status='active'"):
            path = self.folder / "orgs" / o["folder"] / "dbfabric.sqlite3"
            try:
                db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                try:
                    if db.execute("SELECT 1 FROM users WHERE disabled=0 AND (email=? COLLATE NOCASE OR username=? COLLATE NOCASE) LIMIT 1", (email, email)).fetchone():
                        found.append(o)
                finally:
                    db.close()
            except sqlite3.Error:
                log.warning("could not look into %s", o["slug"], exc_info=True)
        return found

    # ---- running -----------------------------------------------------------------
    def start(self) -> None:
        self.mail.start()
        for name, work in (("open", self._open_all), ("keep", self._keep)):
            t = threading.Thread(target=work, name=f"cloud-{name}", daemon=True)
            t.start()
            self.threads.append(t)

    def _open_all(self) -> None:
        """Start every organisation, so that schedules and live syncs run without waiting for a visitor."""
        for o in self.db.all("SELECT slug FROM orgs WHERE status='active' ORDER BY id"):
            if self.stopping.is_set():
                return
            try:
                self.open(o["slug"])
            except Exception:
                log.exception("organisation %s could not be started", o["slug"])

    def _keep(self) -> None:
        look = 0.0
        while not self.stopping.wait(5):
            for org in list(self.orgs.values()):
                try:
                    org.flush()
                except Exception:
                    log.exception("the usage of %s could not be saved", org.slug)
            if time.monotonic() >= look:
                look = time.monotonic() + 600
                try:
                    self.round()
                except Exception:
                    log.exception("the regular work had a problem")

    def round(self, now: float | None = None) -> None:
        """Reminders, a daily backup of the list of organisations, and clearing up."""
        now = now or time.time()
        self.db.run("DELETE FROM signups WHERE expires<?", now)
        self.db.run("DELETE FROM emails WHERE event='letter' AND status<>'queued' AND created<?", now - 3600)
        last = next((b["at"] for b in backup.listed(self.db.folder) if b["why"] == "daily"), 0)
        if time.time() - last >= DAY and self.db.one("SELECT 1 FROM users"):
            with self.db.lock:
                backup.keep(self.db.folder, self.db.db, "daily")
        for o in self.db.all("SELECT o.*, p.name AS plan_name, p.limits FROM orgs o JOIN plans p ON p.id=o.plan WHERE o.status='active'"):
            self._remind(o, now)

    def _remind(self, o: dict, now: float) -> None:
        told, s = json.loads(o["told"]), self.settings()
        page, before = f"{s['public_url']}/o/{o['slug']}/plan", dict(told)
        what = "trial" if o["trial"] else "plan"
        if o["until"]:
            day = time.strftime("%d %B %Y", time.gmtime(o["until"]))
            if now >= o["until"] and told.get("ended") != o["until"]:
                if self.letter(o["email"], f"The {what} of {o['name']} has ended", [f"It ended on {day}. Migrations, live syncs and APIs keep working for {s['grace_days']} more days. After that they stop until you choose a plan. "
                                                                                 "Nothing is deleted, and you can still sign in."], page, "Choose a plan"):
                    told["ended"] = told["soon"] = o["until"]
            elif o["until"] - 3 * DAY <= now < o["until"] and told.get("soon") != o["until"]:
                if self.letter(o["email"], f"The {what} of {o['name']} ends on {day}", ["Choose a plan before then, so that your migrations and APIs keep running."], page, "Choose a plan"):
                    told["soon"] = o["until"]
        limits = {**json.loads(o["limits"]), **json.loads(o["extra"])}
        month = this_month(now)
        used = self.db.one("SELECT * FROM usage WHERE org_id=? AND month=?", o["id"], month) or {}
        for k in NOTHING:
            most = limits.get(k)
            if k == "data" and used:
                used["data"] /= GB
            step = 0 if not most or not used else 100 if used[k] >= most else 80 if used[k] >= most * 0.8 else 0
            if step and told.get(k) not in (f"{month} 100", f"{month} {step}"):
                if self.letter(o["email"], f"{o['name']} has used {'all' if step == 100 else '80%'} of its {LIMITS[k][0].removesuffix(' a month')} for this month",
                               [f"The {o['plan_name']} plan includes {most:,}, and {round(used[k], 2):,} are used. " + ("More are refused until the start of next month." if step == 100 else "At the limit, more are refused until the start of next month.")], page, "See plan and usage"):
                    told[k] = f"{month} {step}"
        if told != before:
            self.db.run("UPDATE orgs SET told=? WHERE id=?", json.dumps(told), o["id"])

    def stop(self) -> None:
        self.stopping.set()
        for slug in list(self.orgs):
            try:
                self.close(slug)
            except Exception:
                log.exception("organisation %s did not stop cleanly", slug)
        self.mail.stop()

    # ---- requests ------------------------------------------------------------------
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/o/"):
            await self._visit(scope, receive, send)
        else:
            await self.front(scope, receive, send)

    async def _visit(self, scope, receive, send) -> None:
        _, _, slug, rest = (scope["path"] + "/").split("/", 3)
        rest = "/" + rest[:-1] if rest else "/"
        org = self.orgs.get(slug) or (await anyio.to_thread.run_sync(self.open, slug) if SLUG.fullmatch(slug) else None)
        if org is None:
            await (await anyio.to_thread.run_sync(self._not_open, slug, rest))(scope, receive, send)
            return
        waited = 0.0
        while org.busy >= AT_ONCE:
            if waited >= 20:
                await JSONResponse({"error": "Too many requests at the same time.", "detail": "Too many requests at the same time. Try again in a moment."}, 503, {"Retry-After": "5"})(scope, receive, send)
                return
            await asyncio.sleep(0.05)
            waited += 0.05
        async def heard():
            message = await receive()
            org.wire += len(message.get("body") or b"")  # an API that writes passes this on to the customer's database
            return message

        async def said(message):
            org.wire += len(message.get("body") or b"")
            await send(message)
        counted = rest.startswith(("/api/", "/internal/"))  # not the pages themselves
        org.busy += 1  # only touched here, on the event loop
        try:
            await org.app({**scope, "path": rest, "raw_path": rest.encode(), "root_path": ""}, heard if counted else receive, said if counted else send)
        finally:
            org.busy -= 1

    def _not_open(self, slug: str, rest: str):
        row = self.db.one("SELECT name, status FROM orgs WHERE slug=?", slug)
        s = self.settings()
        help_ = f" Write to {s['support_email']} if you have questions." if s["support_email"] else ""
        if row is None or row["status"] == "closed":
            status, text = 404, "There is no organisation at this address. Check the spelling."
        elif row["status"] == "pending":
            status, text = 403, f"{row['name']} is waiting for approval by {COMPANY}. You will get an email when it is ready.{help_}"
        else:
            status, text = 403, f"The account of {row['name']} is paused.{help_}"
        if rest.startswith("/api/"):
            return JSONResponse({"error": text}, status)
        if rest.startswith("/internal/") or not (WEB / "index.html").exists():
            return JSONResponse({"detail": text}, status)
        return FileResponse(WEB / "index.html", status, headers={"Cache-Control": "no-cache", "X-Frame-Options": "DENY"})


def create_cloud() -> Cloud:
    """The hosted service with the limits it needs on a shared server."""
    from . import network
    network.protect(os.environ.get("DBFABRIC_ALLOW_NETWORKS", ""))
    from .store import data_dir
    return Cloud(data_dir(), int(os.environ.get("DBFABRIC_JOBS") or 8))
