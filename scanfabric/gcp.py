"""Google Cloud: every project that a service account with viewer roles can see."""

from __future__ import annotations

import json
import re
import time

import jwt

from .providers import kept
from .rest import Failed, Problem, RestPlace, Tokens, send

FIELDS = ("whole", "project", "leave_out", "email", "home")
SECRETS = ("key",)
SCOPE = "https://www.googleapis.com/auth/cloud-platform.read-only"
PROJECT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


def clean(c: dict, secrets: dict, own: bool) -> tuple[dict, dict]:
    try:
        key = json.loads(secrets.get("key") or "")
        email, private, home = key["client_email"], key["private_key"], key["project_id"]
        assert key["type"] == "service_account" and all(isinstance(x, str) for x in (email, private, home))
    except (ValueError, KeyError, TypeError, AssertionError):
        raise Problem("Paste the whole content of the JSON key file of the service account.") from None
    project = str(c.get("project") or "").strip()
    if not c.get("whole") and not PROJECT.fullmatch(project):
        raise Problem("Enter the project ID, or choose to scan all projects. The ID can differ from the project's name.")
    leave = [x for x in re.split(r"[\s,;]+", str(c.get("leave_out") or "")) if x]
    # Only these parts of the key are used. The addresses in the file are not, so it cannot send us anywhere else.
    return {"whole": bool(c.get("whole")), "project": project, "leave_out": ", ".join(leave), "email": email, "home": home}, {"key": json.dumps({"type": "service_account", "project_id": home, "client_email": email, "private_key": private, "private_key_id": str(key.get("private_key_id") or "")})}


def tokens(secrets: dict) -> Tokens:
    key = json.loads(secrets["key"])

    def ask(scope: str) -> tuple[str, float]:
        now = int(time.time())
        try:
            signed = jwt.encode({"iss": key["client_email"], "scope": scope, "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}, key["private_key"], "RS256", {"kid": key["private_key_id"]})
        except (ValueError, TypeError, jwt.PyJWTError):
            raise Problem("The private key in the file cannot be read.") from None
        r = send("POST", "https://oauth2.googleapis.com/token", data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": signed})
        got = r.json() if "json" in r.headers.get("Content-Type", "") else {}
        if r.status_code != 200:
            raise Problem(f"Google did not accept the key: {str(got.get('error_description') or got.get('error') or r.status_code)[:250]}")
        return got["access_token"], float(got.get("expires_in", 3600))
    return Tokens(ask)


class GcpPlace(RestPlace):
    number = ""  # Google names projects by number in some errors

    def scope(self, url: str) -> str:
        return SCOPE

    def wrong(self, r) -> Failed:
        try:
            e = r.json().get("error") or {}
        except ValueError:
            e = {}
        info = next((d for d in e.get("details") or [] if d.get("reason")), {})
        if info.get("reason") == "SERVICE_DISABLED" or "has not been used in project" in str(e.get("message")):
            meta = info.get("metadata") or {}
            service, asked = meta.get("service", "the API"), meta.get("consumer", "").removeprefix("projects/")
            if asked and asked not in (self.number, self.account):
                return Failed("TurnOn", f"Turn on {service} in the project of the service account.")
            return Failed("NotOffered", f"{service} is not used in this project.")
        if r.status_code in (401, 403):
            return Failed(str(r.status_code), f"The service account may not read this: {str(e.get('message') or r.reason)[:250]}", True)
        return Failed(str(r.status_code), str(e.get("message") or r.reason)[:300])

    def list(self, url: str, key: str) -> list[dict]:
        def following(got: dict, first: str) -> str | None:
            token = got.get("nextPageToken")
            return f"{first}{'&' if '?' in first else '?'}pageToken={token}" if token else None
        return self.pages(url, key, following)

    def compute(self, kind: str) -> list[dict]:
        """Compute Engine resources in every zone and region."""
        base = f"https://compute.googleapis.com/compute/v1/projects/{self.account}/aggregated/{kind}"

        def go():
            out, at = [], base
            while at:
                got = self.ask(at)
                out += [x for part in (got.get("items") or {}).values() for x in part.get(kind) or []]
                at = f"{base}?pageToken={got['nextPageToken']}" if got.get("nextPageToken") else None
            return out
        return self.once(("aggregated", kind), go)

    def policy(self) -> dict:
        if self.account.startswith("organizations/"):
            return self.ask(f"https://cloudresourcemanager.googleapis.com/v3/{self.account}:getIamPolicy", "POST", {})
        return self.ask(f"https://cloudresourcemanager.googleapis.com/v1/projects/{self.account}:getIamPolicy", "POST", {})


def _projects(config: dict, t: Tokens) -> list[tuple[str, str, str]]:
    root = GcpPlace(t, "", "", "global", ())
    try:
        found = root.list("https://cloudresourcemanager.googleapis.com/v1/projects?pageSize=500", "projects")
    except Failed as exc:
        raise Problem(f"Google refused: {exc}") from None
    # Projects that start with sys- belong to Apps Script. Google makes and runs them, and an organisation can have thousands.
    out = [(p["projectId"], p.get("name") or p["projectId"], str(p["projectNumber"])) for p in found if p.get("lifecycleState") == "ACTIVE" and (not p["projectId"].startswith("sys-") if config["whole"] else p["projectId"] == config["project"])]
    if not out:
        raise Problem("The service account cannot see " + ("any project" if config["whole"] else "this project") + ". Give it the roles Viewer and Security Reviewer on the project or on the organisation.")
    return sorted(out, key=lambda p: p[1].lower())


def _organisations(config: dict, t: Tokens) -> list[tuple[str, str]]:
    """The organisations themselves. They have settings of their own, which hold for all projects."""
    if not config["whole"]:
        return []
    try:
        found = GcpPlace(t, "", "", "global", ()).list("https://cloudresourcemanager.googleapis.com/v3/organizations:search", "organizations")
    except Failed:
        return []
    return [(o["name"], o.get("displayName") or o["name"]) for o in found if o.get("state") == "ACTIVE"]


def _look(config: dict, t: Tokens) -> tuple[list[dict], list[dict]]:
    every = [{"id": i, "name": n, "number": number} for i, n, number in _projects(config, t)]
    accounts, out = kept(every, config) if config["whole"] else (every, [])
    if not accounts:
        raise Problem("Every project is left out. Choose at least one.")
    return accounts, out


def test(config: dict, secrets: dict, external_id: str, own: bool) -> dict:
    t = tokens(secrets)
    accounts, out = _look(config, t)
    return {"accounts": accounts, "unreachable": [], "left_out": out, "organisations": [n for _, n in _organisations(config, t)]}


def places(config: dict, secrets: dict, external_id: str, own: bool, limit: int | None = None):
    t = tokens(secrets)
    found = [(a["id"], a["name"], a["number"]) for a in _look(config, t)[0]]
    if limit is not None and len(found) > limit:
        raise Problem(f"The service account sees {len(found)} projects, and your plan has room for {limit}. Leave some out, or choose a larger plan.")

    def one(i: str, n: str, number: str):
        p = GcpPlace(t, i, n, "global", ("account",))
        p.number = number
        return [p]
    return [(i, n, lambda i=i, n=n: [GcpPlace(t, i, n, "global", ("organization",))]) for i, n in _organisations(config, t)] + [(i, n, lambda i=i, n=n, number=number: one(i, n, number)) for i, n, number in found]
