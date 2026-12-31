"""Sign-in with user names and passwords from an Active Directory server on the company's own network, over LDAP."""

from __future__ import annotations

import logging
import re
import ssl

import ldap3
from ldap3.core.exceptions import LDAPCertificateError, LDAPException
from ldap3.utils.conv import escape_filter_chars

from . import security, sso
from .sso import SsoError
from .store import Store

log = logging.getLogger("dbfabric.directory")
SETTING = "directory"
DEFAULTS = {"enabled": False, "servers": "", "port": None, "security": "ldaps", "check": "system", "ca": "", "base": "", "bind_user": "", "bind_password": "",
            "reader": "", "maintainer": "", "admin": "", "fallback": ""}
PORTS = {"ldaps": 636, "starttls": 389}
PERSON = ["objectGUID", "sAMAccountName", "userPrincipalName", "displayName", "mail", "telephoneNumber", "title", "department", "memberOf", "userAccountControl"]
# What Active Directory adds to a refused sign-in. Only the first two are told to the person: they mean that the password was right.
REASONS = {"532": "Your password has expired. Change it in Windows, then sign in here.", "773": "You have to choose a new password in Windows before you can sign in here.",
           "533": "the account is disabled", "701": "the account has expired", "775": "the account is locked", "530": "sign-in is not allowed at this time", "531": "sign-in is not allowed from this computer"}


def settings(store: Store) -> dict:
    return {**DEFAULTS, **(store.setting(SETTING) or {})}


def validate(config: dict) -> dict:
    """Check settings typed in by an admin and return them tidied up."""
    c = {k: (v.strip() if isinstance(v, str) and k != "bind_password" else v) for k, v in {**DEFAULTS, **config}.items() if k in DEFAULTS}
    c["enabled"] = bool(c["enabled"])
    if c["security"] not in PORTS or c["check"] not in ("system", "ca", "none") or c["fallback"] not in ("", *security.ROLES):
        raise SsoError("Choose one of the listed options.")
    if c["port"] in ("", None):
        c["port"] = None
    elif isinstance(c["port"], bool) or not str(c["port"]).isdigit() or not 0 < int(c["port"]) < 65536:
        raise SsoError("The port has to be a number from 1 to 65535.")
    else:
        c["port"] = int(c["port"])
    if not c["enabled"]:
        return c
    hosts = _hosts(c)
    if not hosts or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-]*|[0-9A-Fa-f:]+", h) for h in hosts):
        raise SsoError("Enter the name of your domain controller, such as dc1.corp.example.com. Separate several with commas.")
    if not c["bind_user"] or not c["bind_password"]:
        raise SsoError("Enter the user name and password of an account that may read the directory.")
    if c["check"] == "ca":
        try:
            ssl.create_default_context(cadata=c["ca"] or "-")
        except (ssl.SSLError, ValueError):
            raise SsoError("Paste the certificate of the authority as text that starts with -----BEGIN CERTIFICATE-----.") from None
    if not any(c[r] for r in security.ROLES) and not c["fallback"]:
        raise SsoError("Enter at least one group, or choose a role for everyone else. Otherwise nobody could sign in.")
    return c


def _hosts(c: dict) -> list[str]:
    return [h for h in re.split(r"[\s,;]+", c["servers"]) if h]


def _groups(c: dict, role: str) -> list[str]:
    """Group names are separated by commas or lines. A distinguished name holds commas itself, so those need a line each."""
    out = []
    for line in c[role].splitlines():
        out += [line.strip()] if re.match(r"\s*\w+=", line) else [g.strip() for g in line.split(",")]
    return [g for g in out if g]


def _connect(c: dict, host: str, user: str, password: str) -> ldap3.Connection:
    """An encrypted connection that has not signed in yet."""
    tls = ldap3.Tls(validate=ssl.CERT_NONE if c["check"] == "none" else ssl.CERT_REQUIRED, ca_certs_data=c["ca"] if c["check"] == "ca" else None,
                    version=ssl.PROTOCOL_TLS_CLIENT)  # without the strict rules of newer Python versions, which many company certificates break
    server = ldap3.Server(host, port=c["port"] or PORTS[c["security"]], use_ssl=c["security"] == "ldaps", tls=tls, get_info=ldap3.NONE, connect_timeout=5)
    conn = ldap3.Connection(server, user, password, auto_referrals=False, receive_timeout=10, read_only=True)
    conn.open()
    if c["security"] == "starttls" and not conn.start_tls():
        raise SsoError(f"{host} refused to encrypt the connection.")
    return conn


