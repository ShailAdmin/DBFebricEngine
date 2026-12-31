"""Single sign-on with Microsoft Entra ID (formerly Azure AD), through OpenID Connect."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlencode, urlsplit

import jwt
import requests

from . import security
from .store import Store

SETTING = "entra"
SESSION_SECONDS = 12 * 3600  # shorter than local sessions, so changes in Entra ID take effect the same day
PENDING_SECONDS = 600
TENANT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{2,}$")
SHARED_TENANTS = {"common", "organizations", "consumers"}
AUTHORITY = "https://login.microsoftonline.com"
DEFAULTS = {"enabled": False, "tenant": "", "client_id": "", "client_secret": "", "public_url": "",
            "reader": "Reader", "maintainer": "Maintainer", "admin": "Admin", "fallback": ""}


class SsoError(Exception):
    """A sign-in problem, in words for the person signing in."""


def settings(store: Store) -> dict:
    return {**DEFAULTS, **(store.setting(SETTING) or {}), **({"public_url": store.host.address} if store.host else {})}


def redirect_uri(config: dict) -> str:
    return config["public_url"] + "/internal/sso/callback"


def validate(config: dict) -> dict:
    """Check settings typed in by an admin and return them tidied up."""
    c = {k: (v.strip() if isinstance(v, str) else v) for k, v in {**DEFAULTS, **config}.items() if k in DEFAULTS}
    c["public_url"] = c["public_url"].rstrip("/")
    if c["fallback"] not in ("", *security.ROLES):
        raise SsoError("Choose what happens to people without a role.")
    if not c["enabled"]:
        return c
    if not TENANT_RE.match(c["tenant"]) or c["tenant"].lower() in SHARED_TENANTS:
        raise SsoError("Enter your own directory (tenant) ID. Shared tenants such as “common” would let other organisations in.")
    if not c["client_id"]:
        raise SsoError("Enter the application (client) ID.")
    if not c["client_secret"]:
        raise SsoError("Enter the client secret value.")
    url = urlsplit(c["public_url"])
    if not url.hostname or url.path or url.query or url.scheme not in ("http", "https"):
        raise SsoError("The address of this app has to look like https://data.example.com, with nothing after the name.")
    if url.scheme == "http" and url.hostname != "localhost":
        raise SsoError("Microsoft only signs people in to HTTPS addresses. Turn on HTTPS for this app first. The steps are in the README.")
    return c


def role_for(config: dict, claims: dict) -> str | None:
    """The highest role that matches an app role name or a security group ID."""
    held = {str(v).lower() for name in ("roles", "groups") for v in (claims.get(name) or [])}
    for role in reversed(security.ROLES):
        wanted = {w.strip().lower() for w in config[role].split(",") if w.strip()}
        if wanted & held:
            return role
    return config["fallback"] or None


class Entra:
    def __init__(self, store: Store):
        self.store = store
        self.lock = threading.Lock()
        self.pending: dict[str, dict] = {}
        self.known: dict[str, tuple[float, dict]] = {}
        self.keys: dict[str, jwt.PyJWKClient] = {}

    def discover(self, tenant: str) -> dict:
        hit = self.known.get(tenant)
        if hit and time.monotonic() - hit[0] < 3600:
            return hit[1]
        try:
            r = requests.get(f"{AUTHORITY}/{tenant}/v2.0/.well-known/openid-configuration", timeout=10)
        except requests.RequestException:
            raise SsoError("Microsoft's sign-in service could not be reached from this server. Check that it can open login.microsoftonline.com.") from None
        if r.status_code != 200:
            raise SsoError("Microsoft does not know that directory (tenant) ID.")
        doc = r.json()
        self.known[tenant] = (time.monotonic(), doc)
        return doc

    def begin(self) -> tuple[str, str]:
        """Start a sign-in. Returns where to send the browser and a value to keep in its cookie."""
        c = settings(self.store)
        if not c["enabled"]:
            raise SsoError("Single sign-on is turned off.")
        doc = self.discover(c["tenant"])
        state, nonce, verifier, browser = (secrets.token_urlsafe(32) for _ in range(4))
        with self.lock:
            now = time.time()
            self.pending = {k: v for k, v in self.pending.items() if v["at"] > now - PENDING_SECONDS}
            if len(self.pending) >= 1000:
                raise SsoError("Too many people are signing in right now. Try again in a minute.")
            self.pending[state] = {"at": now, "nonce": nonce, "verifier": verifier, "browser": security.sha(browser)}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = {"client_id": c["client_id"], "response_type": "code", "redirect_uri": redirect_uri(c), "response_mode": "query",
                 "scope": "openid profile email", "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
        return doc["authorization_endpoint"] + "?" + urlencode(query), browser

    def finish(self, query: dict, browser: str | None) -> str:
        """Handle the return from Microsoft. Gives a session token."""
        with self.lock:
            started = self.pending.pop(query.get("state") or "", None)
        if not started or started["at"] < time.time() - PENDING_SECONDS or not browser or security.sha(browser) != started["browser"]:
            raise SsoError("This sign-in took too long or was started in another browser. Try again.")
        c = settings(self.store)
        if not c["enabled"]:
            raise SsoError("Single sign-on is turned off.")
        if query.get("error"):
            raise SsoError("Microsoft did not sign you in: " + str(query.get("error_description") or query["error"]).splitlines()[0][:300])
        doc = self.discover(c["tenant"])
        try:
            r = requests.post(doc["token_endpoint"], timeout=15, data={
                "grant_type": "authorization_code", "code": query.get("code") or "", "redirect_uri": redirect_uri(c),
                "client_id": c["client_id"], "client_secret": c["client_secret"], "code_verifier": started["verifier"]})
            answer = r.json()
        except (requests.RequestException, ValueError):
            raise SsoError("Microsoft's sign-in service did not answer. Try again.") from None
        if r.status_code != 200 or "id_token" not in answer:
            reason = str(answer.get("error_description") or answer.get("error") or "no reason given").splitlines()[0][:300]
            raise SsoError(f"Microsoft refused this app: {reason}")
        return self._accept(c, self._read(c, doc, answer["id_token"], started["nonce"]))

    def _read(self, c: dict, doc: dict, token: str, nonce: str) -> dict:
        try:
            keys = self.keys.setdefault(doc["jwks_uri"], jwt.PyJWKClient(doc["jwks_uri"], timeout=10))
            claims = jwt.decode(token, keys.get_signing_key_from_jwt(token).key, algorithms=["RS256"], audience=c["client_id"],
                                issuer=doc["issuer"], leeway=120, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
        except jwt.PyJWTError:
            raise SsoError("The answer from Microsoft could not be verified. Check the server's clock and the client ID.") from None
        if not secrets.compare_digest(str(claims.get("nonce") or ""), nonce):
            raise SsoError("The answer from Microsoft does not belong to this sign-in. Try again.")
        return claims

    def _accept(self, c: dict, claims: dict) -> str:
        """Find or create the account. People are matched by their permanent ID, never by name or email."""
        person = str(claims.get("oid") or claims["sub"])
        name = str(claims.get("preferred_username") or claims.get("email") or claims.get("name") or person)
        role = role_for(c, claims)
        hint = " You are in too many groups for Microsoft to list, so ask for an app role instead." if "groups" in (claims.get("_claim_names") or {}) else ""
        about = {"full_name": claims.get("name"), "email": claims.get("email") or (name if "@" in name else None)}
        return admit(self.store, "entra", person, name, role, about, f"{name} has no role in this app. Ask your administrator to assign one in Entra ID.{hint}")


def admit(store: Store, source: str, person: str, name: str, role: str | None, about: dict, no_role: str, extra: dict | None = None) -> str:
    """Let in someone another service has checked, and keep their account up to date. Gives a session token."""
    row = store.one("SELECT * FROM users WHERE source=? AND external_id=?", source, person)
    if row and row["disabled"]:
        raise SsoError("Your account in this app is turned off. Ask an admin to turn it on.")
    if role is None:
        if row:
            store.run("DELETE FROM sessions WHERE user_id=?", row["id"])
        raise SsoError(no_role)
    try:
        if row:
            uid = row["id"]
            store.run("UPDATE users SET username=?, role=? WHERE id=?", name, role, uid)
        else:
            if store.host and (full := store.host.full("users")):
                raise SsoError(f"{full} Ask an admin of your organisation.")
            uid = store.run("INSERT INTO users(username, password, created, role, source, external_id) VALUES (?,'',?,?,?,?)", name, time.time(), role, source, person)
    except sqlite3.IntegrityError:
        raise SsoError(f"Another account in this app is already called {name}. Ask an admin to rename or delete it.") from None
    for column, value in about.items():
        if value:
            store.run(f"UPDATE users SET {column}=? WHERE id=?", " ".join(str(value).split())[:120], uid)
    for column, value in (extra or {}).items():  # these can be edited here, so only fill in what is empty
        if value:
            store.run(f"UPDATE users SET {column}=? WHERE id=? AND {column}=''", " ".join(str(value).split())[:120], uid)
    return security.open_session(store, uid, SESSION_SECONDS)
