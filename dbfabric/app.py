"""The web server: the console's own API under /internal, user endpoints under /api."""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, unquote, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import COMPANY, __version__, backup, directory, docs, guide, notify, profile, schedule, security, serve, sso, sync, verify
from . import types as T
from .connectors import BY_ID, ENGINES, ConnectorError, explain, open_connector, secret_names
from .migrate import Runner, build_plans
from .pool import Pool
from .store import Store

log = logging.getLogger("dbfabric")
WEB = Path(__file__).parent / "static"
COOKIE = "dbfabric_session"
MAX_BODY = 1_000_000
MAX_BACKUP = 200_000_000
SITES = "sites"


class SetupIn(BaseModel):
    code: str
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=10, max_length=200)


class LoginIn(BaseModel):
    username: str
    password: str


class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=10, max_length=200)


Role = Literal["reader", "maintainer", "admin"]


class ProfileIn(BaseModel):
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    job_title: str | None = None
    department: str | None = None
    employee_id: str | None = None


class UserIn(ProfileIn):
    username: str = Field(min_length=1, max_length=120)
    role: Role


class UserEdit(BaseModel):
    role: Role | None = None
    disabled: bool | None = None


class EmailTestIn(BaseModel):
    to: str
    settings: dict[str, Any]


class ConnectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    engine: str
    config: dict[str, Any]


class MigrationIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source_id: int
    target_id: int
    spec: dict[str, Any]


class PreviewIn(MigrationIn):
    table: str


class EndpointIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    method: str = "GET"
    path: str
    connection_id: int
    enabled: bool = True
    spec: dict[str, Any]


class TryIn(EndpointIn):
    values: dict[str, Any] = {}


class SqlIn(BaseModel):
    connection_id: int
    sql: str
    params: list[dict[str, Any]] = []


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    endpoints: list[int] | None = None
    expires: float | None = Field(None, gt=0, lt=1e11)
    per_minute: int | None = Field(None, ge=1, le=1_000_000)
    writes: bool = False


class SitesIn(BaseModel):
    origins: list[str] = Field(max_length=50)


class BackupIn(BaseModel):
    password: str = Field(max_length=200)


def site(text: str) -> str:
    """One web address in the form browsers send it: https://shop.example.com"""
    text = re.sub(r"(?<=[^/:])/$", "", text.strip())
    if text == "*":
        return text
    try:
        parts = urlsplit(text if "://" in text else "https://" + text)
        port = parts.port
    except ValueError:
        parts = port = None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname or parts.path or parts.query or parts.fragment or parts.username or "*" in text or " " in text:
        raise HTTPException(400, f"“{text}” is not a web address like https://shop.example.com.")
    plain = port is None or port == {"http": 80, "https": 443}[parts.scheme]
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname.encode("idna").decode()
    return f"{parts.scheme}://{host}" + ("" if plain else f":{port}")


class ForgotIn(BaseModel):
    who: str = Field(min_length=1, max_length=254)


class WelcomeIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(min_length=10, max_length=200)


class PlanIn(BaseModel):
    plan: str = Field(max_length=40)
    message: str = Field("", max_length=2000)