class Directory:
    """One visit to the directory, signed in as the account that may read it."""

    def __init__(self, c: dict):
        self.c, problem = c, "Enter the name of your domain controller."
        for host in _hosts(c):
            try:
                self.conn = _connect(c, host, c["bind_user"], c["bind_password"])
                if self.conn.bind():
                    self.host = host
                    break
                self.conn.unbind()
                raise SsoError(f"{host} refused the account that reads the directory. Check its user name and password.")
            except (LDAPException, OSError) as exc:
                text = str(exc)
                log.info("directory server %s: %s", host, text)
                problem = (f"The certificate of {host} could not be verified. Paste the certificate of the authority that signed it, and use the name that is in the certificate."
                           if isinstance(exc, LDAPCertificateError) or "CERTIFICATE" in text.upper() else f"{host} did not answer on port {c['port'] or PORTS[c['security']]}.")
        else:
            raise SsoError(problem)

    def __enter__(self) -> Directory:
        try:
            self.base = self.c["base"] or self._default_base()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        try:
            self.conn.unbind()
        except (LDAPException, OSError):
            pass

    def _search(self, base: str, clause: str, attributes: list[str], scope: str = ldap3.SUBTREE, limit: int = 2) -> list[dict]:
        self.conn.search(base, clause, scope, attributes=attributes, size_limit=limit, time_limit=10)
        return [e for e in self.conn.response or [] if e.get("type") == "searchResEntry"]

    def _default_base(self) -> str:
        found = self._search("", "(objectClass=*)", ["defaultNamingContext"], ldap3.BASE)
        value = _one(found[0], "defaultNamingContext") if found else ""
        if not value:
            raise SsoError("The server does not say where its users are. Enter the search base, such as DC=corp,DC=example,DC=com.")
        return value

    def person(self, name: str) -> dict | None:
        plain = name.rpartition("\\")[2].strip()  # CORP\asha
        if not plain:
            return None
        safe = escape_filter_chars(plain)
        found = self._search(self.base, f"(&(objectClass=user)(!(objectClass=computer))(|(sAMAccountName={safe})(userPrincipalName={safe})))", PERSON)
        if len(found) > 1:
            raise SsoError(f"More than one account in the directory is called {plain}. Sign in with your full name, such as {plain}@example.com.")
        return found[0] if found else None

    def group(self, name: str) -> str | None:
        """The distinguished name of a group."""
        if re.match(r"\w+=", name):
            found = self._search(name, "(objectClass=group)", ["cn"], ldap3.BASE)
        else:
            safe = escape_filter_chars(name)
            found = self._search(self.base, f"(&(objectClass=group)(|(sAMAccountName={safe})(cn={safe})))", ["cn"])
        if len(found) > 1:
            raise SsoError(f"More than one group is called {name}. Enter its distinguished name instead.")
        return found[0]["dn"] if found else None

    def groups_of(self, person: dict) -> set[str]:
        """Every group someone is in, also through other groups."""
        seen: dict[str, None] = {}
        todo = _all(person, "memberOf")
        while todo and len(seen) < 2000:
            dn = todo.pop()
            if dn.lower() in seen:
                continue
            seen[dn.lower()] = None
            for g in self._search(dn, "(objectClass=group)", ["memberOf"], ldap3.BASE):
                todo += _all(g, "memberOf")
        return set(seen)

    def role(self, person: dict) -> str | None:
        """The highest role that one of the groups gives."""
        held = self.groups_of(person)
        for role in reversed(security.ROLES):
            for name in _groups(self.c, role):
                dn = self.group(name)
                if dn and dn.lower() in held:
                    return role
        return self.c["fallback"] or None


def _all(entry: dict, name: str) -> list[str]:
    wanted = next((v for k, v in entry["raw_attributes"].items() if k.lower() == name.lower()), [])
    return [v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in wanted or []]


def _one(entry: dict, name: str) -> str:
    return next(iter(_all(entry, name)), "")


def _guid(entry: dict) -> str:
    raw = next((v[0] for k, v in entry["raw_attributes"].items() if k.lower() == "objectguid" and v), None)
    if not raw:
        raise SsoError("The directory does not show the permanent ID of this account. Let the reading account see objectGUID.")
    return raw.hex() if isinstance(raw, bytes) else str(raw)


def sign_in(store: Store, name: str, password: str) -> str | None:
    """Check a password with the directory. Gives a session token, or None when the name or the password is wrong."""
    c = settings(store)
    if not c["enabled"] or not name.strip() or not password:  # a directory accepts an empty password as an anonymous visit
        return None
    try:
        with Directory(c) as d:
            person = d.person(name)
            if person is None:
                return None
            theirs = _connect(c, d.host, person["dn"], password)
            try:
                if not theirs.bind():
                    code = re.search(r"data ([0-9a-f]{3,4})", str((theirs.result or {}).get("message") or ""))
                    reason = REASONS.get(code.group(1)) if code else None
                    if code and code.group(1) in ("532", "773"):
                        raise SsoError(reason)
                    if reason:
                        log.info("the directory refused %s: %s", name, reason)
                    return None
            finally:
                theirs.unbind()
            if int(_one(person, "userAccountControl") or 0) & 2:
                return None
            role = d.role(person)
            full = _one(person, "userPrincipalName") or _one(person, "sAMAccountName")
            about = {"full_name": _one(person, "displayName"), "email": _one(person, "mail")}
            extra = {"phone": _one(person, "telephoneNumber"), "job_title": _one(person, "title"), "department": _one(person, "department")}
            return sso.admit(store, "ldap", _guid(person), full, role, about, f"{full} has no role in this app. Ask your administrator to add you to one of its groups.", extra)
    except (LDAPException, OSError) as exc:
        log.warning("the directory stopped answering: %s", exc)
        raise SsoError("The directory server stopped answering. Try again.") from None


def test(c: dict, name: str = "") -> dict:
    """Try the settings, for the admin who enters them."""
    try:
        with Directory(c) as d:
            missing = [g for r in security.ROLES for g in _groups(c, r) if not d.group(g)]
            out: dict = {"server": d.host, "base": d.base, "missing": missing}
            if not d._search(d.base, "(objectClass=*)", ["objectClass"], ldap3.BASE, 1):
                raise SsoError(f"The search base {d.base} does not exist, or the reading account may not see it.")
            if name.strip():
                person = d.person(name)
                out["person"] = {"found": False} if person is None else {
                    "found": True, "name": _one(person, "displayName") or _one(person, "sAMAccountName"), "role": d.role(person), "disabled": bool(int(_one(person, "userAccountControl") or 0) & 2)}
            return out
    except (LDAPException, OSError) as exc:
        log.info("directory test: %s", exc)
        raise SsoError(f"The directory server stopped answering: {exc}") from None
