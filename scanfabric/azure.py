"""Microsoft Azure: every subscription that an app registration with the Reader role can see."""

from __future__ import annotations

import re

from .providers import kept
from .rest import Failed, Problem, RestPlace, Tokens, send

FIELDS = ("tenant", "client_id", "whole", "subscription", "leave_out")
SECRETS = ("client_secret",)
ARM, GRAPH = "https://management.azure.com", "https://graph.microsoft.com/v1.0"
GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def clean(c: dict, secrets: dict, own: bool) -> tuple[dict, dict]:
    out = {k: str(c.get(k) or "").strip().lower() for k in ("tenant", "client_id", "subscription", "leave_out")}
    if not GUID.fullmatch(out["tenant"]) or not GUID.fullmatch(out["client_id"]):
        raise Problem("The directory (tenant) ID and the application (client) ID look like 1b2c3d4e-0000-0000-0000-123456789abc. Both are on the overview page of the app registration.")
    out["whole"] = bool(c.get("whole"))
    if not out["whole"] and not GUID.fullmatch(out["subscription"]):
        raise Problem("Enter the subscription ID, or choose to scan all subscriptions.")
    leave = [x for x in re.split(r"[\s,;]+", out["leave_out"]) if x]
    if any(not GUID.fullmatch(x) for x in leave):
        raise Problem("The subscriptions to leave out have to be subscription IDs.")
    if not str(secrets.get("client_secret") or "").strip():
        raise Problem("Enter the client secret. Azure calls it the value of the secret, not its ID.")
    return out | {"leave_out": ", ".join(leave)}, {"client_secret": secrets["client_secret"].strip()}


def tokens(config: dict, secrets: dict) -> Tokens:
    def ask(scope: str) -> tuple[str, float]:
        r = send("POST", f"https://login.microsoftonline.com/{config['tenant']}/oauth2/v2.0/token",
                 data={"grant_type": "client_credentials", "client_id": config["client_id"], "client_secret": secrets["client_secret"], "scope": scope})
        got = r.json() if "json" in r.headers.get("Content-Type", "") else {}
        if r.status_code != 200:
            text = str(got.get("error_description") or r.status_code).split("\r\n")[0].split(" Trace ID")[0]
            raise Problem(f"Microsoft did not accept the sign-in: {text[:250]}")
        return got["access_token"], float(got["expires_in"])
    return Tokens(ask)


class AzurePlace(RestPlace):
    def scope(self, url: str) -> str:
        return ("https://graph.microsoft.com" if url.startswith(GRAPH) else ARM) + "/.default"

    def wrong(self, r) -> Failed:
        try:
            e = r.json().get("error") or {}
        except ValueError:
            e = {}
        code, text = str(e.get("code") or r.status_code), str(e.get("message") or r.reason)
        if code in ("MissingSubscriptionRegistration", "SubscriptionNotRegistered", "InvalidResourceNamespace"):
            return Failed("NotOffered", text)  # the service was never used in this subscription
        if r.status_code in (401, 403):
            graph = r.url.startswith(GRAPH)
            return Failed(code, "The app registration needs the Microsoft Graph permissions Directory.Read.All and Policy.Read.All, with admin consent." if graph else "The app registration needs the Reader role on this subscription.", True)
        return Failed(code, text[:300])

    def list(self, path: str, version: str, more: str = "") -> list[dict]:
        """All resources of a kind in the subscription."""
        return self.pages(f"{ARM}/subscriptions/{self.account}/providers/{path}?api-version={version}{more}", "value", lambda got, _: got.get("nextLink"))

    def under(self, rid: str, path: str, version: str) -> dict:
        return self.ask(f"{ARM}{rid}/{path}?api-version={version}")

    def under_all(self, rid: str, path: str, version: str) -> list[dict]:
        return self.pages(f"{ARM}{rid}/{path}?api-version={version}", "value", lambda got, _: got.get("nextLink"))

    def graph(self, path: str) -> dict:
        return self.ask(f"{GRAPH}/{path}")

    def graph_all(self, path: str) -> list[dict]:
        return self.pages(f"{GRAPH}/{path}", "value", lambda got, _: got.get("@odata.nextLink"))


def _subscriptions(config: dict, t: Tokens) -> list[tuple[str, str]]:
    root = AzurePlace(t, "", "", "global", ())
    try:
        found = [(s["subscriptionId"], s["displayName"]) for s in root.pages(f"{ARM}/subscriptions?api-version=2022-12-01", "value", lambda got, _: got.get("nextLink")) if s.get("state") in ("Enabled", "Warned", "PastDue")]
    except Failed as exc:
        raise Problem(f"Azure refused: {exc}") from None
    found = [s for s in found if config["whole"] or s[0] == config["subscription"]]
    if not found:
        raise Problem("The app registration cannot see " + ("any subscription" if config["whole"] else "this subscription") + ". Give it the Reader role on the subscription or on a management group. That can take a few minutes to work.")
    return sorted(found, key=lambda s: s[1].lower())


def test(config: dict, secrets: dict, external_id: str, own: bool) -> dict:
    every = [{"id": i, "name": n} for i, n in _subscriptions(config, tokens(config, secrets))]
    accounts, out = kept(every, config) if config["whole"] else (every, [])
    if not accounts:
        raise Problem("Every subscription is left out. Choose at least one.")
    return {"accounts": accounts, "unreachable": [], "left_out": out}


def places(config: dict, secrets: dict, external_id: str, own: bool, limit: int | None = None):
    t = tokens(config, secrets)
    found = [(a["id"], a["name"]) for a in test(config, secrets, external_id, own)["accounts"]]
    if limit is not None and len(found) > limit:
        raise Problem(f"The app registration sees {len(found)} subscriptions, and your plan has room for {limit}. Leave some out, or choose a larger plan.")
    return [(i, n, lambda i=i, n=n: [AzurePlace(t, i, n, "global", ("account", "organization") if i == found[0][0] else ("account",))]) for i, n in found]