def create_app(store: Store | None = None) -> FastAPI:
    """The app for one organisation. `store.host` is set when it is one of many in the hosted service."""
    store = store or Store()
    host = store.host
    base = host.prefix if host else ""
    pool = Pool(store)
    mail = notify.Notifier(store)

    def run_ended(rid: int) -> None:
        timer.run_finished(rid)  # first, so that the email can say when the next try is
        r = store.one("SELECT r.*, m.name FROM runs r JOIN migrations m ON m.id=r.migration_id WHERE r.id=?", rid)
        if r:
            words = {"done": "finished", "partial": "finished with failed tables", "mismatch": "finished, check found a problem", "cancelled": "stopped"}.get(r["status"], "failed")
            store.record(r["actor"] or "Unknown", f"Migration {words}", r["name"], f"{sum(t['written'] for t in json.loads(r['tables'])):,} rows written")
        mail.run_finished(rid)

    timer = schedule.Scheduler(store, None)
    runner = timer.runner = Runner(store, pool, run_ended)
    def sync_report(mid: int, good: bool, text: str) -> None:
        name = store.one("SELECT name FROM migrations WHERE id=?", mid)["name"]
        store.record("Live sync", "Live sync works again" if good else "Live sync is not working", name, text)
        mail.sync_changed(mid, name, good, text)

    syncer = sync.Syncer(store, runner, sync_report)
    throttle, meter, types = security.Throttle(), security.Meter(), docs.Types(pool)
    entra = sso.Entra(store)
    code = security.setup_code(store)
    if code:
        log.warning("No account exists yet. Open the app and use setup code %s", code)

    def start() -> None:
        mail.start()
        timer.start()
        syncer.resume()

    def stop() -> None:
        timer.stop()
        syncer.pause()
        runner.stopping = True
        for r in store.all("SELECT id FROM runs WHERE status IN ('queued','running')"):
            runner.cancel(r["id"])
        runner.jobs.shutdown(wait=True)
        mail.stop()
        pool.close()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        start()
        yield
        stop()

    app = FastAPI(title="DB Fabric Engine", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.pool, app.state.runner, app.state.mail, app.state.timer, app.state.syncer = store, pool, runner, mail, timer, syncer

    app.state.start, app.state.stop = start, stop

    @app.exception_handler(ConnectorError)
    async def _connector_error(_r: Request, exc: ConnectorError):
        return JSONResponse({"detail": str(exc)}, 400)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_r: Request, exc: RequestValidationError):
        e = exc.errors()[0]
        return JSONResponse({"detail": f"{str(e['loc'][-1]).capitalize()}: {e['msg'].lower()}."}, 422)

    most_backup = MAX_BACKUP // 4 if host else MAX_BACKUP

    def room(what: str) -> None:
        """Refuse to make one more of something than the plan of a hosted organisation includes."""
        if host and (full := host.full(what)):
            raise HTTPException(402, full)

    known: dict[str, set[str]] = {"sites": set((store.setting(SITES) or {}).get("origins", []))}

    def welcome(request: Request) -> dict[str, str]:
        """What a browser needs to hear before it lets another website read an answer."""
        origin, allowed = request.headers.get("origin"), known["sites"]
        if not origin or not allowed or not ("*" in allowed or origin in allowed):
            return {}
        return {"Access-Control-Allow-Origin": origin, "Access-Control-Expose-Headers": "X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset, Retry-After"}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and request.method == "OPTIONS" and request.headers.get("access-control-request-method"):
            extra = welcome(request)
            if extra:
                extra |= {"Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE", "Access-Control-Allow-Headers": "X-API-Key, Authorization, Content-Type", "Access-Control-Max-Age": "600"}
            return Response(None, 204, headers={**extra, "Vary": "Origin"})
        if int(request.headers.get("content-length") or 0) > (most_backup if path == "/internal/backups/upload" else MAX_BODY):
            return JSONResponse({"detail": "The request is too large."}, 413)
        if path.startswith("/internal/") and request.method not in ("GET", "HEAD") and request.headers.get("x-dbfabric") != "1":
            return JSONResponse({"detail": "Refused: the request did not come from the console."}, 403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if path.startswith("/api/") and known["sites"]:
            response.headers.update(welcome(request))
            response.headers["Vary"] = "Origin"
        if not path.startswith("/api/"):
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "same-origin"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if path.startswith(("/internal/", "/api/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def anyone(request: Request) -> dict:
        found = security.session_user(store, request.cookies.get(COOKIE))
        if not found:
            raise HTTPException(401, "Please sign in.")
        found["client"] = address(request)
        return found

    def address(request: Request) -> str:
        return request.client.host if request.client else ""

    def note(event: str, me: dict, what: str, name: str, path: str, detail: str = "") -> None:
        """Write a change to the audit log, and email whoever asked to hear about it."""
        store.record(me["username"], what, name, detail, me["client"])
        mail.changed(event, me["username"], what, name, path)

    def need(role: str):
        def check(request: Request, me: dict = Depends(anyone)) -> dict:
            if me["must_change"]:
                raise HTTPException(403, "Choose a new password first.")
            # Looking needs the given role. Anything that changes or runs something needs at least a maintainer.
            wanted = role if request.method == "GET" or role == "admin" else "maintainer"
            if not security.allows(me["role"], wanted):
                raise HTTPException(403, f"Your role is {me['role']}. This needs the {wanted} role.")
            return me
        return check

    user, maintainer, admin = need("reader"), need("maintainer"), need("admin")

    def signed_in(request: Request, token: str, r: Response | None = None) -> Response:
        r = r or JSONResponse({"ok": True})
        r.set_cookie(COOKIE, token, max_age=security.SESSION_SECONDS, httponly=True, samesite="strict",
                     secure=request.url.scheme == "https", path=base + "/internal")
        return r

    def has_sso() -> bool:
        return not host or bool(host.limits.get("sso"))

    def sso_included() -> None:
        if not has_sso():
            raise HTTPException(402, "Your plan does not include single sign-on. Choose another plan under Plan and usage.")

    # ---- account --------------------------------------------------------
    @app.get("/internal/session")
    def session(request: Request):
        found = security.session_user(store, request.cookies.get(COOKIE))
        return {"user": found["username"] if found else None, "name": found["full_name"] if found else None, "role": found["role"] if found else None, "source": found["source"] if found else None,
                "must_change": bool(found and found["must_change"]), "sso": sso.settings(store)["enabled"] and has_sso(), "setup": store.one("SELECT id FROM users LIMIT 1") is None, "version": __version__, "company": COMPANY,
                "org": host.shown(found["role"] if found else None) if host else None}

    @app.post("/internal/setup")
    def setup(body: SetupIn, request: Request):
        who = f"setup {request.client.host if request.client else ''}"
        expected = security.setup_code(store)
        if expected is None:
            raise HTTPException(409, "An account already exists. Sign in instead.")
        if throttle.blocked(who):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        if not security.hmac.compare_digest(body.code.strip().encode(), expected.encode()):
            throttle.failed(who)
            raise HTTPException(400, "That setup code is not right. The installer printed it, and it is in the setup-code file in the data folder.")
        uid = security.create_user(store, body.username.strip(), body.password, "admin")
        security.setup_code(store)
        store.record(body.username.strip(), "First account created", client=address(request))
        return signed_in(request, security.open_session(store, uid))

    @app.post("/internal/login")
    def login(body: LoginIn, request: Request):
        who = f"{request.client.host if request.client else ''} {body.username.lower()}"
        if throttle.blocked(who):
            raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
        token, how = security.login(store, body.username.strip(), body.password), ""
        if not token and has_sso():
            try:
                token, how = directory.sign_in(store, body.username, body.password), "Active Directory"
            except sso.SsoError as exc:
                throttle.failed(who)
                store.record(body.username.strip(), "Sign-in refused", detail=f"Active Directory: {exc}", client=address(request))
                raise HTTPException(400, str(exc)) from None
        if not token:
            throttle.failed(who)
            store.record(body.username.strip(), "Sign-in refused", client=address(request))
            raise HTTPException(400, "The user name or password is not right.")
        throttle.clear(who)
        store.record(security.session_user(store, token)["username"], "Signed in", detail=how, client=address(request))
        return signed_in(request, token)

    @app.post("/internal/logout")
    def logout(request: Request):
        store.run("DELETE FROM sessions WHERE token=?", security.sha(request.cookies.get(COOKIE) or ""))
        r = JSONResponse({"ok": True})
        r.delete_cookie(COOKIE, path=base + "/internal")
        return r

    @app.post("/internal/password")
    def password(body: PasswordIn, request: Request, me: dict = Depends(anyone)):
        if me["source"] != "local":
            raise HTTPException(400, "Your password is managed by Microsoft Entra ID." if me["source"] == "entra" else "Your password is managed in Active Directory. Change it in Windows.")
        row = store.one("SELECT * FROM users WHERE id=?", me["id"])
        if not security.verify_password(body.current, row["password"]):
            raise HTTPException(400, "The current password is not right.")
        if body.new == body.current:
            raise HTTPException(400, "Choose a password that differs from the current one.")
        store.run("UPDATE users SET password=?, must_change=0 WHERE id=?", security.hash_password(body.new), me["id"])
        store.run("DELETE FROM sessions WHERE user_id=? AND token<>?", me["id"], security.sha(request.cookies[COOKIE]))
        store.record(me["username"], "Own password changed", client=me["client"])
        return {"ok": True}

    # ---- links in emails, only in the hosted service ----------------------
    def link_for(uid: int, seconds: float) -> str:
        token = security.secrets.token_urlsafe(32)
        store.run("DELETE FROM links WHERE expires<? OR user_id=?", time.time(), uid)
        store.run("INSERT INTO links(token, user_id, expires) VALUES (?,?,?)", security.sha(token), uid, time.time() + seconds)
        return f"{host.address}/welcome#{token}"  # after the #, so that it stays out of server logs

    def invite(uid: int, name: str, email: str, by: str) -> bool:
        link = link_for(uid, 7 * 86400)
        return host.letter(email, f"You are invited to {host.name} on DB Fabric", [f"{by} gave you an account in {host.name} on DB Fabric. Your user name is {name}.",
                           "Choose a password to get in. The link works once, for 7 days."], link, "Choose a password")

    if host:
        app.state.link_for = link_for

        @app.post("/internal/forgot")
        def forgot(body: ForgotIn, request: Request):
            """Always gives the same answer, so that nobody can find out who has an account."""
            who, where = body.who.strip(), f"forgot {address(request)}"
            if throttle.blocked(where):
                raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")
            throttle.failed(where)
            for u in store.all("SELECT * FROM users WHERE source='local' AND disabled=0 AND (username=? OR email=? COLLATE NOCASE) LIMIT 5", who, who):
                to = u["email"] or u["username"]
                if notify.ADDRESS.match(to) and not throttle.blocked(f"mail {u['id']}"):
                    throttle.failed(f"mail {u['id']}")
                    host.letter(to, "Choose a new password", [f"Somebody asked for a new password for {u['username']} in {host.name}. If it was not you, ignore this email and nothing changes.",
                                "The link works once, for one hour."], link_for(u["id"], 3600), "Choose a new password")
                    store.record(u["username"], "New password link sent", client=address(request))
            return {"ok": True}

        @app.post("/internal/welcome")
        def welcome_link(body: WelcomeIn, request: Request):
            with store.lock:
                row = store.one("SELECT u.* FROM links l JOIN users u ON u.id=l.user_id WHERE l.token=? AND l.expires>? AND u.disabled=0 AND u.source='local'", security.sha(body.token), time.time())
                if not row:
                    raise HTTPException(400, "This link was used already or is too old. Ask for a new one with “Forgot your password?” on the sign-in page.")
                store.run("DELETE FROM links WHERE user_id=?", row["id"])
                store.run("UPDATE users SET password=?, must_change=0 WHERE id=?", security.hash_password(body.password), row["id"])
                store.run("DELETE FROM sessions WHERE user_id=?", row["id"])
            store.record(row["username"], "Password chosen with an email link", client=address(request))
            return signed_in(request, security.open_session(store, row["id"]))

        # ---- plan and usage ---------------------------------------------------
        @app.get("/internal/plan")
        def plan(_: dict = Depends(admin)):
            return host.report()

        @app.post("/internal/plan")
        def ask_for_plan(body: PlanIn, me: dict = Depends(admin)):
            said = host.choose(body.plan, body.message, me)
            store.record(me["username"], "Plan changed" if said == "changed" else "Plan change asked for", host.plan_name if said == "changed" else body.plan, client=me["client"])
            syncer.fit()
            return {"done": said, **host.report()}

    # ---- profile --------------------------------------------------------
    def details(body: ProfileIn) -> dict:
        given = {k: v for k, v in body.model_dump(include=set(profile.FIELDS)).items() if v is not None}
        try:
            return profile.clean(given)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    def save_profile(uid: int, body: ProfileIn, me: dict) -> dict:
        row = existing("users", uid, "account")
        try:
            changed = profile.save(store, row, details(body))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if changed:  # which details, not what they say
            store.record(me["username"], "Profile changed", row["username"], ", ".join(changed), me["client"])
        return profile.show(store, uid)

    @app.get("/internal/profile")
    def own_profile(me: dict = Depends(user)):
        return profile.show(store, me["id"])

    @app.put("/internal/profile")
    def edit_own_profile(body: ProfileIn, me: dict = Depends(anyone)):
        return save_profile(me["id"], body, me)

    @app.get("/internal/users/{uid}/profile")
    def user_profile(uid: int, _: dict = Depends(admin)):
        existing("users", uid, "account")
        return profile.show(store, uid)

    @app.put("/internal/users/{uid}/profile")
    def edit_user_profile(uid: int, body: ProfileIn, me: dict = Depends(admin)):
        return save_profile(uid, body, me)

    # ---- single sign-on -------------------------------------------------
    def back_with(problem: str) -> Response:
        """Return to the sign-in page with a message. A cookie, so that a link cannot put words on our page."""
        r = RedirectResponse(base + "/", 303)
        r.set_cookie("dbfabric_problem", quote(problem), max_age=60, samesite="lax", path=base or "/")
        return r

    @app.get("/internal/sso/start")
    def sso_start(request: Request):
        sso_included()
        try:
            address, browser = entra.begin()
        except sso.SsoError as exc:
            return back_with(str(exc))
        r = RedirectResponse(address, 303)
        # Lax, because the browser comes back from Microsoft's site.
        r.set_cookie("dbfabric_sso", browser, max_age=sso.PENDING_SECONDS, httponly=True, samesite="lax", secure=request.url.scheme == "https", path=base + "/internal/sso")
        return r

    @app.get("/internal/sso/callback")
    def sso_callback(request: Request):
        sso_included()
        try:
            token = entra.finish(dict(request.query_params), request.cookies.get("dbfabric_sso"))
            r = signed_in(request, token, RedirectResponse(base + "/", 303))
            store.record(security.session_user(store, token)["username"], "Signed in", detail="Microsoft Entra ID", client=address(request))
        except sso.SsoError as exc:
            log.info("single sign-on refused: %s", exc)
            store.record("Unknown", "Sign-in refused", detail=f"Microsoft Entra ID: {exc}", client=address(request))
            r = back_with(str(exc))
        r.delete_cookie("dbfabric_sso", path=base + "/internal/sso")
        return r

    def shown_sso() -> dict:
        c = sso.settings(store)
        return {**{k: v for k, v in c.items() if k != "client_secret"}, "has_secret": bool(c["client_secret"])}

    @app.get("/internal/sso/settings")
    def sso_settings(_: dict = Depends(admin)):
        return shown_sso()

    @app.put("/internal/sso/settings")
    def save_sso(body: dict[str, Any], me: dict = Depends(admin)):
        old = sso.settings(store)
        if body.get("enabled"):
            sso_included()
        try:
            c = sso.validate({**body, **({"public_url": host.origin} if host else {}), "client_secret": body.get("client_secret") or old["client_secret"]})
            if c["enabled"]:
                entra.discover(c["tenant"])
        except sso.SsoError as exc:
            raise HTTPException(400, str(exc)) from None
        store.save_setting(sso.SETTING, c)
        note("users", me, "Single sign-on settings saved", "on" if c["enabled"] else "off", "/users")
        return shown_sso()

    # ---- Active Directory -------------------------------------------------
    def shown_directory() -> dict:
        c = directory.settings(store)
        return {**{k: v for k, v in c.items() if k != "bind_password"}, "has_password": bool(c["bind_password"])}

    def typed_directory(body: dict[str, Any], on: bool = False) -> dict:
        old = directory.settings(store)
        password = body.get("bind_password")
        if not password and all(body.get(k, old[k]) == old[k] for k in ("servers", "port", "security", "check", "ca")):
            password = old["bind_password"]  # never hand a saved password to another server
        elif not password and old["bind_password"] and (on or body.get("enabled")):
            raise sso.SsoError("Enter the password of the reading account again, because the connection changed.")
        return directory.validate({**body, "bind_password": password or "", **({"enabled": True} if on else {})})

    @app.get("/internal/directory")
    def directory_settings(_: dict = Depends(admin)):
        return shown_directory()

    @app.post("/internal/directory/test")
    def test_directory(body: dict[str, Any], _: dict = Depends(admin)):
        try:
            return directory.test(typed_directory(body, True), str(body.get("person") or ""))
        except sso.SsoError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.put("/internal/directory")
    def save_directory(body: dict[str, Any], me: dict = Depends(admin)):
        if body.get("enabled"):
            sso_included()
        try:
            c = typed_directory(body)
            if c["enabled"] and (missing := directory.test(c)["missing"]):
                raise sso.SsoError(f"The directory has no group called {', '.join(missing)}.")
        except sso.SsoError as exc:
            raise HTTPException(400, str(exc)) from None
        store.save_setting(directory.SETTING, c)
        note("users", me, "Active Directory settings saved", "on" if c["enabled"] else "off", "/users")
        return shown_directory()

    # ---- email ----------------------------------------------------------
    def email_config(body: dict[str, Any], sending: bool | None = None) -> dict:
        try:
            if host:
                body = {**body, "public_url": host.origin}
            c = notify.validate(notify.with_saved_secrets(body, notify.settings(store)), sending, bool(host))
            if host and c["method"] == "included":
                host.check_recipients([r["address"] for r in c["recipients"]])
            return c
        except notify.EmailError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get("/internal/email")
    def email_settings(_: dict = Depends(admin)):
        return notify.shown(store)

    @app.put("/internal/email")
    def save_email(body: dict[str, Any], me: dict = Depends(admin)):
        mail.save(email_config(body))
        store.record(me["username"], "Email settings saved", client=me["client"])
        return notify.shown(store)

    @app.post("/internal/email/test")
    def test_email(body: EmailTestIn, _: dict = Depends(admin)):
        """Send one email with the settings on the screen, saved or not."""
        c = email_config({**body.settings, "recipients": []}, sending=True)
        try:
            to = notify.address(body.to, "The test address")
            if host and c["method"] == "included":
                host.check_recipients([to])
            mail.test(c, to)
        except notify.EmailError as exc:
            raise HTTPException(400, str(exc)) from None
        return {"ok": True}

    @app.get("/internal/email/log")
    def email_log(_: dict = Depends(admin)):
        return mail.recent()

    # ---- audit log ------------------------------------------------------
    def audit_rows(q: str, before: int | None, limit: int) -> list[dict]:
        like = "%" + "".join("\\" + c if c in "%_\\" else c for c in q.strip()) + "%"
        return store.all("SELECT * FROM audit WHERE id<? AND (actor LIKE ? ESCAPE '\\' OR action LIKE ? ESCAPE '\\' OR target LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\' OR client LIKE ? ESCAPE '\\') "
                         "ORDER BY id DESC LIMIT ?", before or 2**62, *[like] * 5, limit)

    @app.get("/internal/audit")
    def audit(q: str = "", before: int | None = None, _: dict = Depends(admin)):
        return audit_rows(q, before, 100)

    @app.get("/internal/audit/file")
    def audit_file(q: str = "", _: dict = Depends(admin)):
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["When (UTC)", "Who", "What", "Name", "Detail", "From address"])
        for r in audit_rows(q, None, 10**9):
            cells = [r["actor"], r["action"], r["target"], r["detail"], r["client"]]
            # A cell that starts like a formula would run in a spreadsheet.
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(r["at"])), *("'" + c if c[:1] in ("=", "+", "-", "@", "\t", "\r") else c for c in cells)])
        return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="dbfabric-audit.csv"'})

    # ---- websites that may call the APIs from a browser ------------------
    @app.get("/internal/sites")
    def sites(_: dict = Depends(admin)):
        return {"origins": sorted(known["sites"])}

    @app.put("/internal/sites")
    def save_sites(body: SitesIn, me: dict = Depends(admin)):
        origins = sorted({site(o) for o in body.origins if o.strip()})
        store.save_setting(SITES, {"origins": origins})
        known["sites"] = set(origins)
        store.record(me["username"], "Websites that may call the APIs changed", detail=", ".join(origins) or "none", client=me["client"])
        return {"origins": origins}

    # ---- backups of the app's own settings -------------------------------
    def put_back(data: bytes, me: dict, name: str) -> dict:
        if host:
            host.check_backup(data)
        with syncer.lock, runner.lock:
            if store.one("SELECT id FROM runs WHERE status IN ('queued','running')"):
                raise HTTPException(409, "A migration is running. Wait until it ends, or stop it first.")
            syncer.pause()
            try:
                store.restore(data)
            finally:
                syncer.resume()
        pool.close()
        routes["router"] = None
        known["sites"] = set((store.setting(SITES) or {}).get("origins", []))
        store.record(me["username"], "Settings restored from a backup", name, client=me["client"])
        timer.wake.set()
        return {"ok": True}

    @app.exception_handler(backup.BackupError)
    async def _backup_error(_r: Request, exc: backup.BackupError):
        return JSONResponse({"detail": str(exc)}, 400)

    @app.get("/internal/backups")
    def backups(_: dict = Depends(admin)):
        return backup.listed(store.folder)

    @app.post("/internal/backups/download")
    def download_backup(body: BackupIn, me: dict = Depends(admin)):
        with store.lock:
            plain = backup.pack(store.folder, store.db)
        data = backup.seal(plain, body.password)
        store.record(me["username"], "Backup downloaded", client=me["client"])
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="dbfabric-{time.strftime("%Y-%m-%d")}.backup"'})

    @app.post("/internal/backups/upload")
    async def upload_backup(request: Request, me: dict = Depends(admin)):
        """Restore from a downloaded file. The password comes in a header, percent-encoded."""
        raw = bytearray()
        async for part in request.stream():
            raw += part
            if len(raw) > most_backup:
                raise HTTPException(413, "The file is too large to be a backup.")
        password = unquote(request.headers.get("x-backup-password") or "")
        return await run_in_threadpool(lambda: put_back(backup.unseal(bytes(raw), password), me, "uploaded file"))

    @app.post("/internal/backups/{name}/restore")
    def restore_backup(name: str, me: dict = Depends(admin)):
        return put_back(backup.read(store.folder, name), me, name)

    # ---- users ----------------------------------------------------------
    @app.get("/internal/users")
    def users(_: dict = Depends(admin)):
        return store.all("SELECT id, username, full_name, email, phone, role, source, disabled, must_change, created, last_login FROM users ORDER BY username COLLATE NOCASE")

    def keep_an_admin(uid: int) -> None:
        """Someone must always be able to get in with a password, even when single sign-on breaks."""
        if not store.one("SELECT id FROM users WHERE role='admin' AND source='local' AND disabled=0 AND id<>?", uid):
            raise HTTPException(409, "This is the last admin who signs in with a password. Create another one first.")

    def is_key_admin(row: dict) -> bool:
        return row["role"] == "admin" and row["source"] == "local" and not row["disabled"]

    @app.post("/internal/users")
    def add_user(body: UserIn, me: dict = Depends(admin)):
        room("users")
        password, about, name = security.temporary_password(), details(body), body.username.strip()
        if host and not about.get("email") and notify.ADDRESS.match(name):
            about["email"] = name
        try:
            uid = security.create_user(store, body.username.strip(), password, body.role, must_change=True)
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"There is already an account called “{body.username.strip()}”.") from None
        profile.save(store, existing("users", uid, "account"), about)
        note("users", me, f"User added as {body.role}", body.username.strip(), "/users")
        if host and about.get("email") and invite(uid, name, about["email"], me["full_name"] or me["username"]):
            return {"id": uid, "invited": about["email"]}
        return {"id": uid, "password": password}

    @app.put("/internal/users/{uid}")
    def edit_user(uid: int, body: UserEdit, me: dict = Depends(admin)):
        with store.lock:
            row = existing("users", uid, "account")
            if body.role and body.role != row["role"]:
                if row["source"] != "local":
                    raise HTTPException(400, f"This person's role comes from {'Entra ID' if row['source'] == 'entra' else 'their Active Directory groups'}. Change it there. It applies at their next sign-in.")
                if is_key_admin(row):
                    keep_an_admin(uid)
                store.run("UPDATE users SET role=? WHERE id=?", body.role, uid)
                note("users", me, f"Role changed from {row['role']} to {body.role}", row["username"], "/users")
            if body.disabled is not None and body.disabled != bool(row["disabled"]):
                if body.disabled and is_key_admin(row):
                    keep_an_admin(uid)
                store.run("UPDATE users SET disabled=? WHERE id=?", int(body.disabled), uid)
                note("users", me, "User turned off" if body.disabled else "User turned on", row["username"], "/users")
                store.run("DELETE FROM sessions WHERE user_id=?", uid)
        return {"ok": True}

    @app.post("/internal/users/{uid}/reset")
    def reset_user(uid: int, me: dict = Depends(admin)):
        row = existing("users", uid, "account")
        if row["source"] != "local":
            raise HTTPException(400, f"This person signs in with {'Entra ID' if row['source'] == 'entra' else 'Active Directory'} and has no password here.")
        if uid == me["id"]:
            raise HTTPException(400, "Change your own password on your profile page.")
        if host:
            store.run("DELETE FROM links WHERE user_id=?", uid)
        password = security.temporary_password()
        store.run("UPDATE users SET password=?, must_change=1 WHERE id=?", security.hash_password(password), uid)
        store.run("DELETE FROM sessions WHERE user_id=?", uid)
        note("users", me, "Password reset", row["username"], "/users")
        return {"password": password}

    @app.delete("/internal/users/{uid}")
    def drop_user(uid: int, me: dict = Depends(admin)):
        with store.lock:
            row = existing("users", uid, "account")
            if uid == me["id"]:
                raise HTTPException(400, "You cannot delete your own account.")
            if is_key_admin(row):
                keep_an_admin(uid)
            store.run("DELETE FROM users WHERE id=?", uid)
            note("users", me, "User deleted", row["username"], "/users")
        return {"ok": True}

    # ---- connections ----------------------------------------------------
    def public(row: dict) -> dict:
        config = json.loads(row["config"])
        entry = BY_ID.get(row["engine"], {"label": row["engine"], "driver": ""})
        secrets = json.loads(store.fernet.decrypt(row["secrets"]))
        return {"id": row["id"], "name": row["name"], "engine": row["engine"], "engine_label": entry["label"], "driver": entry["driver"],
                "config": config, "saved_secrets": [k for k, v in secrets.items() if v], "ok": row["ok"], "message": row["message"],
                "checked": row["checked"],
                "place": config.get("path") or config.get("account") or config.get("project") or config.get("region") or config.get("host")}

    def existing(table: str, rid: int, what: str) -> dict:
        row = store.one(f"SELECT * FROM {table} WHERE id=?", rid)
        if not row:
            raise HTTPException(404, f"That {what} no longer exists.")
        return row

    def check_config(body: ConnectionIn, saved: dict | None = None) -> tuple[dict, dict]:
        """Split form values into plain and secret. Empty secrets keep their saved value."""
        if body.engine not in BY_ID or host and body.engine == "sqlite":
            raise HTTPException(400, "Unknown database type.")
        hidden = secret_names(body.engine)
        old = json.loads(store.fernet.decrypt(saved["secrets"])) if saved and saved["engine"] == body.engine else {}
        if old and any(json.loads(saved["config"]).get(k) != body.config.get(k) for k in ("host", "port", "endpoint_url", "account")):
            old = {}  # never send a stored password to a different server
        plain, secret = {}, {}
        for f in BY_ID[body.engine]["fields"]:
            v = body.config.get(f["name"])
            v = v.strip() if isinstance(v, str) and f["type"] != "password" else v
            if f["name"] in hidden:
                v = v or old.get(f["name"])
                if v:
                    secret[f["name"]] = v
                continue
            if f.get("required") and v in (None, ""):
                raise HTTPException(400, f"{f['label']} is required.")
            if v not in (None, ""):
                if f["type"] == "number":
                    try:
                        v = int(v)
                    except (TypeError, ValueError):
                        raise HTTPException(400, f"{f['label']} has to be a number.") from None
                plain[f["name"]] = v
        return plain, secret

    def probe(engine: str, config: dict, secrets: list) -> tuple[bool, str]:
        conn = None
        try:
            conn = open_connector(engine, config, "job")
            return True, conn.version()
        except Exception as exc:
            return False, explain(exc, secrets)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    log.debug("close failed", exc_info=True)

    @app.get("/internal/engines")
    def engines(_: dict = Depends(user)):
        return [e for e in ENGINES if e["id"] != "sqlite"] if host else ENGINES

    @app.get("/internal/connections")
    def connections(me: dict = Depends(user)):
        out = [public(r) for r in store.all("SELECT * FROM connections ORDER BY name COLLATE NOCASE")]
        if not security.allows(me["role"], "maintainer"):
            for c in out:  # sign-in details are only for people who manage connections
                c.update(config={}, saved_secrets=[], message=None)
        return out

    @app.post("/internal/connections/test")
    def test_connection(body: ConnectionIn, id: int | None = None, _: dict = Depends(user)):
        plain, secret = check_config(body, existing("connections", id, "connection") if id else None)
        ok, message = probe(body.engine, {**plain, **secret}, list(secret.values()))
        return {"ok": ok, "message": message}

    def save_connection(body: ConnectionIn, cid: int | None, me: dict) -> dict:
        saved = existing("connections", cid, "connection") if cid else None
        if not saved:
            room("databases")
        plain, secret = check_config(body, saved)
        ok, message = probe(body.engine, {**plain, **secret}, list(secret.values()))
        now, what_changed = time.time(), BY_ID[body.engine]["label"]
        if saved:  # names only, never the values
            old = {"name": saved["name"], "engine": saved["engine"], **json.loads(saved["config"]), **json.loads(store.fernet.decrypt(saved["secrets"]))}
            new = {"name": body.name.strip(), "engine": body.engine, **plain, **secret}
            what_changed = "Changed: " + (", ".join(sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))) or "nothing")
        values = (body.name.strip(), body.engine, json.dumps(plain), store.seal(secret), now, now, int(ok), message)
        try:
            if cid:
                store.run("UPDATE connections SET name=?, engine=?, config=?, secrets=?, updated=?, checked=?, ok=?, message=? WHERE id=?", *values, cid)
                pool.drop(cid)
            else:
                cid = store.run("INSERT INTO connections(name, engine, config, secrets, updated, checked, ok, message, created, created_by) VALUES (?,?,?,?,?,?,?,?,?,?)", *values, now, me["id"])
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"Another connection is already called “{body.name}”.") from None
        note("connections", me, "Database connection changed" if saved else "Database connection added", body.name.strip(), f"/databases/{cid}", what_changed)
        return public(existing("connections", cid, "connection"))

    @app.post("/internal/connections")
    def add_connection(body: ConnectionIn, me: dict = Depends(user)):
        return save_connection(body, None, me)

    @app.put("/internal/connections/{cid}")
    def edit_connection(cid: int, body: ConnectionIn, me: dict = Depends(user)):
        return save_connection(body, cid, me)

    @app.post("/internal/connections/{cid}/check")
    def recheck(cid: int, _: dict = Depends(user)):
        existing("connections", cid, "connection")
        row = store.connection(cid)
        ok, message = probe(row["engine"], row["config"], row["secret_values"])
        store.run("UPDATE connections SET checked=?, ok=?, message=? WHERE id=?", time.time(), int(ok), message, cid)
        return public(existing("connections", cid, "connection"))

    @app.delete("/internal/connections/{cid}")
    def drop_connection(cid: int, me: dict = Depends(user)):
        row = existing("connections", cid, "connection")
        used = [r["name"] for r in store.all("SELECT name FROM migrations WHERE source_id=? OR target_id=?", cid, cid)]
        used += [r["name"] for r in store.all("SELECT name FROM endpoints WHERE connection_id=?", cid)]
        if used:
            raise HTTPException(409, f"Still used by {', '.join(used[:5])}. Delete or change those first.")
        store.run("DELETE FROM connections WHERE id=?", cid)
        pool.drop(cid)
        note("connections", me, "Database connection deleted", row["name"], "/databases")
        return {"ok": True}

    def reach(cid: int, fn):
        """Call the database and turn driver errors into readable ones."""
        row = store.connection(cid)
        try:
            return fn(pool.get(cid))
        except (ConnectorError, HTTPException, serve.RequestError):
            raise
        except Exception as exc:
            raise HTTPException(502, explain(exc, row["secret_values"] if row else [])) from None

    @app.get("/internal/connections/{cid}/schemas")
    def schemas(cid: int, _: dict = Depends(user)):
        return reach(cid, lambda c: {"schemas": c.schemas(), "default": c.default_schema(), "sql": c.supports_sql, "sort": c.can_sort,
                                     "transactional": c.transactional})

    @app.get("/internal/connections/{cid}/tables")
    def tables(cid: int, schema: str | None = None, _: dict = Depends(user)):
        return reach(cid, lambda c: c.tables(schema or c.default_schema()))

    @app.get("/internal/connections/{cid}/columns")
    def columns(cid: int, table: str, schema: str | None = None, _: dict = Depends(user)):
        return reach(cid, lambda c: [x.as_dict() for x in c.columns(schema or c.default_schema(), table, fresh=True)])

    @app.get("/internal/connections/{cid}/rows")
    def rows(cid: int, table: str, schema: str | None = None, _: dict = Depends(maintainer)):
        def look(c):
            space = schema or c.default_schema()
            names = [x.name for x in c.columns(space, table)]
            data = [r for part in c.read(space, table, names, limit=20) for r in part]
            return {"columns": names, "rows": [[None if v is None else T.to_text(v)[:200] for v in r] for r in data]}
        return reach(cid, look)

    # ---- migrations -----------------------------------------------------
    def last_run(mid: int) -> dict | None:
        return store.one("SELECT id, status, created, started, finished, error FROM runs WHERE migration_id=? ORDER BY id DESC LIMIT 1", mid)

    def tidy(m: dict) -> None:
        m["schedule"] = json.loads(m["schedule"]) if m["schedule"] else None
        m.pop("retry_tables")
        m.pop("retry_attempt")

    @app.get("/internal/migrations")
    def migrations(_: dict = Depends(user)):
        out = store.all("SELECT m.*, s.name AS source, t.name AS target FROM migrations m JOIN connections s ON s.id=m.source_id "
                        "JOIN connections t ON t.id=m.target_id ORDER BY m.name COLLATE NOCASE")
        for m in out:
            m["tables"] = len(json.loads(m.pop("spec")).get("tables") or [])
            tidy(m)
            m["last_run"] = last_run(m["id"])
            live = syncer.shown(m["id"])
            m["sync"] = live["state"] if live and live["on"] else None
        return out

    @app.get("/internal/migrations/{mid}")
    def migration(mid: int, _: dict = Depends(user)):
        m = existing("migrations", mid, "migration")
        m["spec"] = json.loads(m["spec"])
        m["last_run"] = last_run(mid)
        m["sync"] = syncer.shown(mid)
        m["marks"] = store.all("SELECT source, value, updated FROM marks WHERE migration_id=? ORDER BY source", mid)
        tidy(m)
        return m

    def not_live(mid: int, what: str) -> None:
        if store.one("SELECT 1 FROM syncs WHERE migration_id=? AND running=1", mid):
            raise HTTPException(409, f"The live sync of this migration is on. Turn it off before you {what} it.")

    def save_migration(body: MigrationIn, mid: int | None, me: dict) -> dict:
        for cid in (body.source_id, body.target_id):
            existing("connections", cid, "connection")
        if not body.spec.get("tables"):
            raise HTTPException(400, "Pick at least one table to move.")
        if (body.spec.get("check") or "none") not in verify.MODES:
            raise HTTPException(400, "Unknown kind of check.")
        if mid:
            not_live(mid, "change")
        else:
            room("migrations")
        now, old = time.time(), mid
        values = (body.name.strip(), body.source_id, body.target_id, json.dumps(body.spec), now)
        try:
            if mid:
                existing("migrations", mid, "migration")
                store.run("UPDATE migrations SET name=?, source_id=?, target_id=?, spec=?, updated=? WHERE id=?", *values, mid)
            else:
                mid = store.run("INSERT INTO migrations(name, source_id, target_id, spec, updated, created, created_by) VALUES (?,?,?,?,?,?,?)", *values, now, me["id"])
        except sqlite3.IntegrityError:
            raise HTTPException(409, f"Another migration is already called “{body.name}”.") from None
        note("migrations", me, "Migration changed" if old else "Migration created", body.name.strip(), f"/migrations/{mid}")
        return migration(mid)

    @app.post("/internal/migrations")
    def add_migration(body: MigrationIn, me: dict = Depends(user)):
        return save_migration(body, None, me)

    @app.put("/internal/migrations/{mid}")
    def edit_migration(mid: int, body: MigrationIn, me: dict = Depends(user)):
        return save_migration(body, mid, me)

    def spare(table: str, name: str) -> str:
        """Copy of X, Copy 2 of X, and so on, within the 80 characters a name can have."""
        taken = {r["name"].lower() for r in store.all(f"SELECT name FROM {table}")}
        for n in range(1, 1000):
            new = f"Copy {n if n > 1 else ''} of {name}".replace("  ", " ")[:80].strip()
            if new.lower() not in taken:
                return new
        raise HTTPException(409, "There are too many copies already.")

    @app.post("/internal/migrations/{mid}/copy")
    def copy_migration(mid: int, me: dict = Depends(user)):
        """The same mapping under a new name. The schedule is left out, so that nothing runs by itself."""
        row = existing("migrations", mid, "migration")
        return save_migration(MigrationIn(name=spare("migrations", row["name"]), source_id=row["source_id"], target_id=row["target_id"], spec=json.loads(row["spec"])), None, me)

    @app.delete("/internal/migrations/{mid}")
    def drop_migration(mid: int, me: dict = Depends(user)):
        row = existing("migrations", mid, "migration")
        if store.one("SELECT id FROM runs WHERE migration_id=? AND status IN ('queued','running')", mid):
            raise HTTPException(409, "This migration is running. Stop it first.")
        syncer.turn_off(mid)
        store.run("DELETE FROM migrations WHERE id=?", mid)
        note("migrations", me, "Migration deleted", row["name"], "/migrations")
        return {"ok": True}

    @app.post("/internal/migrations/check")
    def check_migration(body: MigrationIn, _: dict = Depends(user)):
        def look(source):
            return reach(body.target_id, lambda target: build_plans(source, target, body.spec, body.source_id == body.target_id))
        plans = reach(body.source_id, look)
        return [{"source": p.source, "target": p.ref.name, "creates": p.creates, "mode": p.mode, "columns": len(p.ref.columns),
                 "problems": p.problems, "warnings": p.warnings} for p in plans]

    @app.post("/internal/migrations/preview")
    def preview_migration(body: PreviewIn, _: dict = Depends(user)):
        if host:
            host.may_look()
        return reach(body.source_id, lambda source: reach(body.target_id, lambda target: runner.preview(source, target, body.spec, body.table)))

    @app.post("/internal/migrations/{mid}/run")
    def run_migration(mid: int, me: dict = Depends(user)):
        existing("migrations", mid, "migration")
        rid = runner.start(mid, me["username"], actor_id=me["id"])
        store.record(me["username"], "Migration started", migration(mid)["name"], client=me["client"])
        return {"id": rid}

    @app.put("/internal/migrations/{mid}/schedule")
    def save_schedule(mid: int, body: dict[str, Any], me: dict = Depends(user)):
        row = existing("migrations", mid, "migration")
        s = schedule.validate(body)
        if s["on"]:
            not_live(mid, "schedule")
        timer.save(mid, s)
        note("migrations", me, "Schedule changed" if s["on"] else "Schedule turned off", row["name"], f"/migrations/{mid}", schedule.describe(s))
        return migration(mid)

    @app.put("/internal/migrations/{mid}/sync")
    def start_sync(mid: int, body: dict[str, Any], me: dict = Depends(user)):
        row = existing("migrations", mid, "migration")
        s, spec = sync.validate(body), json.loads(row["spec"])
        reach(row["source_id"], lambda source: reach(row["target_id"], lambda target: sync.check(build_plans(source, target, spec, row["source_id"] == row["target_id"]), s["deletes"])))
        syncer.start(mid, s, me["username"])
        note("migrations", me, "Live sync turned on", row["name"], f"/migrations/{mid}", f"every {s['seconds']} seconds" + (", deletes rows too" if s["deletes"] else ""))
        return syncer.shown(mid)

    @app.get("/internal/migrations/{mid}/sync")
    def see_sync(mid: int, _: dict = Depends(user)):
        existing("migrations", mid, "migration")
        return syncer.shown(mid)

    @app.delete("/internal/migrations/{mid}/sync")
    def stop_sync(mid: int, me: dict = Depends(user)):
        row = existing("migrations", mid, "migration")
        syncer.turn_off(mid)
        note("migrations", me, "Live sync turned off", row["name"], f"/migrations/{mid}")
        return syncer.shown(mid)

    @app.post("/internal/migrations/{mid}/start-over")
    def start_over(mid: int, me: dict = Depends(user)):
        """Forget what was copied before, so that the next run copies every row again."""
        row = existing("migrations", mid, "migration")
        if store.one("SELECT id FROM runs WHERE migration_id=? AND status IN ('queued','running')", mid):
            raise HTTPException(409, "This migration is running. Wait until it ends.")
        not_live(mid, "reset")
        store.run("DELETE FROM marks WHERE migration_id=?", mid)
        note("migrations", me, "Migration set to copy everything again", row["name"], f"/migrations/{mid}")
        return migration(mid)

    @app.get("/internal/migrations/{mid}/runs")
    def runs(mid: int, me: dict = Depends(user)):
        out = store.all("SELECT * FROM runs WHERE migration_id=? ORDER BY id DESC LIMIT 50", mid)
        for r in out:
            r["tables"] = json.loads(r["tables"])
            if not security.allows(me["role"], "maintainer"):
                for t in r["tables"]:
                    if t.get("check"):
                        t["check"].pop("examples", None)  # these name rows of data
        return out

    @app.post("/internal/runs/{rid}/stop")
    def stop_run(rid: int, me: dict = Depends(user)):
        runner.cancel(rid)
        row = store.one("SELECT m.name FROM runs r JOIN migrations m ON m.id=r.migration_id WHERE r.id=?", rid)
        store.record(me["username"], "Migration told to stop", row["name"] if row else "", client=me["client"])
        return {"ok": True}

    # ---- endpoints ------------------------------------------------------
    routes: dict[str, Any] = {"router": None}

    def router() -> serve.Router:
        if routes["router"] is None:
            rows = store.all("SELECT * FROM endpoints WHERE enabled=1")
            for r in rows:
                r["spec"] = json.loads(r["spec"])
            routes["router"] = serve.Router(rows)
        return routes["router"]

    @app.get("/internal/endpoints")
    def endpoints(_: dict = Depends(user)):
        day = time.time() - 86400
        out = store.all("SELECT e.id, e.name, e.method, e.path, e.enabled, e.connection_id, e.spec, c.name AS connection, "
                        "(SELECT count(*) FROM calls k WHERE k.endpoint_id=e.id AND k.at>?) AS calls, "
                        "(SELECT count(*) FROM calls k WHERE k.endpoint_id=e.id AND k.at>? AND k.status>=500) AS errors "
                        "FROM endpoints e JOIN connections c ON c.id=e.connection_id ORDER BY e.path, e.method", day, day)
        for e in out:
            spec = json.loads(e.pop("spec"))
            e["public"] = bool(spec.get("public"))
            e["action"] = serve.action_of(spec)
            e["reads"] = "SQL query" if spec.get("mode") == "sql" else spec.get("table")
        return out

    @app.get("/internal/endpoints/{eid}")
    def endpoint(eid: int, _: dict = Depends(user)):
        e = existing("endpoints", eid, "endpoint")
        e["spec"] = json.loads(e["spec"])
        return e

    def save_endpoint(body: EndpointIn, eid: int | None, me: dict) -> dict:
        existing("connections", body.connection_id, "connection")
        if not eid:
            room("endpoints")
        serve.check(body.method, body.path, body.spec)
        for other in store.all("SELECT id, name, method, path FROM endpoints"):
            if other["id"] != eid and other["method"] == body.method and serve.shape(other["path"]) == serve.shape(body.path):
                raise HTTPException(409, f"“{other['name']}” already answers {body.method} {other['path']}.")
        now, old = time.time(), eid
        values = (body.name.strip(), body.method, body.path, body.connection_id, int(body.enabled), json.dumps(body.spec), now)
        if eid:
            existing("endpoints", eid, "endpoint")
            store.run("UPDATE endpoints SET name=?, method=?, path=?, connection_id=?, enabled=?, spec=?, updated=? WHERE id=?", *values, eid)
        else:
            eid = store.run("INSERT INTO endpoints(name, method, path, connection_id, enabled, spec, updated, created, created_by) VALUES (?,?,?,?,?,?,?,?,?)", *values, now, me["id"])
        routes["router"] = None
        note("endpoints", me, "API endpoint changed" if old else "API endpoint created", f"{body.name.strip()} ({body.method} /api{body.path})", f"/endpoints/{eid}")
        return endpoint(eid)

    @app.post("/internal/endpoints")
    def add_endpoint(body: EndpointIn, me: dict = Depends(user)):
        return save_endpoint(body, None, me)

    @app.put("/internal/endpoints/{eid}")
    def edit_endpoint(eid: int, body: EndpointIn, me: dict = Depends(user)):
        return save_endpoint(body, eid, me)

    @app.post("/internal/endpoints/{eid}/copy")
    def copy_endpoint(eid: int, me: dict = Depends(user)):
        """The same endpoint at a new address, turned off until someone has looked at it."""
        row = existing("endpoints", eid, "endpoint")
        taken = {(r["method"], serve.shape(r["path"])) for r in store.all("SELECT method, path FROM endpoints")}
        head, slash, rest = row["path"][1:].partition("/")
        path = next(p for n in range(1, 1000) if (row["method"], serve.shape(p := f"/{head}-copy{n if n > 1 else ''}{slash}{rest}")) not in taken)
        return save_endpoint(EndpointIn(name=spare("endpoints", row["name"]), method=row["method"], path=path, connection_id=row["connection_id"], enabled=False, spec=json.loads(row["spec"])), None, me)

    @app.delete("/internal/endpoints/{eid}")
    def drop_endpoint(eid: int, me: dict = Depends(user)):
        row = existing("endpoints", eid, "endpoint")
        store.run("DELETE FROM endpoints WHERE id=?", eid)
        note("endpoints", me, "API endpoint deleted", f"{row['name']} ({row['method']} /api{row['path']})", "/endpoints")
        routes["router"] = None
        return {"ok": True}

    @app.post("/internal/endpoints/try")
    def try_endpoint(body: TryIn, _: dict = Depends(user)):
        serve.check(body.method, body.path, body.spec)
        if host and (stopped := host.count_call()):
            raise HTTPException(stopped[1], stopped[0])
        begun = time.perf_counter()
        try:
            result, count = reach(body.connection_id, lambda c: serve.execute(c, body.spec, body.values))
            status, payload = 201 if serve.action_of(body.spec) == "add" else 200, result
        except serve.RequestError as exc:
            status, payload, count = exc.status, {"error": str(exc)}, 0
        return Response(serve.dumps({"status": status, "ms": round((time.perf_counter() - begun) * 1000, 1), "count": count, "body": payload}),
                        media_type="application/json")

    @app.post("/internal/endpoints/sql-columns")
    def sql_columns(body: SqlIn, _: dict = Depends(user)):
        """The column names a query returns, so they can be renamed in the payload."""
        params = {p["name"]: (p.get("type") or "text", None) for p in body.params}
        return reach(body.connection_id, lambda c: c.query(body.sql, params, 1, 0)[0])

    @app.get("/internal/endpoints/{eid}/calls")
    def calls(eid: int, _: dict = Depends(user)):
        return store.all("SELECT at, status, ms, rows, key_name, client, error FROM calls WHERE endpoint_id=? ORDER BY id DESC LIMIT 50", eid)

    # ---- activity -------------------------------------------------------
    @app.get("/internal/activity/days")
    def activity_days(offset: int = 0, days: int = 14, _: dict = Depends(user)):
        """Totals for each day in the time zone of the person looking. `offset` is minutes east of UTC."""
        days, shift = max(1, min(days, 90)), max(-900, min(offset, 900)) * 60
        today = int((time.time() + shift) // 86400)
        start = (today - days + 1) * 86400 - shift
        out = {d: {"day": d * 86400, "good": 0, "bad": 0, "rows": 0, "calls": 0, "errors": 0} for d in range(today - days + 1, today + 1)}
        for r in store.all("SELECT created, status, tables FROM runs WHERE created>=? AND status NOT IN ('queued','running')", start):
            d = out[int((r["created"] + shift) // 86400)]
            d["good" if r["status"] in ("done", "cancelled") else "bad"] += 1
            d["rows"] += sum(t["written"] for t in json.loads(r["tables"]))
        for r in store.all("SELECT slot, sum(calls) AS calls, sum(errors) AS errors FROM call_slots WHERE slot>=? GROUP BY slot", start // 900):
            d = out.get(int((r["slot"] * 900 + shift) // 86400))
            if d:
                d["calls"] += r["calls"]
                d["errors"] += r["errors"]
        return list(out.values())

    @app.get("/internal/activity/runs")
    def activity_runs(before: int | None = None, only: str = "", _: dict = Depends(user)):
        where = {"bad": " AND r.status IN ('failed','partial','mismatch')", "live": " AND r.status IN ('queued','running')"}.get(only, "")
        out = store.all("SELECT r.id, r.migration_id, r.status, r.created, r.started, r.finished, r.error, r.actor, r.origin, r.attempt, r.tables, m.name FROM runs r "
                        f"JOIN migrations m ON m.id=r.migration_id WHERE r.id<?{where} ORDER BY r.id DESC LIMIT 50", before or 2**62)
        for r in out:
            tables = json.loads(r.pop("tables"))
            r["tables"], r["rows"] = len(tables), sum(t["written"] for t in tables)
        return out

    @app.get("/internal/activity/calls")
    def activity_calls(before: int | None = None, only: str = "", _: dict = Depends(user)):
        where = {"bad": " AND k.status>=500", "refused": " AND k.status BETWEEN 400 AND 499"}.get(only, "")
        return store.all("SELECT k.id, k.endpoint_id, k.at, k.status, k.ms, k.rows, k.key_name, k.client, k.error, e.method, e.path FROM calls k "
                         f"JOIN endpoints e ON e.id=k.endpoint_id WHERE k.id<?{where} ORDER BY k.id DESC LIMIT 50", before or 2**62)

    # ---- API keys -------------------------------------------------------
    @app.get("/internal/keys")
    def keys(_: dict = Depends(user)):
        out = store.all("SELECT id, name, prefix, endpoints, created, last_used, expires, per_minute, writes FROM api_keys ORDER BY id DESC")
        for k in out:
            k["endpoints"] = json.loads(k["endpoints"]) if k["endpoints"] else None
        return out

    @app.post("/internal/keys")
    def add_key(body: KeyIn, me: dict = Depends(user)):
        if body.endpoints is not None and not body.endpoints:
            raise HTTPException(400, "Pick at least one endpoint for this key.")
        key, prefix, digest = security.new_api_key()
        kid = store.run("INSERT INTO api_keys(name, prefix, hash, endpoints, created, expires, per_minute, created_by, writes) VALUES (?,?,?,?,?,?,?,?,?)", body.name.strip(), prefix, digest,
                        json.dumps(body.endpoints) if body.endpoints is not None else None, time.time(), body.expires, body.per_minute, me["id"], int(body.writes))
        note("keys", me, "API key created", body.name.strip(), "/keys")
        return {"id": kid, "key": key}

    @app.put("/internal/keys/{kid}")
    def edit_key(kid: int, body: KeyIn, me: dict = Depends(user)):
        existing("api_keys", kid, "key")
        if body.endpoints is not None and not body.endpoints:
            raise HTTPException(400, "Pick at least one endpoint for this key.")
        store.run("UPDATE api_keys SET name=?, endpoints=?, expires=?, per_minute=?, writes=? WHERE id=?", body.name.strip(), json.dumps(body.endpoints) if body.endpoints is not None else None,
                  body.expires, body.per_minute, int(body.writes), kid)
        note("keys", me, "API key changed", body.name.strip(), "/keys")
        return {"ok": True}

    @app.delete("/internal/keys/{kid}")
    def drop_key(kid: int, me: dict = Depends(user)):
        row = existing("api_keys", kid, "key")
        store.run("DELETE FROM api_keys WHERE id=?", kid)
        note("keys", me, "API key revoked", row["name"], "/keys")
        return {"ok": True}

    # ---- the public API -------------------------------------------------
    def reply(status: int, body: Any) -> Response:
        return Response(serve.dumps(body), status, media_type="application/json")

    def key_for(request: Request) -> dict | None:
        given = request.headers.get("x-api-key") or ""
        auth = request.headers.get("authorization") or ""
        if not given and auth.lower().startswith("bearer "):
            given = auth[7:].strip()
        return store.one("SELECT * FROM api_keys WHERE hash=?", security.sha(given)) if given else None

    def opens(key: dict, e: dict) -> bool:
        """A key for every endpoint still needs a separate yes for the ones that change data."""
        if key["endpoints"]:
            return e["id"] in json.loads(key["endpoints"])
        return bool(key["writes"]) or serve.action_of(e["spec"]) == "read"

    def expired(key: dict) -> bool:
        return bool(key["expires"]) and key["expires"] <= time.time()

    def answer(request: Request, e: dict, given: dict, records: list | None) -> Response:
        begun = time.perf_counter()
        client = request.client.host if request.client else ""
        key = key_for(request)
        count, error, headers, log_it = None, None, {}, True
        try:
            if not e["spec"].get("public"):
                if key is None:
                    raise serve.RequestError("Send a valid API key in the X-API-Key header.", 401)
                if expired(key):
                    raise serve.RequestError("This API key has expired.", 401)
                if not opens(key, e):
                    raise serve.RequestError("This API key is not allowed to call this endpoint.", 403)
                if key["per_minute"]:
                    left, wait = meter.take(key["id"], key["per_minute"])
                    headers = {"X-RateLimit-Limit": str(key["per_minute"]), "X-RateLimit-Remaining": str(max(left, 0)), "X-RateLimit-Reset": str(wait)}
                    if left < 0:
                        headers["Retry-After"] = str(wait)
                        log_it = left == -1  # one line a minute, so that a runaway program does not fill the log
                        raise serve.RequestError(f"This API key can make {key['per_minute']} requests a minute. Try again in {wait} seconds.", 429)
            if host and (stopped := host.count_call()):
                log_it = False
                raise serve.RequestError(*stopped)
            action = serve.action_of(e["spec"])
            if records is not None and action == "read":
                raise serve.RequestError("The request body has to be a JSON object.")
            conn = pool.get(e["connection_id"])
            body, count = serve.execute(conn, e["spec"], given) if action == "read" else serve.change(conn, e["spec"], given, records)
            status = 201 if action == "add" else 200
            response = reply(status, body)
        except serve.RequestError as exc:
            status, error = exc.status, str(exc)
            response = reply(status, {"error": error})
        except Exception as exc:
            # The caller gets no database details. They are in the call log.
            row = store.connection(e["connection_id"])
            status, error = 502, explain(exc, row["secret_values"] if row else [])
            response = reply(status, {"error": "The database behind this endpoint could not answer."})
        response.headers.update(headers)
        if log_it:
            store.log_call(e["id"], status, (time.perf_counter() - begun) * 1000, count, key["name"] if key else None, client, error)
        if status >= 500:
            mail.endpoint_failed(e, status, error)
        if key and (key["last_used"] or 0) < time.time() - 60:
            store.run("UPDATE api_keys SET last_used=? WHERE id=?", time.time(), key["id"])
        return response

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def public_api(path: str, request: Request):
        e, in_path, known = await run_in_threadpool(lambda: router().find(request.method, "/" + path))
        if e is None:
            return reply(405 if known else 404, {"error": "This path does not accept that method." if known else "There is no endpoint at this path."})
        given: dict[str, Any] = dict(request.query_params)
        records = None
        if request.method != "GET":
            raw = b""
            async for part in request.stream():
                raw += part
                if len(raw) > MAX_BODY:
                    return reply(413, {"error": "The request body is too large."})
            if raw.strip():
                try:
                    body = json.loads(raw)
                except ValueError:
                    return reply(400, {"error": "The request body is not valid JSON."})
                if isinstance(body, list):
                    records = body
                elif isinstance(body, dict):
                    given.update(body)
                else:
                    return reply(400, {"error": "The request body has to be a JSON object."})
        given.update(in_path)
        return await run_in_threadpool(answer, request, e, given, records)

    # ---- documentation for developers ------------------------------------
    def described(request: Request, allowed) -> dict:
        rows = store.all("SELECT * FROM endpoints WHERE enabled=1 ORDER BY path, method")
        for r in rows:
            r["spec"] = json.loads(r["spec"])
        return docs.build([r for r in rows if allowed(r)], types, (host.address if host else str(request.base_url).rstrip("/")) + "/api", __version__)

    @app.get("/internal/docs")
    def console_docs(request: Request, _: dict = Depends(user)):
        return described(request, lambda _e: True)

    # ---- how to use this app ---------------------------------------------
    @app.get("/internal/guide")
    def read_guide(me: dict = Depends(user)):
        """Topics about the server are for its own admins. In the hosted service they are on the operator's pages."""
        return [t for t in guide.topics() if not t["operator"] or not host and me["role"] == "admin"]

    @app.get("/internal/guide/img/{name}")
    def guide_picture(name: str, _: dict = Depends(user)):
        if not (file := guide.picture(name)):
            raise HTTPException(404, "There is no such picture.")
        return FileResponse(file)

    @app.get("/docs/openapi.json")
    def public_docs(request: Request):
        """What the caller may use: public endpoints, and with an API key also the ones it opens."""
        key = key_for(request)
        if key is None and (request.headers.get("x-api-key") or request.headers.get("authorization")):
            raise HTTPException(401, "This API key is not valid.")
        if key and expired(key):
            raise HTTPException(401, "This API key has expired.")
        return described(request, lambda e: e["spec"].get("public") or key and opens(key, e))

    @app.get("/health")
    def health():
        store.one("SELECT 1")
        return {"status": "ok"}

    # ---- the console ----------------------------------------------------
    @app.get("/{path:path}")
    def console(path: str):
        if path.startswith("internal/"):
            raise HTTPException(404, "Not found.")
        file = (WEB / path).resolve()
        if path and file.is_relative_to(WEB.resolve()) and file.is_file():
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") else {}
            return FileResponse(file, headers=headers)
        if not (WEB / "index.html").exists():
            return Response("The web console has not been built. Run: cd web && npm ci && npm run build", 503)
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    return app
