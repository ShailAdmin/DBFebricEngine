"""The hosted service's own pages: signing up, finding your organisation, and the operator's console.

The operator is the company that runs the service. Operators see who the customers are, their plan and how
much they use, but these pages have no way to look into a customer's databases, migrations or keys.
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from typing import Any, Literal
from urllib.parse import urlsplit

import anyio.to_thread
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import COMPANY, __version__, guide, link, notify, security
from .cloud import DAY, LIMITS, SLUG, WEB, Cloud, in_gb, this_month, tidy_limits

log = logging.getLogger("dbfabric.cloud")
COOKIE = "dbfabric_operator"
PRODUCTS = {"fabric": "DB Fabric", "scan": "Compliance and Security", "both": "DB Fabric and Compliance and Security"}
Text = Field("", max_length=2000)


class SetupIn(BaseModel):
    code: str = Field(max_length=100)
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=200)


class LoginIn(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=200)


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(min_length=10, max_length=200)


class SignupIn(BaseModel):
    company: str = Field(min_length=2, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254)
    phone: str = Field("", max_length=40)
    plan: str = Field("", max_length=40)
    product: Literal["fabric", "scan", "both"] = "fabric"  # scan is Compliance and Security, see link.py
    scan_plan: str = Field("", max_length=40)
    website: str = ""  # hidden in the form, so only programs fill it in


class ConfirmIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(min_length=10, max_length=200)


class FindIn(BaseModel):
    email: str = Field(max_length=254)


class ContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254)
    company: str = Field("", max_length=120)
    phone: str = Field("", max_length=40)
    message: str = Field(min_length=1, max_length=4000)
    website: str = ""


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    slug: str = Field("", max_length=40)
    plan: str
    contact: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254)
    phone: str = Field("", max_length=40)
    until: float | None = Field(None, gt=0, lt=1e11)
    trial: bool = False


class OrgEdit(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=80)
    plan: str | None = None
    contact: str | None = Field(None, min_length=1, max_length=120)
    email: str | None = Field(None, max_length=254)
    phone: str | None = Field(None, max_length=40)
    notes: str | None = Field(None, max_length=5000)
    until: float | None = Field(None, gt=0, lt=1e11)
    trial: bool | None = None
    extra: dict[str, Any] | None = None
    status: Literal["active", "paused"] | None = None


class PaymentIn(BaseModel):
    amount: float = Field(gt=0, lt=1e12)
    currency: str = Field(pattern="^[A-Z]{3}$")
    reference: str = Field("", max_length=200)
    plan: str
    until: float = Field(gt=0, lt=1e11)


class PlanIn(BaseModel):
    id: str = Field(pattern="^[a-z0-9-]{2,30}$")
    name: str = Field(min_length=1, max_length=60)
    about: str = Field("", max_length=200)
    price_month: float | None = Field(None, ge=0, lt=1e12)
    price_year: float | None = Field(None, ge=0, lt=1e12)
    currency: str = Field(pattern="^[A-Z]{3}$")
    trial_days: int = Field(0, ge=0, le=365)
    limits: dict[str, Any]
    public: bool = True


class SettingsIn(BaseModel):
    mode: Literal["open", "approval", "closed"]
    confirm_email: bool = True
    public_url: str = Field("", max_length=200)
    support_email: str = Field("", max_length=254)
    support_phone: str = Field("", max_length=40)
    sites: list[str] = Field([], max_length=20)
    grace_days: int = Field(7, ge=0, le=90)
    server_ip: str = Field("", max_length=200)
    terms_url: str = Field("", max_length=300)
    privacy_url: str = Field("", max_length=300)


class EmailTestIn(BaseModel):
    to: str
    settings: dict[str, Any]


class OperatorIn(BaseModel):
    username: str = Field(min_length=1, max_length=120)


def create_front(cloud: Cloud) -> FastAPI:
    from .app import MAX_BODY, site
    db = cloud.db
    throttle, asked = security.Throttle(), security.Throttle(20, 3600)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        anyio.to_thread.current_default_thread_limiter().total_tokens = 200
        if code := security.setup_code(db):
            log.warning("No operator account exists yet. Open /operator and use setup code %s", code)
        cloud.start()
        yield
        await anyio.to_thread.run_sync(cloud.stop)

    app = FastAPI(title="DB Fabric", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_r: Request, exc: RequestValidationError):
        e = exc.errors()[0]
        return JSONResponse({"detail": f"{str(e['loc'][-1]).replace('_', ' ').capitalize()}: {e['msg'].lower()}."}, 422)

    @app.exception_handler(notify.EmailError)
    async def _email_error(_r: Request, exc: notify.EmailError):
        return JSONResponse({"detail": str(exc)}, 400)

    def our_site(request: Request, origin: str | None) -> bool:
        """The company's website: listed in the settings, or on this same server under another port."""
        try:
            return bool(origin) and (origin in cloud.settings()["sites"] or urlsplit(origin).hostname == request.url.hostname)
        except ValueError:
            return False

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path, origin = request.url.path, request.headers.get("origin")
        # The company's website may read the plans and send messages. Nothing else can be called from elsewhere.
        welcome = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"} if path in ("/platform/contact", "/platform/plans") and our_site(request, origin) else {}
        if path == "/platform/info":  # the sign-up page of Compliance and Security asks whether sign-up is open here
            welcome = {"Access-Control-Allow-Origin": "*"}
        if welcome and request.method == "OPTIONS":
            return Response(None, 204, headers={**welcome, "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "600"})
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return JSONResponse({"detail": "The request is too large."}, 413)
        if path.startswith("/platform/") and path != "/platform/contact" and request.method not in ("GET", "HEAD") and request.headers.get("x-dbfabric") != "1":
            return JSONResponse({"detail": "Refused: the request did not come from this site."}, 403)
        response = await call_next(request)
        response.headers.update(welcome)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = f"default-src 'self'; connect-src 'self' {link.scan_url(request)}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        if path.startswith("/platform/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def address(request: Request) -> str:
        return request.client.host if request.client else ""

    def slow_down(request: Request, what: str) -> None:
        """A limit on the public forms, so that nobody can use them to send masses of email."""
        key = f"{what} {address(request)}"
        if asked.blocked(key):
            raise HTTPException(429, "Too many requests from your address. Try again in an hour.")
        asked.failed(key)

    # ---- for everyone --------------------------------------------------------
    @app.get("/health")
    def health():
        db.one("SELECT 1")
        return {"status": "ok"}

    def sign_up_mode() -> str:
        s = cloud.settings()
        return s["mode"] if not s["confirm_email"] or (cloud.can_mail() and s["public_url"]) else "closed"

    @app.get("/platform/info")
    def info(request: Request):
        s = cloud.settings()
        return {"company": COMPANY, "version": __version__, "mode": sign_up_mode(), "confirm": s["confirm_email"], "email": cloud.can_mail(), "support_email": s["support_email"], "support_phone": s["support_phone"],
                "terms": s["terms_url"], "privacy": s["privacy_url"], "scan": link.scan_url(request)}

    @app.get("/platform/plans")
    def public_plans():
        return [{k: v for k, v in p.items() if k not in ("public", "place")} for p in cloud.plans(True)]

    @app.post("/platform/signup")
    def sign_up(body: SignupIn, request: Request):
        """Send a link to the address given. Nothing is made before the person has opened it."""
        if sign_up_mode() == "closed":
            raise HTTPException(403, "Signing up is closed at the moment.")
        if body.product != "fabric" and not link.scan_url(request):
            raise HTTPException(400, "Compliance and Security cannot be chosen here.")
        slow_down(request, "signup")
        email = notify.address(body.email, "Your email address")
        if any(w in t.lower() for t in (body.company, body.name) for w in ("://", "www.", "<", "\n")):  # these end up in an email
            raise HTTPException(400, "The name cannot hold a web address.")
        plan = next((p for p in cloud.plans(True) if p["id"] == body.plan), None) if body.product != "scan" else None
        if plan and plan["price_month"] is None:
            raise HTTPException(400, f"Write to us about the {plan['name']} plan, so that we can agree on the details.")
        if body.website:
            return {"ok": True}
        if asked.blocked(f"to {email.lower()}"):
            raise HTTPException(429, "We already sent several emails to this address. Look in the spam folder, or try again in an hour.")
        for _ in range(5):  # so at most four an hour
            asked.failed(f"to {email.lower()}")
        token, now = secrets.token_urlsafe(32), time.time()
        data = {"company": " ".join(body.company.split()), "name": " ".join(body.name.split()), "phone": body.phone.strip(), "plan": plan["id"] if plan else "",
                "product": body.product, "scan_plan": body.scan_plan}
        db.run("INSERT INTO signups(token, email, data, created, expires) VALUES (?,?,?,?,?)", security.sha(token), email, json.dumps(data), now, now + 2 * DAY)
        if not cloud.settings()["confirm_email"]:
            return {"ok": True, "token": token}
        cloud.letter(email, "Confirm your email address", [f"Hello {data['name']}, one more step to open {PRODUCTS[body.product]} for {data['company']}.", "The link works for 2 days. If you did not sign up, ignore this email."],
                     f"{cloud.settings()['public_url']}/confirm#{token}", "Confirm and choose a password")
        return {"ok": True}

    @app.post("/platform/signup/confirm")
    def confirm(body: ConfirmIn, request: Request):
        slow_down(request, "confirm")
        digest = security.sha(body.token)
        with cloud.lock:
            row = db.one("SELECT * FROM signups WHERE token=? AND expires>?", digest, time.time())
            if not row:
                raise HTTPException(400, "This link was used already or is too old. Sign up again to get a new one.")
            mode, d = sign_up_mode(), json.loads(row["data"])
            if mode == "closed":
                raise HTTPException(403, "Signing up is closed at the moment.")
            product = d.get("product", "fabric")
            if product != "fabric" and not link.scan_url(request):
                raise HTTPException(400, "Compliance and Security cannot be chosen here.")
            # Without a confirmed address the other app waits for its operator's approval, whatever its settings say.
            more = {"scan": link.scan_url(request), "ticket": link.ticket(d["company"], d["name"], row["email"], d["scan_plan"], cloud.settings()["confirm_email"])} if product != "fabric" else {}
            if product == "scan":
                db.run("DELETE FROM signups WHERE token=? OR email=? COLLATE NOCASE", digest, row["email"])
                db.record(row["email"], "Signed up for Compliance and Security", d["company"], client=address(request))
                return {"mode": mode, "address": "", "username": row["email"], **more}
            if db.one("SELECT count(*) AS n FROM orgs WHERE email=? COLLATE NOCASE", row["email"])["n"] >= 3:
                raise HTTPException(409, "There are already three organisations with this email address.")
            offered = [p for p in cloud.plans(True) if p["price_month"] is not None]
            plan = next((p for p in offered if p["id"] == d["plan"]), None) or min(offered, key=lambda p: p["price_month"], default=None)
            if not plan:
                raise HTTPException(409, "There is no plan to start with. Write to us.")
            free = plan["price_month"] == 0
            org = cloud.create(d["company"], cloud.free_slug(d["company"]), plan["id"], d["name"], row["email"], d["phone"], body.password, "pending" if mode == "approval" else "active",
                               None if free else time.time() + plan["trial_days"] * DAY, not free)
            db.run("DELETE FROM signups WHERE token=? OR email=? COLLATE NOCASE", digest, row["email"])
        db.record(row["email"], "Organisation signed up", org.name, plan["name"], address(request))
        if mode == "approval":
            cloud.ask("approve", d["name"], row["email"], d["phone"], org.name, plan["id"], "", org.id)
        else:
            cloud.letter(row["email"], f"{org.name} is ready", ["Keep this address. You and your colleagues sign in there. Your user name is " + row["email"] + "."], org.address, "Open DB Fabric")
        return {"mode": mode, "address": org.prefix, "username": row["email"], **more}

    @app.post("/platform/find")
    def find(body: FindIn, request: Request):
        """Email someone the addresses of their organisations. The answer never says whether there are any."""
        slow_down(request, "find")
        email = notify.address(body.email, "Your email address")
        if not cloud.can_mail():
            raise HTTPException(503, "Email is not set up yet. Ask an admin of your organisation for the address.")
        if not asked.blocked(f"find {email.lower()}"):
            for _ in range(5):
                asked.failed(f"find {email.lower()}")
            found = cloud.of_person(email)
            base = cloud.settings()["public_url"]
            if found:
                cloud.letter(email, "Where you sign in to DB Fabric", [f"{o['name']}: {base}/o/{o['slug']}" for o in found], f"{base}/o/{found[0]['slug']}", f"Open {found[0]['name']}")
        return {"ok": True}

    @app.post("/platform/contact")
    def contact(body: ContactIn, request: Request):
        slow_down(request, "contact")
        email = notify.address(body.email, "Your email address")
        if not body.website:
            cloud.ask("contact", body.name.strip(), email, body.phone.strip(), body.company.strip(), "", body.message.strip())
        return {"ok": True}

    # ---- the operator's account ------------------------------------------------
    def operator(request: Request) -> dict:
        me = security.session_user(db, request.cookies.get(COOKIE))
        if not me:
            raise HTTPException(401, "Please sign in.")
        if me["must_change"] and request.url.path != "/platform/password":
            raise HTTPException(403, "Choose a new password first.")
        me["client"] = address(request)
        return me

    def signed_in(request: Request, token: str) -> Response:
        r = JSONResponse({"ok": True})
        r.set_cookie(COOKIE, token, max_age=12 * 3600, httponly=True, samesite="strict", secure=request.url.scheme == "https", path="/platform")
        return r

    @app.get("/platform/session")
    def session(request: Request):
        me = security.session_user(db, request.cookies.get(COOKIE))
        return {"user": me["username"] if me else None, "must_change": bool(me and me["must_change"]), "setup": db.one("SELECT 1 FROM users") is None, "company": COMPANY, "version": __version__,
                "waiting": db.one("SELECT count(*) AS n FROM requests WHERE done IS NULL")["n"] if me else 0}

    @app.post("/platform/setup")
    def setup(body: SetupIn, request: Request):
        who, expected = f"setup {address(request)}", security.setup_code(db)
        if expected is None:
            raise HTTPException(409, "An account already exists. Sign in instead.")
        if throttle.blocked(who):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        if not security.hmac.compare_digest(body.code.strip().encode(), expected.encode()):
            throttle.failed(who)
            raise HTTPException(400, "That setup code is not right. The installer printed it.")
        uid = security.create_user(db, body.username.strip(), body.password, "admin")
        security.setup_code(db)
        db.record(body.username.strip(), "First operator account created", client=address(request))
        return signed_in(request, security.open_session(db, uid, 12 * 3600))

    @app.post("/platform/login")
    def login(body: LoginIn, request: Request):
        who = f"{address(request)} {body.username.lower()}"
        if throttle.blocked(who):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        token = security.login(db, body.username.strip(), body.password)
        db.record(body.username.strip(), "Signed in" if token else "Sign-in refused", client=address(request))
        if not token:
            throttle.failed(who)
            raise HTTPException(400, "The user name or password is not right.")
        throttle.clear(who)
        db.run("UPDATE sessions SET expires=? WHERE token=?", time.time() + 12 * 3600, security.sha(token))
        return signed_in(request, token)

    @app.post("/platform/logout")
    def logout(request: Request):
        db.run("DELETE FROM sessions WHERE token=?", security.sha(request.cookies.get(COOKIE) or ""))
        r = JSONResponse({"ok": True})
        r.delete_cookie(COOKIE, path="/platform")
        return r

    @app.post("/platform/password")
    def password(body: PasswordIn, request: Request, me: dict = Depends(operator)):
        if not security.verify_password(body.current, db.one("SELECT password FROM users WHERE id=?", me["id"])["password"]):
            raise HTTPException(400, "The current password is not right.")
        if body.new == body.current:
            raise HTTPException(400, "Choose a password that differs from the current one.")
        db.run("UPDATE users SET password=?, must_change=0 WHERE id=?", security.hash_password(body.new), me["id"])
        db.run("DELETE FROM sessions WHERE user_id=? AND token<>?", me["id"], security.sha(request.cookies[COOKIE]))
        db.record(me["username"], "Own password changed", client=me["client"])
        return {"ok": True}

    # ---- customers ----------------------------------------------------------------
    def org_row(oid: int) -> dict:
        row = db.one("SELECT * FROM orgs WHERE id=? AND status<>'closed'", oid)
        if not row:
            raise HTTPException(404, "That organisation no longer exists.")
        return row

    def plan_row(pid: str) -> dict:
        row = next((p for p in cloud.plans() if p["id"] == pid), None)
        if not row:
            raise HTTPException(400, "That plan does not exist.")
        return row

    def state_of(o: dict) -> str:
        if o["status"] != "active":
            return o["status"]
        if o["until"] is None or time.time() < o["until"]:
            return "trial" if o["trial"] else "active"
        return "late" if time.time() < o["until"] + cloud.settings()["grace_days"] * DAY else "stopped"

    @app.get("/platform/guide")
    def read_guide(_: dict = Depends(operator)):
        """What operators need comes first, then what their customers read."""
        return sorted(guide.topics(), key=lambda t: not t["operator"])

    @app.get("/platform/guide/img/{name}")
    def guide_picture(name: str, _: dict = Depends(operator)):
        if not (file := guide.picture(name)):
            raise HTTPException(404, "There is no such picture.")
        return FileResponse(file)

    @app.get("/platform/orgs")
    def orgs(_: dict = Depends(operator)):
        for org in list(cloud.orgs.values()):
            org.flush()
        out = db.all("SELECT o.id, o.slug, o.name, o.status, o.plan, p.name AS plan_name, o.until, o.trial, o.contact, o.email, o.phone, o.created, coalesce(u.api_calls, 0) AS api_calls, coalesce(u.rows, 0) AS rows, coalesce(u.data, 0) AS data "
                     "FROM orgs o JOIN plans p ON p.id=o.plan LEFT JOIN usage u ON u.org_id=o.id AND u.month=? WHERE o.status<>'closed' ORDER BY o.name COLLATE NOCASE", this_month())
        for o in out:
            o["state"], o["data"] = state_of(o), in_gb(o["data"])
        return out

    @app.get("/platform/orgs/{oid}")
    def org_detail(oid: int, _: dict = Depends(operator)):
        o = org_row(oid)
        o.pop("folder")
        o.pop("told")
        o["extra"], o["state"] = json.loads(o["extra"]), state_of(o)
        o["plan_limits"] = plan_row(o["plan"])["limits"]
        o["address"] = cloud.settings()["public_url"] + f"/o/{o['slug']}"
        o["usage"] = cloud.usage(oid)
        o["payments"] = db.all("SELECT * FROM payments WHERE org_id=? ORDER BY id DESC", oid)
        live = cloud.open(o["slug"]) if o["status"] == "active" else None
        o["counts"] = {k: live.count(k) for k in ("users", "databases", "migrations", "endpoints", "syncs")} if live else None
        return o

    def first_link(org) -> str:
        """A link with which the first admin chooses a password."""
        live = cloud.open(org.slug)
        return live.app.state.link_for(live.store.one("SELECT id FROM users ORDER BY id LIMIT 1")["id"], 7 * DAY)

    @app.post("/platform/orgs")
    def add_org(body: OrgIn, me: dict = Depends(operator)):
        plan_row(body.plan)
        slug = body.slug.strip().lower() or cloud.free_slug(body.name)
        if not SLUG.fullmatch(slug):
            raise HTTPException(400, "The address can have small letters, digits and hyphens, at least 3 of them.")
        org = cloud.create(" ".join(body.name.split()), slug, body.plan, body.contact.strip(), notify.address(body.email, "The email address"), body.phone.strip(), None, until=body.until, trial=body.trial)
        db.record(me["username"], "Organisation added", org.name, plan_row(body.plan)["name"], me["client"])
        link = first_link(org)
        sent = cloud.letter(org.row["email"], f"Your DB Fabric account for {org.name}", [f"{COMPANY} opened DB Fabric for {org.name}. Your user name is {org.row['email']}.", "Choose a password to get in. The link works once, for 7 days."], link, "Choose a password")
        return {"id": org.id, "sent": sent, "link": None if sent else link}

    @app.put("/platform/orgs/{oid}")
    def edit_org(oid: int, body: OrgEdit, me: dict = Depends(operator)):
        o, new = org_row(oid), body.model_dump(exclude_unset=True)
        if "plan" in new:
            plan_row(new["plan"])
        if "email" in new:
            new["email"] = notify.address(new["email"], "The email address")
        if new.get("extra") is not None:
            try:
                new["extra"] = json.dumps(tidy_limits(new["extra"], True))
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
        new = {k: int(v) if k == "trial" else v for k, v in new.items() if (v is not None or k == "until") and v != o[k]}
        if new:
            db.run(f"UPDATE orgs SET {', '.join(f'{k}=?' for k in new)} WHERE id=?", *new.values(), oid)
            cloud.changed(oid)
            words = {"extra": "limits", "until": "end date"}
            db.record(me["username"], "Organisation changed", new.get("name", o["name"]), ", ".join(f"{words.get(k, k)}: {v}" if k in ("status", "plan") else words.get(k, k) for k, v in new.items()), me["client"])
            if o["status"] == "pending" and new.get("status") == "active":
                db.run("UPDATE requests SET done=?, done_by=? WHERE org_id=? AND kind='approve' AND done IS NULL", time.time(), me["username"], oid)
                if o["trial"] and o["until"]:  # the trial starts when they can use it
                    db.run("UPDATE orgs SET until=? WHERE id=?", time.time() + plan_row(new.get("plan", o["plan"]))["trial_days"] * DAY, oid)
                    cloud.changed(oid)
                cloud.letter(o["email"], f"{o['name']} is ready", [f"Your sign-up is approved. Your user name is {o['email']}, with the password you chose."], f"{cloud.settings()['public_url']}/o/{o['slug']}", "Open DB Fabric")
        return org_detail(oid)

    @app.post("/platform/orgs/{oid}/link")
    def new_link(oid: int, me: dict = Depends(operator)):
        """For a customer whose first admin never got in. Only while nobody has ever signed in."""
        o = org_row(oid)
        live = cloud.open(o["slug"])
        if not live:
            raise HTTPException(409, "Turn the organisation on first.")
        if live.store.one("SELECT 1 FROM users WHERE last_login IS NOT NULL"):
            raise HTTPException(409, "Somebody has signed in already. They can use “Forgot your password?” on their sign-in page.")
        db.record(me["username"], "New invitation link made", o["name"], client=me["client"])
        return {"link": first_link(live)}

    @app.delete("/platform/orgs/{oid}")
    def drop_org(oid: int, name: str = "", me: dict = Depends(operator)):
        o = org_row(oid)
        if name.strip() != o["name"]:
            raise HTTPException(400, "Type the name of the organisation exactly to delete it.")
        cloud.delete(oid)
        db.record(me["username"], "Organisation deleted", o["name"], client=me["client"])
        return {"ok": True}

    @app.post("/platform/orgs/{oid}/payments")
    def add_payment(oid: int, body: PaymentIn, me: dict = Depends(operator)):
        """Write down a payment that arrived some other way, and extend the plan."""
        o = org_row(oid)
        plan_row(body.plan)
        db.run("INSERT INTO payments(org_id, at, amount, currency, reference, plan, until, actor) VALUES (?,?,?,?,?,?,?,?)", oid, time.time(), body.amount, body.currency, body.reference.strip(), body.plan, body.until, me["username"])
        db.run("UPDATE orgs SET plan=?, until=?, trial=0 WHERE id=?", body.plan, body.until, oid)
        db.run("UPDATE requests SET done=?, done_by=? WHERE org_id=? AND kind='plan' AND done IS NULL", time.time(), me["username"], oid)
        cloud.changed(oid)
        db.record(me["username"], "Payment recorded", o["name"], f"{body.currency} {body.amount:,.2f}", me["client"])
        return org_detail(oid)

    # ---- plans, requests, settings ------------------------------------------------
    @app.get("/platform/all-plans")
    def all_plans(_: dict = Depends(operator)):
        used = {r["plan"]: r["n"] for r in db.all("SELECT plan, count(*) AS n FROM orgs WHERE status<>'closed' GROUP BY plan")}
        return {"plans": [{**p, "orgs": used.get(p["id"], 0)} for p in cloud.plans()], "limits": [{"id": k, "label": label} for k, (label, _) in LIMITS.items()]}

    @app.put("/platform/all-plans")
    def save_plan(body: PlanIn, me: dict = Depends(operator)):
        try:
            cloud.save_plan(body.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        for org in list(cloud.orgs.values()):
            if org.row["plan"] == body.id:
                cloud.changed(org.id)
        db.record(me["username"], "Plan saved", body.name, client=me["client"])
        return all_plans(me)

    @app.delete("/platform/all-plans/{pid}")
    def drop_plan(pid: str, me: dict = Depends(operator)):
        p = plan_row(pid)
        try:
            db.run("DELETE FROM plans WHERE id=?", pid)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Organisations still use this plan. Move them to another one first, or stop offering it.") from None
        db.record(me["username"], "Plan deleted", p["name"], client=me["client"])
        return all_plans(me)

    @app.get("/platform/requests")
    def requests(_: dict = Depends(operator)):
        return db.all("SELECT r.*, coalesce(p.name, r.plan) AS plan FROM requests r LEFT JOIN plans p ON p.id=r.plan ORDER BY r.done IS NOT NULL, r.id DESC LIMIT 200")

    @app.post("/platform/requests/{rid}/done")
    def close_request(rid: int, me: dict = Depends(operator)):
        db.run("UPDATE requests SET done=?, done_by=? WHERE id=? AND done IS NULL", time.time(), me["username"], rid)
        return {"ok": True}

    def shown_settings() -> dict:
        return {**cloud.settings(), "mail": {k: v for k, v in notify.shown(db).items() if k not in ("events", "recipients")}}

    @app.get("/platform/settings")
    def settings(_: dict = Depends(operator)):
        return shown_settings()

    @app.put("/platform/settings")
    def save_settings(body: SettingsIn, me: dict = Depends(operator)):
        new = body.model_dump()
        for k in ("public_url", "terms_url", "privacy_url"):
            new[k] = new[k].strip()
            if new[k] and not new[k].startswith(("https://", "http://")):
                raise HTTPException(400, "Addresses start with https://.")
        new["public_url"] = site(new["public_url"]) if new["public_url"] else ""
        new["support_email"] = notify.address(new["support_email"], "The support address") if new["support_email"].strip() else ""
        new["sites"] = sorted({site(s) for s in new["sites"] if s.strip()} - {"*"})
        if new["mode"] != "closed" and new["confirm_email"] and not (new["public_url"] and cloud.can_mail()):
            raise HTTPException(400, "Signing up needs the address of this service and a working mail account, because new customers confirm their email address.")
        cloud.save_settings(new)
        db.record(me["username"], "Service settings saved", detail=f"signing up: {new['mode']}", client=me["client"])
        return shown_settings()

    def mail_config(given: dict[str, Any], sending: bool) -> dict:
        return notify.validate({**notify.with_saved_secrets(given, notify.settings(db)), "recipients": [], "public_url": cloud.settings()["public_url"]}, sending)

    @app.put("/platform/mail")
    def save_mail(body: dict[str, Any], me: dict = Depends(operator)):
        c = mail_config(body, bool(body.get("enabled")))
        if not c["enabled"] and cloud.settings()["mode"] != "closed" and cloud.settings()["confirm_email"]:
            raise HTTPException(400, "Close signing up first, because new customers confirm their email address.")
        cloud.mail.save(c)
        db.record(me["username"], "Mail account saved", client=me["client"])
        return shown_settings()

    @app.post("/platform/mail/test")
    def test_mail(body: EmailTestIn, _: dict = Depends(operator)):
        cloud.mail.test(mail_config(body.settings, True), notify.address(body.to, "The test address"))
        return {"ok": True}

    @app.get("/platform/audit")
    def audit(before: int | None = None, _: dict = Depends(operator)):
        return db.all("SELECT * FROM audit WHERE id<? ORDER BY id DESC LIMIT 100", before or 2**62)

    @app.get("/platform/operators")
    def operators(_: dict = Depends(operator)):
        return db.all("SELECT id, username, must_change, created, last_login FROM users ORDER BY username COLLATE NOCASE")

    @app.post("/platform/operators")
    def add_operator(body: OperatorIn, me: dict = Depends(operator)):
        first = security.temporary_password()
        try:
            security.create_user(db, body.username.strip(), first, "admin", must_change=True)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "There is already an operator with that name.") from None
        db.record(me["username"], "Operator added", body.username.strip(), client=me["client"])
        return {"password": first}

    @app.delete("/platform/operators/{uid}")
    def drop_operator(uid: int, me: dict = Depends(operator)):
        if uid == me["id"]:
            raise HTTPException(400, "You cannot delete your own account.")
        row = db.one("SELECT username FROM users WHERE id=?", uid)
        if row:
            db.run("DELETE FROM users WHERE id=?", uid)
            db.record(me["username"], "Operator deleted", row["username"], client=me["client"])
        return {"ok": True}

    # ---- pages -------------------------------------------------------------------
    @app.get("/{path:path}")
    def page(path: str):
        if path.startswith("platform/"):
            raise HTTPException(404, "Not found.")
        file = (WEB / path).resolve()
        if path and file.is_relative_to(WEB.resolve()) and file.is_file() and file.suffix != ".html":
            return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else {})
        if not (WEB / "platform.html").exists():
            return Response("The web pages have not been built. Run: cd web && npm ci && npm run build", 503)
        return FileResponse(WEB / "platform.html", headers={"Cache-Control": "no-cache"})

    return app
