"""The web server. The console's own calls are under /internal, reports from servers come in at /agent/report."""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import COMPANY, PRODUCT, __version__, alerts, apps, aws, benchmark, dashboard, diagram, fixes, inventory, link, mail, manual, plans, protection, providers, report, savings, security, server, standards, tagging, web
from .checks import ALL, SEVERITIES
from .engine import OPEN, Engine, examine, narrowed, next_time, summary
from .providers import KINDS, LABELS, LIMIT, Problem
from .store import Store

log = logging.getLogger("scanfabric")
STATIC = Path(__file__).parent / "static"
COOKIE = "scanfabric"
BUILD = (Path(__file__).parent / "BUILD").read_text().strip() if (Path(__file__).parent / "BUILD").is_file() else ""  # the installer writes it
CONSOLE = re.search(r"assets/(index-[\w-]+\.js)", (STATIC / "index.html").read_text())  # a page that runs another one is from before an update
Password = Field(min_length=10, max_length=200)
USED = Query("", pattern="^(now|idle|unknown|30|90)?$")
Email = Field(min_length=5, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class SetupIn(BaseModel):
    code: str = Field(max_length=40)
    company: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    email: str = Email
    password: str = Password


class SignupIn(BaseModel):
    company: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    email: str = Email
    password: str = Password
    plan: str = Field("", max_length=40)


class TicketIn(BaseModel):
    ticket: str = Field(max_length=4000)
    password: str = Password


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Password


class PlatformIn(BaseModel):
    kind: Literal["aws", "azure", "gcp", "web"]
    name: str = Field(min_length=1, max_length=100)
    config: dict[str, str | bool | None]
    secrets: dict[str, str] = {}
    id: int | None = None  # when testing a change: whose saved secrets to use


class ScheduleIn(BaseModel):
    every: Literal["", "day", "week"] = ""
    hour: int = Field(3, ge=0, le=23)
    day: int = Field(0, ge=0, le=6)
    zone: str = Field("UTC", max_length=60)


class AcceptIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    why: str = Field(min_length=3, max_length=1000)
    days: int | None = Field(None, ge=1, le=3650)


class DismissIn(BaseModel):
    why: str = Field(min_length=3, max_length=1000)


class FixIn(BaseModel):
    kind: Literal["finding", "saving"]
    id: int
    seal: str = Field("", max_length=64)  # of the preview that was confirmed


class FixingIn(BaseModel):
    account: str = Field(min_length=1, max_length=100)
    on: bool


class TagRule(BaseModel):
    key: str = Field(min_length=1, max_length=63)
    values: list[str] = Field([], max_length=100)


class TagRulesIn(BaseModel):
    rules: list[TagRule] = Field(max_length=30)


class IdsIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)


class ReviewIn(BaseModel):
    met: bool | None = None
    note: str = Field("", max_length=1000)


class UserIn(BaseModel):
    email: str = Email
    name: str = Field(min_length=1, max_length=100)
    role: Literal["reader", "maintainer", "admin"]


class UserChange(BaseModel):
    role: Literal["reader", "maintainer", "admin"] | None = None
    disabled: bool | None = None
    reset: bool = False


class OrgIn(BaseModel):
    company: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    email: str = Email
    plan: str = Field(max_length=40)


class OrgChange(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    plan: str = Field(max_length=40)
    until: float | None = None
    state: Literal["active", "waiting", "closed"]
    extra: dict[str, int | bool | None] = {}
    note: str = Field("", max_length=2000)


class PaymentIn(BaseModel):
    amount: float = Field(ge=0, le=1e9)
    reference: str = Field("", max_length=200)
    months: int = Field(ge=1, le=36)


class AskIn(BaseModel):
    plan: str = Field(max_length=40)
    message: str = Field("", max_length=1000)


def new_org(store: Store, name: str, plan: str, state: str = "active", days: int = 0) -> int:
    now = time.time()
    return store.run("INSERT INTO orgs(name, plan, until, trial, state, created, external_id, enroll) VALUES (?,?,?,?,?,?,?,?)", name.strip(), plan, now + days * plans.DAY if days else None, int(bool(days)), state, now,
                     "sf-" + secrets.token_hex(16), "sft_" + secrets.token_urlsafe(24))


def new_user(store: Store, org: int, email: str, name: str, password: str, role: str, operator: bool = False, must_change: bool = False, hashed: bool = False) -> int:
    if not mail.ADDRESS.fullmatch(email.strip()):
        raise HTTPException(400, "This is not an email address.")
    try:
        return store.run("INSERT INTO users(org_id, email, name, password, role, operator, must_change, created) VALUES (?,?,?,?,?,?,?,?)", org, email.strip().lower(), name.strip(),
                         password if hashed else security.hash_password(password), role, int(operator), int(must_change), time.time())
    except sqlite3.IntegrityError:
        raise HTTPException(409, "This email address already has an account.") from None


def create_app(store: Store | None = None, clock: bool = True) -> FastAPI:
    store = store or Store()
    engine = Engine(store)
    throttle, signups, bad_tokens = security.Throttle(), security.Throttle(5, 3600), security.Throttle(20, 900)
    identity: dict[str, Any] = {"at": 0.0, "is": None}

    @asynccontextmanager
    async def life(_: FastAPI):
        if clock:
            engine.start_clock()
        yield
        engine.close()

    app = FastAPI(title=PRODUCT, docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    app.state.store, app.state.engine = store, engine

    # ---- every request ---------------------------------------------------------
    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        most = {"/agent/report": server.MOST, "/internal/tags/upload": tagging.SIZE}.get(path, 200_000)
        size = request.headers.get("content-length", "")
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            if not size.isdigit() or int(size) > most:
                if request.method != "DELETE" or size:
                    return JSONResponse({"detail": "The request is too large, or does not say how large it is."}, 413)
            # A page on another site cannot send this header, so it cannot act for somebody who is signed in here.
            if path.startswith("/internal") and request.headers.get("x-scanfabric") != "1":
                return JSONResponse({"detail": "The request did not come from the console."}, 403)
        fabric = link.fabric_url(request)
        carried = {"Access-Control-Allow-Origin": fabric, "Vary": "Origin"} if path == "/platform/signup" and fabric else {}  # DB Fabric's page brings a ticket
        if carried and request.method == "OPTIONS":
            return Response(None, 204, headers={**carried, "Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "600"})
        r = await call_next(request)
        r.headers.update(carried)
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "same-origin"
        r.headers.setdefault("Content-Security-Policy", f"default-src 'self'; connect-src 'self' {fabric}; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
        if request.url.scheme == "https":
            r.headers["Strict-Transport-Security"] = "max-age=31536000"
        if path.startswith("/internal"):
            r.headers["Cache-Control"] = "no-store"
            r.headers["X-Console"] = CONSOLE[1] if CONSOLE else ""
        return r

    @app.exception_handler(Problem)
    async def problem(_: Request, exc: Problem):
        return JSONResponse({"detail": str(exc)}, 400)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError):
        e = exc.errors()[0]
        field = str(e["loc"][-1]).replace("_", " ")
        kinds = {"string_too_short": "is too short", "string_too_long": "is too long", "missing": "is missing"}
        text = "The password needs at least 10 characters." if field in ("password", "new") and e["type"] == "string_too_short" else f"“{field}” {kinds.get(e['type'], 'is not valid')}."
        return JSONResponse({"detail": text}, 400)

    def client(request: Request) -> str:
        return request.client.host if request.client else ""

    def signed_in(request: Request) -> dict:
        me = security.session_user(store, request.cookies.get(COOKIE))
        if not me:
            raise HTTPException(401, "Sign in first.")
        return me | {"client": client(request), "org": store.one("SELECT * FROM orgs WHERE id=?", me["org_id"])}

    def needs(role: str):
        def who(me: dict = Depends(signed_in)) -> dict:
            if me["must_change"]:
                raise HTTPException(403, "Choose your own password first.")
            if security.ROLES.index(me["role"]) < security.ROLES.index(role):
                raise HTTPException(403, f"This needs the {role} role.")
            return me
        return who
    reader, maintainer, admin = needs("reader"), needs("maintainer"), needs("admin")

    def operator(me: dict = Depends(admin)) -> dict:
        if not me["operator"]:
            raise HTTPException(404, "This page does not exist.")
        return me

    def note(me: dict, action: str, target: str = "") -> None:
        store.record(me["org_id"], me["email"], action, target, me["client"])

    def enter(request: Request, uid: int, r: Response | None = None) -> Response:
        r = r or JSONResponse({"ok": True})
        r.set_cookie(COOKIE, security.open_session(store, uid), max_age=security.SESSION, httponly=True, samesite="lax", secure=request.url.scheme == "https")
        return r

    def address(request: Request) -> str:
        return plans.settings(store)["public_url"] or str(request.base_url).rstrip("/")

    def shows_cis(org: dict) -> bool:
        return org["plan"] == plans.OWN or bool(plans.settings(store)["show_cis"])

    def platform(tid: int, me: dict) -> dict:
        row = store.one("SELECT * FROM targets WHERE id=? AND org_id=?", tid, me["org_id"])
        if not row:
            raise HTTPException(404, "This platform does not exist any more.")
        return row

    def may_fix(org: dict) -> bool:
        """The company that runs the service decides whether customers can run fixes at all."""
        return org["plan"] == plans.OWN or bool(plans.settings(store)["fixes"])

    def chosen(target: int | None, me: dict) -> int | None:
        return platform(target, me)["id"] if target else None

    # ---- open to everybody --------------------------------------------------------
    @app.get("/health")
    def health():
        store.one("SELECT 1")
        return {"ok": True, "version": __version__, "build": BUILD}

    @app.get("/platform/info")
    def info():
        c = plans.settings(store)
        return JSONResponse({"product": PRODUCT, "mode": c["signup"], "plans": plans.plans(store), "terms": c["terms"], "privacy": c["privacy"]}, headers={"Access-Control-Allow-Origin": "*"})

    @app.get("/internal/session")
    def session(request: Request):
        me, c = security.session_user(store, request.cookies.get(COOKIE)), plans.settings(store)
        org = me and store.one("SELECT * FROM orgs WHERE id=?", me["org_id"])
        return {"version": __version__, "build": BUILD, "product": PRODUCT, "company": COMPANY, "setup": not store.one("SELECT id FROM users LIMIT 1"), "signup": c["signup"], "fabric": link.fabric_url(request), "terms": c["terms"], "privacy": c["privacy"],
                "user": me and {"email": me["email"], "name": me["name"], "role": me["role"], "operator": bool(me["operator"]), "must_change": bool(me["must_change"])},
                "org": org and {"name": org["name"], "own": org["plan"] == plans.OWN, "plan": plans.plan(store, org["plan"])["name"], "state": plans.state(org), "until": org["until"], "cis": shows_cis(org), "fixes": may_fix(org), "waiting": store.one("SELECT count(*) AS n FROM orgs WHERE state='waiting' OR wanted<>''")["n"] if me["operator"] else 0}, "preview": [k for k in KINDS if k in c["preview"]]}

    @app.post("/internal/setup")
    def setup(body: SetupIn, request: Request):
        if throttle.blocked("setup"):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        with store.lock:
            code = security.setup_code(store)
            if code is None:
                raise HTTPException(409, "An account already exists. Sign in instead.")
            if not secrets.compare_digest(code.encode(), body.code.strip().encode()):
                throttle.count("setup")
                raise HTTPException(400, "That setup code is not right. The installer printed it, and it is in the setup-code file in the data folder.")
            with store.together():
                org = new_org(store, body.company, plans.OWN)
                uid = new_user(store, org, body.email, body.name, body.password, "admin", operator=True)
            security.setup_code(store)
        store.record(org, body.email, "First account created", client=client(request))
        return enter(request, uid)

    @app.post("/internal/login")
    def login(body: LoginIn, request: Request):
        who = f"{client(request)} {body.email.strip().lower()}"
        if throttle.blocked(who):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        user = security.check_login(store, body.email.strip(), body.password)
        known = user or store.one("SELECT org_id FROM users WHERE email=?", body.email.strip())
        if not user:
            throttle.count(who)
            store.record(known and known["org_id"], body.email.strip(), "Sign-in refused", client=client(request))
            raise HTTPException(400, "The email address or password is not right.")
        if store.one("SELECT state FROM orgs WHERE id=?", user["org_id"])["state"] == "closed":
            raise HTTPException(403, "This organisation is closed. Write to us if that is a mistake.")
        throttle.clear(who)
        store.record(user["org_id"], user["email"], "Signed in", client=client(request))
        return enter(request, user["id"])

    @app.post("/internal/logout")
    def logout(request: Request):
        store.run("DELETE FROM sessions WHERE token=?", security.sha(request.cookies.get(COOKIE) or ""))
        r = JSONResponse({"ok": True})
        r.delete_cookie(COOKIE)
        return r

    @app.post("/internal/password")
    def password(body: PasswordIn, request: Request, me: dict = Depends(signed_in)):
        if throttle.blocked(f"password {me['id']}"):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        if not security.verify_password(body.current, store.one("SELECT password FROM users WHERE id=?", me["id"])["password"]):
            throttle.count(f"password {me['id']}")
            raise HTTPException(400, "The current password is not right.")
        if body.new == body.current:
            raise HTTPException(400, "Choose a password that differs from the current one.")
        store.run("UPDATE users SET password=?, must_change=0 WHERE id=?", security.hash_password(body.new), me["id"])
        store.run("DELETE FROM sessions WHERE user_id=? AND token<>?", me["id"], security.sha(request.cookies[COOKIE]))
        note(me, "Own password changed")
        return {"ok": True}

    # ---- signing up -------------------------------------------------------------------
    def trial(plan: str) -> tuple[str, int]:
        every = plans.plans(store)
        p = next((p for p in every if p["id"] == plan and p.get("price_month") is not None), every[0])
        return p["id"], p.get("trial_days") or 0

    @app.post("/internal/signup")
    def signup(body: SignupIn, request: Request):
        c, who = plans.settings(store), f"signup {client(request)}"
        if c["signup"] == "closed":
            raise HTTPException(403, "Sign-up is closed at the moment.")
        if signups.blocked(who):
            raise HTTPException(429, "Too many attempts. Try again in an hour.")
        signups.count(who)
        email = body.email.strip().lower()
        if not mail.ADDRESS.fullmatch(email):
            raise HTTPException(400, "This is not an email address.")
        said = {"next": "email" if c["smtp_host"] else "wait"}
        data = json.dumps({"company": body.company, "name": body.name, "email": email, "password": security.hash_password(body.password), "plan": body.plan})
        taken = store.one("SELECT id FROM users WHERE email=?", email)
        if c["smtp_host"]:  # the answer is the same whether or not the address has an account
            token = secrets.token_urlsafe(32)
            if taken:
                mail.send(c, email, f"You already have an account in {PRODUCT}", f"Somebody tried to sign up with this email address, which already has an account.\n\nSign in here: {address(request)}/\n\nIf it was not you, ignore this email.\n")
            else:
                store.run("DELETE FROM links WHERE expires<?", time.time())
                store.run("INSERT INTO links(token, kind, email, data, expires) VALUES (?,?,?,?,?)", security.sha(token), "signup", email, data, time.time() + 86400)
                mail.send(c, email, f"Confirm your email address for {PRODUCT}", f"Welcome to {PRODUCT}.\n\nConfirm your email address here:\n{address(request)}/confirm#{token}\n\nThe link works for one day. If you did not sign up, ignore this email.\n")
            return said
        if c["signup"] != "approval":
            raise HTTPException(403, "Sign-up is closed at the moment.")
        if taken:
            raise HTTPException(409, "This email address already has an account.")
        join(json.loads(data), "waiting", request)
        return said

    def join(d: dict, state: str, request: Request) -> int:
        plan, days = trial(d["plan"])
        with store.together():
            org = new_org(store, d["company"], plan, state, days)
            uid = new_user(store, org, d["email"], d["name"], d["password"], "admin", hashed=True)
        store.record(org, d["email"], "Signed up", d["company"], client(request))
        return uid

    @app.post("/platform/signup")
    def signup_with_ticket(body: TicketIn, request: Request):
        """Somebody chose this product, or both, on the sign-up page of DB Fabric. The ticket is from there."""
        mode, who = plans.settings(store)["signup"], f"signup {client(request)}"
        if mode == "closed":
            raise HTTPException(403, "Sign-up is closed at the moment.")
        if signups.blocked(who):
            raise HTTPException(429, "Too many attempts. Try again in an hour.")
        signups.count(who)
        d = link.read(body.ticket)
        if not d:
            raise HTTPException(400, "This sign-up is too old. Sign up again.")
        if not mail.ADDRESS.fullmatch(d["email"]):
            raise HTTPException(400, "This is not an email address.")
        state = "active" if mode == "open" and d["confirmed"] else "waiting"
        join({"company": d["company"][:100], "name": d["name"][:100], "email": d["email"], "plan": d["plan"], "password": security.hash_password(body.password)}, state, request)
        return {"state": state}

    @app.post("/internal/confirm")
    def confirm(body: dict[str, str], request: Request):
        with store.lock:
            row = store.one("SELECT * FROM links WHERE token=? AND kind='signup' AND expires>?", security.sha(str(body.get("token") or "")), time.time())
            if not row:
                raise HTTPException(400, "This link was used already or is too old. Sign up again.")
            store.run("DELETE FROM links WHERE email=?", row["email"])
            uid = join(json.loads(row["data"]), "active" if plans.settings(store)["signup"] == "open" else "waiting", request)
        return enter(request, uid)

    # ---- where things stand ---------------------------------------------------------------
    def shown_scan(s: dict | None) -> dict | None:
        return s and {**{k: s[k] for k in ("id", "target_id", "status", "actor", "created", "started", "finished", "total", "done", "error")}, "notes": json.loads(s["notes"]), "summary": json.loads(s["summary"]) if s["summary"] else None}

    @app.get("/internal/overview")
    def overview(target: int | None = None, me: dict = Depends(reader)):
        tid = chosen(target, me)
        where, args = narrowed(me["org_id"], tid)
        with store.lock:
            now = [dict(r) for r in store.db.execute(f"SELECT target_id, account, account_name, count(*) AS n, sum(severity=0) AS critical, sum(severity=1) AS high, sum(severity=2) AS medium FROM findings WHERE {where} AND {OPEN} "
                                                     "GROUP BY target_id, account ORDER BY critical DESC, high DESC, n DESC LIMIT 12", args)]
            fixed = store.db.execute(f"SELECT count(*) FROM findings WHERE {where} AND state='fixed' AND fixed>:now-30*86400", args).fetchone()[0]
            new = store.db.execute(f"SELECT count(*) FROM findings WHERE {where} AND {OPEN} AND first_seen>:now-7*86400", args).fetchone()[0]
        return {**summary(store, me["org_id"], tid), "fixed": fixed, "new": new, "worst": now, "areas": areas(me, tid), "first": [c for c in check_rows(me, tid) if c["open"]][:6], **dashboard.more(store, me["org_id"], tid)}

    def check_rows(me: dict, target: int | None, account: str = "") -> list[dict]:
        where, args = narrowed(me["org_id"], target, account)
        with store.lock:
            looked = {r["check_id"]: dict(r) for r in store.db.execute(f"SELECT check_id, sum(passed) AS passed, sum(failed) AS failed, sum(error IS NOT NULL) AS errors, count(*) AS places FROM results WHERE {where} GROUP BY check_id", args)}
            wrong = {r["check_id"]: dict(r) for r in store.db.execute(f"SELECT check_id, count(*) AS open, min(severity) AS worst, min(name) AS example, min(title) AS title FROM findings WHERE {where} AND {OPEN} GROUP BY check_id", args)}
            taken = {r[0]: r[1] for r in store.db.execute(f"SELECT check_id, count(*) FROM findings WHERE {where} AND state='open' AND accepted IS NOT NULL AND (accepted_until IS NULL OR accepted_until>=:now) GROUP BY check_id", args)}
        out = []
        for cid, r in looked.items():
            c = ALL.get(cid)
            if c:
                w = wrong.get(cid, {})
                out.append({"id": cid, "title": c.title, "severity": SEVERITIES[w["worst"]] if w else c.severity, "area": c.area, "provider": c.provider, "open": w.get("open", 0), "example": w.get("example"), "passed": r["passed"],
                            "accepted": taken.get(cid, 0), "errors": r["errors"], "places": r["places"], "looked": r["passed"] + r["failed"]})
        return sorted(out, key=lambda c: (not c["open"], SEVERITIES.index(c["severity"]), -c["open"], c["title"]))

    def areas(me: dict, target: int | None) -> list[dict]:
        out: dict[str, dict] = {}
        for c in check_rows(me, target):
            if c["looked"] or c["open"]:
                a = out.setdefault(c["area"], {"area": c["area"], "good": 0, "all": 0})
                a["all"] += 1
                a["good"] += not c["open"]
        return sorted(out.values(), key=lambda a: a["good"] / a["all"])

    @app.get("/internal/protection")
    def protected(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        return protection.review(store, me["org_id"], chosen(target, me), account)

    @app.get("/internal/docs")
    def documentation(me: dict = Depends(reader)):
        return [t for t in manual.topics() if me["operator"] or not t["operator"]]

    @app.get("/internal/docs/img/{name}")
    def documentation_picture(name: str, me: dict = Depends(reader)):
        file = manual.picture(name)
        if not file:
            raise HTTPException(404, "This picture does not exist.")
        return FileResponse(file)

    @app.get("/internal/standards")
    def all_standards(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        return standards.review(store, me["org_id"], chosen(target, me), account)

    @app.get("/internal/standards/{key}")
    def one_standard(key: str, target: int | None = None, account: str = "", me: dict = Depends(reader)):
        if key not in standards.STANDARDS:
            raise HTTPException(404, "This standard does not exist.")
        return standards.review(store, me["org_id"], chosen(target, me), account, key)[0]

    @app.get("/internal/alerts")
    def from_clouds(target: int | None = None, account: str = "", service: str = "", level: str = "", text: str = "", me: dict = Depends(reader)):
        tid = chosen(target, me)
        return {"services": alerts.services(store, me["org_id"], tid, account), **alerts.groups(store, me["org_id"], tid, account, service, level, text)}

    @app.get("/internal/alerts/{aid}")
    def one_alert(aid: int, target: int | None = None, account: str = "", me: dict = Depends(reader)):
        got = alerts.group(store, me["org_id"], aid, chosen(target, me), account)
        if not got:
            raise HTTPException(404, "This finding is not open any more.")
        return got

    @app.get("/internal/checks")
    def checks(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        return check_rows(me, chosen(target, me), account)

    @app.get("/internal/checks/{cid}")
    def one_check(cid: str, target: int | None = None, account: str = "", show: Literal["open", "accepted", "fixed"] = "open", offset: int = 0, me: dict = Depends(reader)):
        c = ALL.get(cid)
        if not c:
            raise HTTPException(404, "This check does not exist.")
        where, args = narrowed(me["org_id"], chosen(target, me), account)
        args |= {"check": cid, "offset": max(0, offset)}
        state = {"open": OPEN, "accepted": "state='open' AND accepted IS NOT NULL AND (accepted_until IS NULL OR accepted_until>=:now)", "fixed": "state='fixed'"}
        with store.lock:
            rows = [dict(r) for r in store.db.execute(f"SELECT * FROM findings WHERE {where} AND check_id=:check AND {state[show]} ORDER BY severity, account_name, region, name LIMIT 100 OFFSET :offset", args)]
            counts = {k: store.db.execute(f"SELECT count(*) FROM findings WHERE {where} AND check_id=:check AND {s}", args).fetchone()[0] for k, s in state.items()}
            errors = [dict(r) for r in store.db.execute(f"SELECT account, account_name, region, error FROM results WHERE {where} AND check_id=:check AND error IS NOT NULL LIMIT 60", args)]
            passed = store.db.execute(f"SELECT sum(passed) FROM results WHERE {where} AND check_id=:check", args).fetchone()[0]
        cis, about = shows_cis(me["org"]), inventory.facts(store, me["org_id"], rows)
        return {"id": cid, "title": c.title, "severity": c.severity, "area": c.area, "provider": c.provider, "why": c.why, "fix": c.fix, "link": c.link, "aws": c.aws, "cis": [n.rstrip("~") for n in c.cis] if cis else [], "passed": passed or 0,
                "counts": counts, "errors": errors, "findings": [{**{k: r[k] for k in ("id", "account", "account_name", "region", "resource", "name", "detail", "title", "first_seen", "last_seen", "fixed", "accepted", "accepted_by", "accepted_why", "accepted_until")},
                                                                 "severity": SEVERITIES[r["severity"]], "command": report.command(r), "about": about.get(r["id"])} for r in rows], "fixable": cid in fixes.ALL and may_fix(me["org"])}

    def mine(ids: list[int], me: dict) -> list[dict]:
        out = []
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            out += store.all(f"SELECT id, check_id, name FROM findings WHERE org_id=? AND id IN ({','.join('?' * len(part))})", me["org_id"], *part)
        if not out:
            raise HTTPException(404, "These findings do not exist any more.")
        return out

    @app.post("/internal/findings/accept")
    def accept(body: AcceptIn, me: dict = Depends(maintainer)):
        found, now = mine(body.ids, me), time.time()
        with store.together():
            for f in found:
                store.run("UPDATE findings SET accepted=?, accepted_until=?, accepted_by=?, accepted_why=? WHERE id=?", now, now + body.days * 86400 if body.days else None, me["email"], body.why.strip(), f["id"])
        note(me, f"{len(found)} finding{'s' if len(found) != 1 else ''} accepted", f"{ALL[found[0]['check_id']].title}: {found[0]['name']}. {body.why}")
        return {"done": len(found)}

    @app.post("/internal/findings/reopen")
    def reopen(body: IdsIn, me: dict = Depends(maintainer)):
        found = mine(body.ids, me)
        with store.together():
            for f in found:
                store.run("UPDATE findings SET accepted=NULL, accepted_until=NULL, accepted_by=NULL, accepted_why=NULL WHERE id=?", f["id"])
        note(me, f"{len(found)} finding{'s' if len(found) != 1 else ''} opened again", ALL[found[0]["check_id"]].title)
        return {"done": len(found)}

    # ---- saving money -------------------------------------------------------------------------
    @app.get("/internal/savings")
    def all_savings(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        tid = chosen(target, me)
        found, gone = savings.rows(store, me["org_id"], tid, account), savings.rows(store, me["org_id"], tid, account, True)
        by: dict[tuple, list[dict]] = {}
        groups: dict[str, list[dict]] = {}
        for r in found:
            by.setdefault((r["target_id"], r["account"]), []).append(r)
            groups.setdefault(r["saver"], []).append(r)
        keep = ("id", "target_id", "account", "account_name", "region", "name", "detail", "monthly", "currency", "dismissed_by", "dismissed_why")
        out = []
        for k, rs in groups.items():
            s = savings.ALL[k]
            out.append({"id": k, "title": s.title, "why": s.why, "fix": s.fix, "link": s.link, "provider": s.provider, "n": len(rs), "saving": savings.total(rs), "fixable": k in fixes.ALL and may_fix(me["org"]), "found": [{**{c: r[c] for c in keep}, "options": json.loads(r["options"])} for r in rs[:200]]})
        where, args = narrowed(me["org_id"], tid, account)
        with store.lock:
            errors = [dict(r) for r in store.db.execute(f"SELECT error, count(DISTINCT account) AS accounts, count(*) AS n FROM saving_errors WHERE {where} GROUP BY error ORDER BY n DESC LIMIT 6", args)]
            looked = store.db.execute(f"SELECT count(*) FROM results WHERE {where} AND check_id NOT LIKE 'srv-%' AND check_id NOT LIKE 'web-%'", args).fetchone()[0]
        return {"saving": savings.total(found), "n": len(found), "scanned": bool(looked), "errors": errors, "groups": sorted(out, key=lambda g: (-max(g["saving"].values(), default=0), g["title"])),
                "accounts": sorted(({"target_id": t, "account": a, "name": rs[0]["account_name"], "n": len(rs), "saving": savings.total(rs)} for (t, a), rs in by.items()), key=lambda x: -max(x["saving"].values(), default=0)),
                "dismissed": [{**{c: r[c] for c in keep}, "title": savings.ALL[r["saver"]].title} for r in gone[:200]]}

    @app.get("/internal/savings.csv")
    def savings_csv(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        return Response(savings.as_csv(savings.rows(store, me["org_id"], chosen(target, me), account), report.cell), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="savings-{time.strftime("%Y-%m-%d")}.csv"'})

    def one_saving(sid: int, me: dict) -> dict:
        r = store.one("SELECT * FROM savings WHERE id=? AND org_id=?", sid, me["org_id"])
        if not r:
            raise HTTPException(404, "This recommendation does not exist any more.")
        return r

    @app.post("/internal/savings/{sid}/dismiss")
    def dismiss(sid: int, body: DismissIn, me: dict = Depends(maintainer)):
        r = one_saving(sid, me)
        store.run("UPDATE savings SET dismissed=?, dismissed_by=?, dismissed_why=? WHERE id=?", time.time(), me["email"], body.why.strip(), sid)
        note(me, "Cost recommendation dismissed", f"{r['name']}: {body.why}")
        return {"ok": True}

    @app.post("/internal/savings/{sid}/restore")
    def restore(sid: int, me: dict = Depends(maintainer)):
        note(me, "Cost recommendation brought back", one_saving(sid, me)["name"])
        store.run("UPDATE savings SET dismissed=NULL, dismissed_by=NULL, dismissed_why=NULL WHERE id=?", sid)
        return {"ok": True}

    # ---- fixes: the only calls here that change something in a customer's account ----------------------
    busy: set[tuple[str, int]] = set()

    def fixer(me: dict = Depends(admin)) -> dict:
        if not may_fix(me["org"]):
            raise HTTPException(403, "Fixes from here are not available. Follow the steps by hand.")
        plans.need_active(me["org"])
        return me

    def aws_platform(tid: int, me: dict) -> tuple[dict, dict, dict]:
        t = platform(tid, me)
        if t["kind"] != "aws":
            raise HTTPException(400, "Fixes from here work in AWS accounts only.")
        return t, json.loads(t["config"]), store.unseal(t["secrets"])

    @app.put("/internal/platforms/{tid}/fixing")
    def set_fixing(tid: int, body: FixingIn, me: dict = Depends(admin)):
        t = platform(tid, me)
        config, hidden = json.loads(t["config"]), store.unseal(t["secrets"])
        if not store.one("SELECT 1 FROM results WHERE target_id=? AND account=? LIMIT 1", tid, body.account):
            raise HTTPException(404, "This account has not been scanned.")
        if body.on:
            fixer(me)
            here = works_as()
            if me["org"]["plan"] != plans.OWN and here and here["account"] == body.account:
                raise HTTPException(400, "This account belongs to the service itself.")
            if throttle.blocked(f"connect {me['org_id']}"):
                raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
            try:
                tagging.ready(t["kind"], config, hidden, me["org"]["external_id"], body.account)
            except Problem:
                throttle.count(f"connect {me['org_id']}")
                raise
            store.run("INSERT OR REPLACE INTO fixing(target_id, account, org_id, actor, at) VALUES (?,?,?,?,?)", tid, body.account, me["org_id"], me["email"], time.time())
        else:
            store.run("DELETE FROM fixing WHERE target_id=? AND account=?", tid, body.account)
        note(me, f"{'Fixes' if t['kind'] == 'aws' else 'Adding tags'} turned {'on' if body.on else 'off'}", f"{t['name']}, account {body.account}")
        return {"ok": True}

    def the_job(body: FixIn, me: dict) -> tuple[dict, fixes.Job]:
        if body.kind == "finding":
            row = store.one("SELECT * FROM findings WHERE id=? AND org_id=? AND state='open'", body.id, me["org_id"])
            which = row and row["check_id"]
        else:
            row = store.one("SELECT * FROM savings WHERE id=? AND org_id=?", body.id, me["org_id"])
            which = row and row["saver"]
        if not row:
            raise HTTPException(404, "This is not open any more.")
        if which not in fixes.ALL:
            raise HTTPException(400, "There is no automatic fix for this, because it could interrupt or delete something. Follow the steps by hand.")
        if not store.one("SELECT 1 FROM fixing WHERE target_id=? AND account=? AND org_id=?", row["target_id"], row["account"], me["org_id"]):
            raise HTTPException(409, "Fixes are off for this account.")
        _, config, hidden = aws_platform(row["target_id"], me)
        return row, fixes.Job(config, hidden, me["org"]["external_id"], which, row)

    @app.get("/internal/fixes/where")
    def fix_where(kind: Literal["finding", "saving"], id: int, me: dict = Depends(fixer)):
        """Whether fixes are on for the account of a finding, and how to turn them on."""
        row = store.one(f"SELECT target_id, account, account_name FROM {'findings' if kind == 'finding' else 'savings'} WHERE id=? AND org_id=?", id, me["org_id"])
        if not row:
            raise HTTPException(404, "This is not open any more.")
        _, config, _ = aws_platform(row["target_id"], me)
        return {**row, "on": bool(store.one("SELECT 1 FROM fixing WHERE target_id=? AND account=?", row["target_id"], row["account"])), "role": fixes.ROLE, **{k: config.get(k) for k in ("whole", "auth")}}

    @app.post("/internal/fixes/preview")
    def preview_fix(body: FixIn, me: dict = Depends(fixer)):
        row, job = the_job(body, me)
        plan = job.look()
        return {"done": plan is None, "account": row["account"], "account_name": row["account_name"], "name": row["name"], **(job.shown(plan) if plan else {})}

    @app.post("/internal/fixes/run")
    def run_fix(body: FixIn, me: dict = Depends(fixer)):
        with store.lock:
            if (body.kind, body.id) in busy:
                raise HTTPException(409, "This fix is running already.")
            busy.add((body.kind, body.id))
        try:
            row, job = the_job(body, me)
            plan = job.look()
            if plan is None:
                raise HTTPException(409, "This was fixed already. Scan again to update the list.")
            shown = job.shown(plan)
            if not secrets.compare_digest(shown["seal"].encode(), body.seal.encode()):
                raise HTTPException(409, "Something changed in the account since you looked. Look at the fix again before you run it.")
            run = store.run("INSERT INTO fix_runs(org_id, at, actor, client, account, account_name, region, name, title, call, was, becomes, undo, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'running')", me["org_id"], time.time(), me["email"], me["client"],
                            row["account"], row["account_name"], job.region, row["name"], shown["title"], json.dumps(shown["call"]), plan.before, plan.after, shown["undo"])
            where = f"{shown['title']}: {row['name']} in {row['account_name']} ({row['account']})"
            note(me, "Fix started", where)
            try:
                seen = job.run(plan)
            except Problem as exc:
                store.run("UPDATE fix_runs SET status='failed', error=? WHERE id=?", str(exc), run)
                note(me, "Fix failed", f"{where}. {exc}")
                raise
            except Exception:
                log.exception("fix %s broke", run)
                store.run("UPDATE fix_runs SET status='unknown', error='It stopped with an error. Look in AWS whether the change was made.' WHERE id=?", run)
                raise
            store.run("UPDATE fix_runs SET status=? WHERE id=?", "done" if seen else "started", run)
            if seen and body.kind == "finding":
                store.run("UPDATE findings SET state='fixed', fixed=? WHERE id=?", time.time(), row["id"])
            elif seen:
                store.run("DELETE FROM savings WHERE id=?", row["id"])
            note(me, "Fix done" if seen else "Fix accepted by AWS", where)
            return {"seen": seen, "undo": shown["undo"]}
        finally:
            busy.discard((body.kind, body.id))

    @app.get("/internal/fixes")
    def fix_history(me: dict = Depends(reader)):
        return [{**r, "call": json.loads(r["call"])} for r in store.all("SELECT id, at, actor, account, account_name, region, name, title, call, was, becomes, undo, status, error FROM fix_runs WHERE org_id=? ORDER BY id DESC LIMIT 200", me["org_id"])]

    # ---- what is there, and its tags ----------------------------------------------------------------
    @app.get("/internal/inventory")
    def whole_inventory(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        tid = chosen(target, me)
        where, args = narrowed(me["org_id"], tid, account)
        with store.lock:
            errors = [dict(r) for r in store.db.execute(f"SELECT kind, error, count(DISTINCT account) AS accounts, count(DISTINCT region) AS regions FROM resource_errors WHERE {where} GROUP BY kind, error ORDER BY accounts DESC, regions DESC LIMIT 12", args)]
        looked = store.one("SELECT 1 FROM resources WHERE org_id=? LIMIT 1", me["org_id"])
        return {**inventory.overview(inventory.rows(store, me["org"], tid, account), inventory.rules(store, me["org"])), "errors": errors, "scanned": bool(looked), "may_tag": may_fix(me["org"])}

    @app.get("/internal/map")
    def connections(target: int, account: str = Query(max_length=200), rid: str = Query(max_length=1000), me: dict = Depends(reader)):
        """The flow diagram and the map of one resource."""
        got = diagram.picture(store, me["org_id"], chosen(target, me), account, rid)
        if not got:
            raise HTTPException(404, "This resource is not in the inventory. It may have been deleted, or the next scan lists it.")
        return got

    def wanted_rows(me: dict, target: int | None, account: str, kind: str, text: str, missing: str, used: str) -> list[dict]:
        found = inventory.rows(store, me["org"], chosen(target, me), account, kind, text.strip())
        if used:
            found = sorted((r for r in found if inventory.unused(r, used)), key=lambda r: r["used_at"] or 0)
        if missing == "any":
            return [r for r in found if r["missing"]]
        if missing == "untagged":
            return [r for r in found if not inventory.own_tags(r["tags"])]
        return [r for r in found if missing in r["missing"] + r["wrong"]] if missing else found

    @app.get("/internal/inventory/resources")
    def resources(target: int | None = None, account: str = "", kind: str = "", text: str = "", missing: str = "", used: str = USED, offset: int = 0, me: dict = Depends(reader)):
        """`missing` is a mandatory tag, or any, or untagged."""
        found, at = wanted_rows(me, target, account, kind, text, missing, used), max(0, offset)
        return {"n": len(found), "rows": found[at:at + 50]}

    @app.get("/internal/inventory.xlsx")
    def tag_file(target: int | None = None, account: str = "", kind: str = "", text: str = "", missing: str = "any", used: str = USED, me: dict = Depends(reader)):
        found = wanted_rows(me, target, account, kind, text, missing, used)
        return Response(tagging.workbook(found, inventory.rules(store, me["org"])), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="tags-{time.strftime("%Y-%m-%d")}.xlsx"'})

    @app.put("/internal/tag-rules")
    def set_rules(body: TagRulesIn, me: dict = Depends(admin)):
        out = []
        for r in body.rules:
            key = r.key.strip()
            if not inventory.KEY.fullmatch(key) or key.lower().startswith(("aws:", "azure", "microsoft", "windows", "goog")):
                raise HTTPException(400, f"{key} cannot be a tag in every cloud. Start with a letter, and use letters, digits, spaces and _ - . : = + @.")
            if inventory.as_label(key) in {inventory.as_label(o["key"]) for o in out}:
                raise HTTPException(400, f"{key} is in the list twice. Google Cloud cannot tell such names apart.")
            out.append({"key": key, "values": list(dict.fromkeys(v.strip()[:256] for v in r.values if v.strip()))})
        store.run("INSERT OR REPLACE INTO tag_rules(org_id, rules, actor, at) VALUES (?,?,?,?)", me["org_id"], json.dumps(out), me["email"], time.time())
        note(me, "Mandatory tags changed", ", ".join(r["key"] for r in out) or "none")
        return {"ok": True}

    def tag_job(jid: int, me: dict) -> dict:
        job = store.one("SELECT * FROM tag_jobs WHERE id=? AND org_id=?", jid, me["org_id"])
        if not job:
            raise HTTPException(404, "This upload does not exist any more.")
        return job

    def shown_job(job: dict, me: dict) -> dict:
        places = []
        for r in store.all("SELECT target_id, cloud, account, account_name, count(*) AS n FROM tag_changes WHERE job_id=? GROUP BY target_id, account ORDER BY n DESC", job["id"]):
            t = store.one("SELECT config FROM targets WHERE id=? AND org_id=?", r["target_id"], me["org_id"])
            c = json.loads(t["config"]) if t else {}
            places.append({**r, "on": bool(store.one("SELECT 1 FROM fixing WHERE target_id=? AND account=?", r["target_id"], r["account"])), "role": fixes.ROLE, "whole": bool(c.get("whole")), "auth": c.get("auth", ""), "who": c.get("email") or c.get("client_id") or ""})
        changes = store.all("SELECT id, cloud, account, account_name, region, kind, rid, name, tags, status, error FROM tag_changes WHERE job_id=? ORDER BY CASE status WHEN 'failed' THEN 0 WHEN 'unknown' THEN 1 ELSE 2 END, id LIMIT 200", job["id"])
        counts = {r["status"]: r["n"] for r in store.all("SELECT status, count(*) AS n FROM tag_changes WHERE job_id=? GROUP BY status", job["id"])}
        return {**{k: job[k] for k in ("id", "at", "actor", "file", "status", "finished")}, **json.loads(job["about"]), "accounts": places, "counts": counts, "changes": [{**c, "tags": json.loads(c["tags"])} for c in changes]}

    @app.post("/internal/tags/upload")
    async def upload_tags(request: Request, name: str = "", me: dict = Depends(fixer)):
        raw = await request.body()

        def keep() -> dict:
            got = tagging.read(store, me["org"], raw)
            about = {"rows": got["rows"], "kept": got["kept"], "tags": sum(len(c["tags"]) for c in got["changes"]), "problems": got["problems"][:200], "n_problems": len(got["problems"])}
            with store.together():
                store.db.execute("DELETE FROM tag_jobs WHERE org_id=? AND status='preview' AND (actor=? OR at<?)", (me["org_id"], me["email"], time.time() - 86400))
                jid = store.db.execute("INSERT INTO tag_jobs(org_id, at, actor, file, status, about) VALUES (?,?,?,?,'preview',?)", (me["org_id"], time.time(), me["email"], name[:200] or "tags.xlsx", json.dumps(about))).lastrowid
                store.db.executemany("INSERT INTO tag_changes(job_id, target_id, cloud, account, account_name, region, kind, rid, name, tags, status) VALUES (?,?,?,?,?,?,?,?,?,?,'waiting')",
                                     [(jid, c["target_id"], c["cloud"], c["account"], c["account_name"], c["region"], c["kind"], c["rid"], c["name"], json.dumps(c["tags"])) for c in got["changes"]])
            return shown_job(tag_job(jid, me), me)
        return await run_in_threadpool(keep)

    @app.get("/internal/tags")
    def tag_history(me: dict = Depends(reader)):
        return [{**{k: j[k] for k in ("id", "at", "actor", "file", "status", "finished")}, "counts": {r["status"]: r["n"] for r in store.all("SELECT status, count(*) AS n FROM tag_changes WHERE job_id=? GROUP BY status", j["id"])}}
                for j in store.all("SELECT * FROM tag_jobs WHERE org_id=? AND status<>'preview' ORDER BY id DESC LIMIT 30", me["org_id"])]

    @app.get("/internal/tags/{jid}")
    def one_tag_job(jid: int, me: dict = Depends(reader)):
        return shown_job(tag_job(jid, me), me)

    @app.post("/internal/tags/{jid}/run")
    def run_tags(jid: int, me: dict = Depends(fixer)):
        with store.lock:
            job = tag_job(jid, me)
            if job["status"] != "preview" or job["actor"] != me["email"]:
                raise HTTPException(409, "This upload was used already. Upload the file again.")
            if store.one("SELECT 1 FROM tag_jobs WHERE org_id=? AND status='running'", me["org_id"]):
                raise HTTPException(409, "Tags from another file are being added. Wait until that is done.")
            if not store.one("SELECT 1 FROM tag_changes c JOIN fixing f ON f.target_id=c.target_id AND f.account=c.account WHERE c.job_id=? AND f.org_id=?", jid, me["org_id"]):
                raise HTTPException(409, "Adding tags is off for every account in this file.")
            store.run("UPDATE tag_jobs SET status='running', at=? WHERE id=?", time.time(), jid)
        n = store.one("SELECT count(*) AS n FROM tag_changes WHERE job_id=?", jid)["n"]
        note(me, "Adding tags started", f"{job['file']}, {n} resource{'s' if n != 1 else ''}")

        def go() -> None:
            try:
                tagging.run(store, jid)
            except Exception:
                log.exception("adding tags %s broke", jid)
                store.run("UPDATE tag_changes SET status='unknown', error='It stopped with an error. The next scan shows whether the tags were added.' WHERE job_id=? AND status='waiting'", jid)
                store.run("UPDATE tag_jobs SET status='partial', finished=? WHERE id=?", time.time(), jid)
            counts = {r["status"]: r["n"] for r in store.all("SELECT status, count(*) AS n FROM tag_changes WHERE job_id=? GROUP BY status", jid)}
            note(me, "Adding tags finished", f"{job['file']}: {counts.get('done', 0)} tagged, {counts.get('failed', 0)} failed, {counts.get('kept', 0)} had the tags already")
        threading.Thread(target=go, name=f"tags-{jid}", daemon=True).start()
        return {"ok": True}

    # ---- running applications ------------------------------------------------------------------------
    @app.get("/internal/applications")
    def applications(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        tid = chosen(target, me)
        out = []
        for a in apps.rows(store, me["org_id"], tid, account):
            # what the scan of the cloud account says about the same load balancer, function or API
            inside = [dict(r) for r in store.all("SELECT check_id, severity FROM findings WHERE org_id=? AND target_id=? AND account=? AND state='open' AND accepted IS NULL AND (resource=? OR resource=?)", me["org_id"], a["target_id"], a["account"], a["rid"], a["rid"].rsplit("/", 1)[-1])]
            w = a["web_id"] and platform(a["web_id"], me)
            out.append({**a, "inside": [{"id": f["check_id"], "title": ALL[f["check_id"]].title, "severity": SEVERITIES[f["severity"]]} for f in inside if f["check_id"] in ALL],
                        "last": shown_scan(store.one("SELECT * FROM scans WHERE target_id=? ORDER BY id DESC LIMIT 1", a["web_id"])) if w else None, "summary": summary(store, me["org_id"], a["web_id"]) if w else None, "every": json.loads(w["schedule"]).get("every", "") if w else ""})
        where, args = narrowed(me["org_id"], tid, account)
        with store.lock:
            errors = [dict(r) for r in store.db.execute(f"SELECT kind, error, count(DISTINCT account) AS accounts FROM application_errors WHERE {where} GROUP BY kind, error ORDER BY accounts DESC LIMIT 12", args)]
        sites = [shown_platform(t, me) for t in store.all("SELECT * FROM targets WHERE org_id=? AND kind='web' ORDER BY name", me["org_id"])] if not tid else []
        return {"apps": out, "errors": errors, "sites": [s for s in sites if not s["config"].get("app")], "clouds": store.one("SELECT count(*) AS n FROM targets WHERE org_id=? AND kind IN ('aws','azure','gcp')", me["org_id"])["n"],
                "scanned": bool(store.one("SELECT 1 FROM scans s JOIN targets t ON t.id=s.target_id WHERE s.org_id=? AND s.status='done' AND t.kind IN ('aws','azure','gcp') LIMIT 1", me["org_id"])), "left": plans.room(store, me["org"], "apps")}

    @app.post("/internal/applications/check")
    def check_applications(body: IdsIn, me: dict = Depends(maintainer)):
        """Look at applications from outside. The first time, each becomes a web application of this organisation."""
        plans.need_active(me["org"])
        started, problems = 0, []
        known = {a["id"]: a for a in apps.rows(store, me["org_id"])}
        for a in (known[i] for i in dict.fromkeys(body.ids) if i in known):
            try:
                with store.lock:
                    web_id = a["web_id"]
                    if not web_id:
                        plans.need_room(store, me["org"], "apps")
                        cloud = platform(a["target_id"], me)
                        web_id = store.run("INSERT INTO targets(org_id, kind, name, config, secrets, token, proven, size, schedule, next_run, created, created_by) VALUES (?,'web',?,?,?,?,?,1,?,?,?,?)", me["org_id"], a["name"][:100], json.dumps(apps.as_target(a)), store.seal({}), secrets.token_hex(20), time.time(),
                                           cloud["schedule"], next_time(json.loads(cloud["schedule"])), time.time(), me["email"])
                        store.run("UPDATE applications SET web_id=? WHERE id=?", web_id, a["id"])
                        note(me, "Application added", f"{a['name']}, {a['url']}")
                engine.start(platform(web_id, me), me["email"])
                started += 1
            except Problem as exc:
                problems.append(f"{a['name']}: {exc}")
        if not started:
            raise HTTPException(400, problems[0] if problems else "These applications are not there any more.")
        note(me, "Applications checked", f"{started} started")
        return {"started": started, "problems": problems}

    # ---- the benchmark -----------------------------------------------------------------------
    def with_cis(me: dict = Depends(reader)) -> dict:
        if not shows_cis(me["org"]):
            raise HTTPException(404, "This page does not exist.")
        return me

    @app.get("/internal/benchmark")
    def controls(me: dict = Depends(with_cis)):
        return {"name": benchmark.NAME, "version": benchmark.VERSION, "controls": report.controls(store, me["org_id"])}

    @app.put("/internal/benchmark/{number}")
    def review(number: str, body: ReviewIn, me: dict = Depends(maintainer)):
        with_cis(me)
        if number not in benchmark.HOW:
            raise HTTPException(404, "This control does not exist.")
        if body.met is None:
            store.run("DELETE FROM reviews WHERE org_id=? AND control=?", me["org_id"], number)
        else:
            store.run("INSERT OR REPLACE INTO reviews(org_id, control, met, note, actor, at) VALUES (?,?,?,?,?,?)", me["org_id"], number, int(body.met), body.note.strip(), me["email"], time.time())
        note(me, "Control reviewed", f"{number}: {'removed' if body.met is None else 'met' if body.met else 'not met'}. {body.note}")
        return {"ok": True}

    # ---- reports ---------------------------------------------------------------------------------
    @app.get("/internal/report.csv")
    def csv_report(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        return Response(report.as_csv(store, me["org_id"], chosen(target, me), shows_cis(me["org"]), account if target else ""), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="findings-{time.strftime("%Y-%m-%d")}.csv"'})

    @app.get("/internal/report.html")
    def html_report(target: int | None = None, account: str = "", me: dict = Depends(reader)):
        return Response(report.as_html(store, me["org"], platform(target, me) if target else None, shows_cis(me["org"]), account if target else ""), media_type="text/html; charset=utf-8",
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"})

    # ---- platforms ----------------------------------------------------------------------------------
    def works_as() -> dict | None:
        if time.time() - identity["at"] > (600 if identity["is"] else 10):
            identity["is"], identity["at"] = aws.server_identity(), time.time()
        return identity["is"]

    def shown_platform(t: dict, me: dict) -> dict:
        last = store.one("SELECT * FROM scans WHERE target_id=? ORDER BY id DESC LIMIT 1", t["id"])
        good = store.one("SELECT finished, summary FROM scans WHERE target_id=? AND status='done' ORDER BY id DESC LIMIT 1", t["id"])
        config = json.loads(t["config"])
        return {**{k: t[k] for k in ("id", "kind", "name", "size", "created", "created_by", "next_run", "proven")}, "config": config, "schedule": json.loads(t["schedule"]), "last": shown_scan(last), "last_good": good and good["finished"],
                "summary": summary(store, me["org_id"], t["id"]) if good else None, "proof": web.proof(config["host"], t["token"]) if t["kind"] == "web" and not config.get("app") and security.ROLES.index(me["role"]) else None}

    @app.get("/internal/platforms")
    def all_platforms(me: dict = Depends(reader)):
        rows = store.all("SELECT * FROM targets WHERE org_id=? ORDER BY kind, name", me["org_id"])
        return {"platforms": [shown_platform(t, me) for t in rows], "limits": plans.limits(store, me["org"]), "used": plans.used(store, me["org_id"])}

    def cis_of(me: dict, tid: int, account: str) -> dict | None:
        return benchmark.score(report.controls(store, me["org_id"], tid, account)) if shows_cis(me["org"]) else None

    @app.get("/internal/platforms/{tid}/account")
    def account_page(tid: int, id: str, me: dict = Depends(reader)):
        """One account: its scores, and everything that is open with the steps to fix it."""
        kind = platform(tid, me)["kind"]
        known = store.one("SELECT max(account_name) AS name FROM results WHERE target_id=? AND account=?", tid, id)
        if not known["name"]:
            raise HTTPException(404, "This account has not been scanned.")
        controls = report.controls(store, me["org_id"], tid, id) if kind == "aws" and shows_cis(me["org"]) else []
        on = store.one("SELECT actor, at FROM fixing WHERE target_id=? AND account=?", tid, id)
        return {"id": id, "name": known["name"], "kind": kind, "saving": savings.total(savings.rows(store, me["org_id"], tid, id)), "fixing": on, **summary(store, me["org_id"], tid, id), "cis": benchmark.score(controls), "benchmark": f"{benchmark.NAME} {benchmark.VERSION}" if controls else "",
                "controls": [c for c in controls if c["state"] in ("failed", "met")], "open": [{**c, "fixable": c["id"] in fixes.ALL and may_fix(me["org"])} for c in report.to_fix(store, me["org_id"], tid, id, shows_cis(me["org"]))]}

    @app.get("/internal/platforms/{tid}/accounts")
    def accounts(tid: int, me: dict = Depends(reader)):
        """How each account of a platform stands, the worst first."""
        platform(tid, me)
        last = store.one("SELECT notes FROM scans WHERE target_id=? AND status IN ('done','failed') ORDER BY id DESC LIMIT 1", tid)
        why = {n["account"]: n for n in json.loads(last["notes"])} if last else {}
        rows = store.all("SELECT account, max(account_name) AS name FROM results WHERE target_id=? GROUP BY account", tid)
        out = [{"id": r["account"], "name": r["name"], "why": why.pop(r["account"], {}).get("text", ""), **summary(store, me["org_id"], tid, r["account"]), "cis": cis_of(me, tid, r["account"]), "saving": savings.total(savings.rows(store, me["org_id"], tid, r["account"]))} for r in rows]
        out += [{"id": n["account"], "name": n["name"], "why": n["text"], "score": None, "cis": None, "saving": {}, "levels": dict.fromkeys(SEVERITIES, 0)} for n in why.values()]
        return sorted(out, key=lambda a: (not a["why"], -a["levels"]["critical"], -a["levels"]["high"], a["name"].lower()))

    @app.get("/internal/connect")
    def connect_help(request: Request, me: dict = Depends(maintainer)):
        """What somebody needs to let this service in."""
        own = me["org"]["plan"] == plans.OWN
        return {"external_id": me["org"]["external_id"], "aws": works_as(), "role": aws.ROLE, "own": own, "agent": f"curl -fsS {address(request)}/agent.sh | sudo sh -s -- {me['org']['enroll']}",
                "secure": address(request).startswith("https://"), "checks": {k: sum(c.provider == k for c in ALL.values()) for k in KINDS}}

    @app.get("/internal/aws-role.yaml")
    def role_template(whole: bool = False, principal: str = "", account: str = "", me: dict = Depends(maintainer)):
        """`principal` is the customer's own user, when this service signs in with a key of that user."""
        principal = principal.strip()
        if principal and not aws.PRINCIPAL.fullmatch(principal):
            raise HTTPException(400, "The address of the user looks like arn:aws:iam::123456789012:user/security-scan. It is on the user's page in IAM.")
        if not principal:
            who = works_as()
            if not who:  # AWS refuses a role that nobody may use, so there is nothing useful to download
                raise HTTPException(409, "This server has no AWS role yet, so the template would not say who may use the role. The page for connecting AWS shows how to add one.")
            principal = who["arn"]
        at = ""
        if whole:  # when the management account is connected already, the root can be filled in
            for t in store.all("SELECT * FROM targets WHERE org_id=? AND kind='aws' ORDER BY id DESC LIMIT 3", me["org_id"]):
                at = at or aws.root(json.loads(t["config"]), store.unseal(t["secrets"]), me["org"]["external_id"])
            if not at and re.fullmatch(r"\d{12}", account):  # the role is there, but the platform is not connected yet
                at = aws.root({"auth": "role", "account_id": account, "role": aws.ROLE}, {}, me["org"]["external_id"])
        return Response(aws.template(principal, me["org"]["external_id"], sorted({*fixes.ACTIONS, *tagging.ACTIONS}), whole, at), media_type="application/yaml", headers={"Content-Disposition": f'attachment; filename="scan-{"organisation" if whole else "role"}.yaml"'})

    def looked_at(body: PlatformIn, me: dict, old: dict | None = None) -> tuple[dict, dict, dict]:
        m, own = providers.module(body.kind), me["org"]["plan"] == plans.OWN
        given = {k: v for k, v in body.secrets.items() if k in m.SECRETS and v}
        config, hidden = m.clean({k: v for k, v in body.config.items() if k in m.FIELDS}, given or (store.unseal(old["secrets"]) if old else {}), own)
        if throttle.blocked(f"connect {me['org_id']}"):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        try:
            return config, hidden, m.test(config, hidden, me["org"]["external_id"], own)
        except Problem:
            throttle.count(f"connect {me['org_id']}")
            raise

    @app.post("/internal/platforms/test")
    def try_platform(body: PlatformIn, me: dict = Depends(maintainer)):
        old = platform(body.id, me) if body.id else None
        if old and old["kind"] != body.kind:
            raise HTTPException(400, "Connect it as a new platform instead.")
        return looked_at(body, me, old)[2]

    @app.post("/internal/platforms")
    def add_platform(body: PlatformIn, me: dict = Depends(maintainer)):
        plans.need_active(me["org"])
        plans.need_room(store, me["org"], LIMIT[body.kind])
        config, hidden, found = looked_at(body, me)
        size = max(1, len(found["accounts"]))
        with store.lock:
            plans.need_room(store, me["org"], LIMIT[body.kind], size)
            tid = store.run("INSERT INTO targets(org_id, kind, name, config, secrets, token, size, created, created_by) VALUES (?,?,?,?,?,?,?,?,?)", me["org_id"], body.kind, body.name.strip(), json.dumps(config), store.seal(hidden),
                            secrets.token_hex(20) if body.kind == "web" else None, size, time.time(), me["email"])
        note(me, "Platform connected", f"{LABELS[body.kind]}: {body.name}")
        return {"id": tid, "found": found}

    @app.put("/internal/platforms/{tid}")
    def change_platform(tid: int, body: PlatformIn, me: dict = Depends(maintainer)):
        old = platform(tid, me)
        if body.kind != old["kind"]:
            raise HTTPException(400, "Connect it as a new platform instead.")
        if old["kind"] == "web":  # another address needs its own proof
            store.run("UPDATE targets SET name=? WHERE id=?", body.name.strip(), tid)
        else:
            config, hidden, found = looked_at(body, me, old)
            plans.need_room(store, me["org"], LIMIT[body.kind], max(1, len(found["accounts"])), tid)
            store.run("UPDATE targets SET name=?, config=?, secrets=?, size=? WHERE id=?", body.name.strip(), json.dumps(config), store.seal(hidden), max(1, len(found["accounts"])), tid)
        note(me, "Platform changed", body.name)
        return {"ok": True}

    @app.delete("/internal/platforms/{tid}")
    def remove_platform(tid: int, me: dict = Depends(maintainer)):
        t = platform(tid, me)
        for s in store.all("SELECT id FROM scans WHERE target_id=? AND status IN ('queued','running')", tid):
            engine.cancel(s["id"])
        store.run("DELETE FROM targets WHERE id=? AND org_id=?", tid, me["org_id"])
        note(me, "Platform removed", f"{LABELS[t['kind']]}: {t['name']}")
        return {"ok": True}

    @app.post("/internal/platforms/{tid}/prove")
    def prove(tid: int, me: dict = Depends(maintainer)):
        t = platform(tid, me)
        if t["kind"] != "web" or "app" in json.loads(t["config"]):
            raise HTTPException(400, "Only web applications need a proof.")
        if throttle.blocked(f"prove {me['org_id']}"):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        throttle.count(f"prove {me['org_id']}")
        if not web.proven(json.loads(t["config"]), t["token"], me["org"]["plan"] == plans.OWN):
            raise HTTPException(400, "Neither the DNS record nor the file was found. A new DNS record can take up to an hour.")
        store.run("UPDATE targets SET proven=? WHERE id=?", time.time(), tid)
        note(me, "Site proven", t["name"])
        return {"ok": True}

    @app.put("/internal/platforms/{tid}/schedule")
    def set_schedule(tid: int, body: ScheduleIn, me: dict = Depends(maintainer)):
        t = platform(tid, me)
        if body.every == "day" and not plans.limits(store, me["org"]).get("daily"):
            raise HTTPException(400, "Your plan includes weekly scans. Daily scans come with a larger plan.")
        try:
            ZoneInfo(body.zone)
        except (KeyError, ValueError, OSError):
            raise HTTPException(400, "This time zone is not known.") from None
        s = body.model_dump() if body.every else {}
        store.run("UPDATE targets SET schedule=?, next_run=? WHERE id=?", json.dumps(s), next_time(s), tid)
        note(me, "Schedule changed", f"{t['name']}: {'off' if not body.every else 'every ' + body.every}")
        return {"ok": True}

    @app.post("/internal/platforms/{tid}/scan")
    def scan(tid: int, me: dict = Depends(maintainer)):
        t = platform(tid, me)
        sid = engine.start(t, me["email"])
        note(me, "Scan started", t["name"])
        return {"id": sid}

    @app.post("/internal/scans/{sid}/cancel")
    def cancel(sid: int, me: dict = Depends(maintainer)):
        if not store.one("SELECT id FROM scans WHERE id=? AND org_id=? AND status IN ('queued','running')", sid, me["org_id"]):
            raise HTTPException(404, "This scan is not running any more.")
        engine.cancel(sid)
        return {"ok": True}

    @app.get("/internal/scans")
    def scans(me: dict = Depends(reader)):
        rows = store.all("SELECT s.*, t.name AS platform, t.kind FROM scans s JOIN targets t ON t.id=s.target_id WHERE s.org_id=? ORDER BY s.id DESC LIMIT 100", me["org_id"])
        return [{**shown_scan(s), "platform": s["platform"], "kind": s["kind"]} for s in rows]

    # ---- servers ------------------------------------------------------------------------------------------
    @app.get("/agent.sh")
    def agent(request: Request):
        where = address(request)
        if not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]+", where):
            raise HTTPException(400, "The address of this service is not set up right.")
        return PlainTextResponse((Path(__file__).parent / "agent.sh").read_text().replace("@@ADDRESS@@", where))

    @app.post("/agent/report")
    async def agent_report(request: Request):
        raw = await request.body()
        token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        try:
            return PlainTextResponse(await run_in_threadpool(take_report, raw, token, client(request)))
        except Problem as exc:
            return PlainTextResponse(str(exc), 400)

    def take_report(raw: bytes, token: str, at: str) -> str:
        if bad_tokens.blocked(at):
            raise Problem("Too many attempts. Wait 15 minutes and try again.")
        org = store.one("SELECT * FROM orgs WHERE enroll=?", token) if token.startswith("sft_") else None
        if not org:
            bad_tokens.count(at)
            raise Problem("This token does not work any more. Copy the command from the Platforms page again.")
        plans.need_active(org)
        place = server.read(raw.decode("utf-8", "replace"))
        with store.lock:
            t = store.one("SELECT * FROM targets WHERE org_id=? AND kind='server' AND token=?", org["id"], place.account)
            if t and store.one("SELECT id FROM scans WHERE target_id=? AND created>?", t["id"], time.time() - 30):
                raise Problem("This server reported a moment ago. Wait half a minute.")
            if not t:
                plans.need_room(store, org, "servers")
                tid = store.run("INSERT INTO targets(org_id, kind, name, config, secrets, token, created, created_by) VALUES (?,'server',?,?,?,?,?,'Script on the server')", org["id"], place.account_name, "{}", store.seal({}), place.account, time.time())
                store.record(org["id"], place.account_name, "Server connected", place.account_name, at)
                t = store.one("SELECT * FROM targets WHERE id=?", tid)
            store.run("UPDATE targets SET config=? WHERE id=?", json.dumps(server.about(place)), t["id"])
            now = time.time()
            sid = store.run("INSERT INTO scans(org_id, target_id, status, actor, created, started, total, done) VALUES (?,?,'running','Script on the server',?,?,1,1)", org["id"], t["id"], now, now)
        engine.save(sid, t, place.account, place.account_name, {"server": examine(place, "server")})
        engine.finish(sid)
        n = summary(store, org["id"], t["id"])["levels"]
        return f"Thanks. {place.account_name}: {sum(n.values())} findings, {n['critical']} of them critical and {n['high']} high.\n"

    @app.post("/internal/enroll")
    def new_token(me: dict = Depends(admin)):
        store.run("UPDATE orgs SET enroll=? WHERE id=?", "sft_" + secrets.token_urlsafe(24), me["org_id"])
        note(me, "New token for servers made")
        return {"ok": True}

    # ---- people ---------------------------------------------------------------------------------------------
    @app.get("/internal/users")
    def users(me: dict = Depends(admin)):
        return store.all("SELECT id, email, name, role, disabled, must_change, created, last_login FROM users WHERE org_id=? ORDER BY email", me["org_id"])

    @app.post("/internal/users")
    def add_user(body: UserIn, me: dict = Depends(admin)):
        temporary = security.temporary_password()
        with store.lock:
            plans.need_room(store, me["org"], "users")
            new_user(store, me["org_id"], body.email, body.name, temporary, body.role, must_change=True)
        note(me, "User added", f"{body.email}, {body.role}")
        return {"password": temporary}

    @app.put("/internal/users/{uid}")
    def change_user(uid: int, body: UserChange, me: dict = Depends(admin)):
        with store.lock:
            u = store.one("SELECT * FROM users WHERE id=? AND org_id=?", uid, me["org_id"])
            if not u:
                raise HTTPException(404, "This account does not exist any more.")
            role, off = body.role or u["role"], u["disabled"] if body.disabled is None else int(body.disabled)
            if u["role"] == "admin" and not u["disabled"] and (role != "admin" or off) and store.one("SELECT count(*) AS n FROM users WHERE org_id=? AND role='admin' AND disabled=0", me["org_id"])["n"] < 2:
                raise HTTPException(400, "At least one admin has to stay.")
            if u["disabled"] and not off:
                plans.need_room(store, me["org"], "users")
            store.run("UPDATE users SET role=?, disabled=? WHERE id=?", role, off, uid)
            temporary = security.temporary_password() if body.reset else None
            if temporary:
                store.run("UPDATE users SET password=?, must_change=1 WHERE id=?", security.hash_password(temporary), uid)
            if off or temporary:
                store.run("DELETE FROM sessions WHERE user_id=?", uid)
        note(me, "Password reset" if temporary else "User changed", f"{u['email']}, {role}{', turned off' if off else ''}")
        return {"password": temporary}

    @app.delete("/internal/users/{uid}")
    def remove_user(uid: int, me: dict = Depends(admin)):
        u = store.one("SELECT * FROM users WHERE id=? AND org_id=?", uid, me["org_id"])
        if not u:
            raise HTTPException(404, "This account does not exist any more.")
        if uid == me["id"]:
            raise HTTPException(400, "You cannot delete your own account.")
        store.run("DELETE FROM users WHERE id=?", uid)
        note(me, "User deleted", u["email"])
        return {"ok": True}

    @app.get("/internal/audit")
    def audit(me: dict = Depends(admin)):
        return store.all("SELECT at, actor, action, target, client FROM audit WHERE org_id=? ORDER BY id DESC LIMIT 500", me["org_id"])

    # ---- plan --------------------------------------------------------------------------------------------------
    @app.get("/internal/plan")
    def plan(me: dict = Depends(admin)):
        o = me["org"]
        return {"plan": plans.plan(store, o["plan"]), "until": o["until"], "trial": bool(o["trial"]), "state": plans.state(o), "limits": plans.limits(store, o), "used": plans.used(store, o["id"]), "wanted": o["wanted"], "plans": plans.plans(store), "words": plans.WORDS,
                "contact": plans.settings(store)["contact"], "payments": store.all("SELECT at, amount, currency, reference, plan, until FROM payments WHERE org_id=? ORDER BY id DESC", o["id"])}

    @app.post("/internal/plan")
    def ask_plan(body: AskIn, me: dict = Depends(admin)):
        p = next((p for p in plans.plans(store) if p["id"] == body.plan), None)
        if not p:
            raise HTTPException(400, "This plan does not exist.")
        store.run("UPDATE orgs SET wanted=? WHERE id=?", f"{p['name']}. {body.message.strip()}".strip(), me["org_id"])
        note(me, "Plan asked for", p["name"])
        return {"ok": True}

    # ---- for the operator ----------------------------------------------------------------------------------------
    def customer(oid: int) -> dict:
        o = store.one("SELECT * FROM orgs WHERE id=?", oid)
        if not o:
            raise HTTPException(404, "This customer does not exist any more.")
        return o

    @app.get("/internal/operator/customers")
    def customers(_: dict = Depends(operator)):
        """Who they are and how much they use. Never what was found."""
        out = []
        for o in store.all("SELECT * FROM orgs ORDER BY state<>'waiting', id DESC"):
            admins = store.all("SELECT email, name FROM users WHERE org_id=? AND role='admin' ORDER BY id LIMIT 3", o["id"])
            last = store.one("SELECT max(created) AS at FROM scans WHERE org_id=?", o["id"])["at"]
            out.append({**{k: o[k] for k in ("id", "name", "plan", "until", "created", "wanted", "note")}, "trial": bool(o["trial"]), "raw_state": o["state"], "state": plans.state(o), "own": o["plan"] == plans.OWN, "plan_name": plans.plan(store, o["plan"])["name"],
                        "extra": json.loads(o["extra"]), "limits": plans.limits(store, o), "used": plans.used(store, o["id"]), "admins": admins, "last_scan": last,
                        "payments": store.all("SELECT at, amount, currency, reference, plan, until, actor FROM payments WHERE org_id=? ORDER BY id DESC LIMIT 50", o["id"])})
        return out

    @app.post("/internal/operator/customers")
    def add_customer(body: OrgIn, me: dict = Depends(operator)):
        plan_id, days = trial(body.plan)
        temporary = security.temporary_password()
        with store.together():
            org = new_org(store, body.company, plan_id, "active", days)
            new_user(store, org, body.email, body.name, temporary, "admin", must_change=True)
        note(me, "Customer added", body.company)
        return {"id": org, "password": temporary}

    @app.put("/internal/operator/customers/{oid}")
    def change_customer(oid: int, body: OrgChange, me: dict = Depends(operator)):
        o = customer(oid)
        if o["plan"] == plans.OWN:
            raise HTTPException(400, "Your own company has no plan.")
        if not any(p["id"] == body.plan for p in plans.plans(store)):
            raise HTTPException(400, "This plan does not exist.")
        extra = {k: v for k, v in body.extra.items() if k in plans.WORDS and (v is None or type(v) is int and v >= 0) or k == "daily" and type(v) is bool}
        store.run("UPDATE orgs SET name=?, plan=?, until=?, state=?, extra=?, note=?, wanted='' WHERE id=?", body.name.strip(), body.plan, body.until, body.state, json.dumps(extra), body.note, oid)
        if body.state == "closed":
            store.run("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE org_id=?)", oid)
        note(me, "Customer changed", f"{body.name}: {body.plan}, {body.state}")
        c = plans.settings(store)
        if o["state"] == "waiting" and body.state == "active" and c["smtp_host"] and c["public_url"]:
            for a in store.all("SELECT email FROM users WHERE org_id=? AND role='admin'", oid):
                try:
                    mail.send(c, a["email"], f"Your account in {PRODUCT} is ready", f"{body.name} has been approved.\n\nSign in here: {c['public_url']}/\n")
                except Problem as exc:
                    log.warning("approval email was not sent: %s", exc)
        return {"ok": True}

    @app.delete("/internal/operator/customers/{oid}")
    def remove_customer(oid: int, name: str = "", me: dict = Depends(operator)):
        o = customer(oid)
        if o["plan"] == plans.OWN:
            raise HTTPException(400, "Your own company cannot be deleted.")
        if name.strip() != o["name"]:
            raise HTTPException(400, "Type the exact name of the customer to delete it.")
        for s in store.all("SELECT id FROM scans WHERE org_id=? AND status IN ('queued','running')", oid):
            engine.cancel(s["id"])
        store.run("DELETE FROM orgs WHERE id=?", oid)
        store.run("DELETE FROM results WHERE org_id=?", oid)
        note(me, "Customer deleted with all data", o["name"])
        return {"ok": True}

    @app.post("/internal/operator/customers/{oid}/payment")
    def payment(oid: int, body: PaymentIn, me: dict = Depends(operator)):
        o = customer(oid)
        if o["plan"] == plans.OWN:
            raise HTTPException(400, "Your own company has no plan.")
        start = max(time.time(), o["until"] or 0)
        until = start + body.months * 30.4375 * plans.DAY
        currency = plans.plan(store, o["plan"]).get("currency", "INR")
        store.run("INSERT INTO payments(org_id, at, amount, currency, reference, plan, until, actor) VALUES (?,?,?,?,?,?,?,?)", oid, time.time(), body.amount, currency, body.reference, o["plan"], until, me["email"])
        store.run("UPDATE orgs SET until=?, trial=0 WHERE id=?", until, oid)
        note(me, "Payment recorded", f"{o['name']}: {currency} {body.amount:g}")
        return {"until": until}

    def shown_settings() -> dict:
        c = plans.settings(store)
        return {**{k: v for k, v in c.items() if k != "smtp_password"}, "has_password": bool(c["smtp_password"]), "plans": plans.plans(store), "words": plans.WORDS}

    @app.get("/internal/operator/settings")
    def get_settings(_: dict = Depends(operator)):
        return shown_settings()

    @app.put("/internal/operator/settings")
    def put_settings(body: dict[str, Any], me: dict = Depends(operator)):
        old = plans.settings(store)
        c = {k: type(d)(body[k]) if isinstance(d, bool) else str(body[k] or "").strip()[:300] if isinstance(d, str) else body[k] for k, d in plans.SETTINGS.items() if k in body}
        c = {**old, **c}
        if not body.get("smtp_password"):
            c["smtp_password"] = old["smtp_password"] if (c["smtp_host"], c["smtp_user"]) == (old["smtp_host"], old["smtp_user"]) else ""
        c["public_url"] = c["public_url"].rstrip("/")
        u = urlsplit(c["public_url"])
        if c["public_url"] and (u.scheme not in ("http", "https") or not re.fullmatch(r"[A-Za-z0-9.:\[\]-]+", u.netloc) or u.path):
            raise HTTPException(400, "The address has to look like https://scan.example.com.")
        if any(c[k] and not c[k].startswith(("https://", "http://")) for k in ("terms", "privacy")):
            raise HTTPException(400, "The addresses of the terms and the privacy policy start with https://.")
        if type(c["smtp_port"]) is not int or not 1 <= c["smtp_port"] <= 65535:
            raise HTTPException(400, "The port of the mail server is a number, usually 587.")
        if c["smtp_from"] and not mail.ADDRESS.fullmatch(c["smtp_from"]):
            raise HTTPException(400, "The sender is not an email address.")
        if c["signup"] not in ("open", "approval", "closed"):
            raise HTTPException(400, "Choose who can sign up.")
        if c["signup"] == "open" and not (c["smtp_host"] and c["public_url"]):
            raise HTTPException(400, "Sign-up without your approval needs a mail server and the service's address, to confirm email addresses.")
        store.save_setting("service", c)
        note(me, "Service settings saved", f"sign-up: {c['signup']}")
        return shown_settings()

    @app.post("/internal/operator/mail-test")
    def mail_test(me: dict = Depends(operator)):
        mail.send(plans.settings(store), me["email"], f"Test email from {PRODUCT}", "Emails from this service arrive.\n")
        return {"ok": True}

    @app.put("/internal/operator/plans")
    def put_plans(body: list[dict[str, Any]], me: dict = Depends(operator)):
        old = {p["id"]: p for p in plans.plans(store)}
        if [p.get("id") for p in body] != list(old):
            raise HTTPException(400, "Plans can be changed, but not added or removed here.")
        out = []
        for p in body:
            prices = {k: p.get(k) for k in ("price_month", "price_year")}
            limits = {k: (p.get("limits") or {}).get(k) for k in plans.WORDS}
            if any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0) for v in prices.values()) or any(v is not None and (type(v) is not int or v < 0) for v in limits.values()) or type(p.get("trial_days")) is not int or not 0 <= p["trial_days"] <= 365:
                raise HTTPException(400, f"A number of the plan {p.get('name')} is not right.")
            if not str(p.get("name") or "").strip() or not re.fullmatch(r"[A-Z]{3}", str(p.get("currency"))):
                raise HTTPException(400, "Each plan needs a name and a currency such as INR.")
            out.append({"id": p["id"], "name": str(p["name"]).strip()[:40], "about": str(p.get("about") or "")[:120], **prices, "currency": p["currency"], "trial_days": p["trial_days"], "limits": {**limits, "daily": bool((p.get("limits") or {}).get("daily"))}})
        store.save_setting("plans", {"plans": out})
        note(me, "Plans changed")
        return shown_settings()

    # ---- the console ------------------------------------------------------------------------------------------------
    @app.api_route("/internal/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"])
    def nothing(rest: str):
        raise HTTPException(404, "This address does not exist.")

    @app.get("/{path:path}")
    def console(path: str):
        file = (STATIC / path).resolve()
        if path and file.is_file() and file.is_relative_to(STATIC.resolve()):
            return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"})
        if path.startswith("assets/") or "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(404, "Not found.")
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    return app


