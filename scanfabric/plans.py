"""Plans, limits and the settings of the service."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .providers import LIMIT, Problem
from .store import Store

DAY = 86400
GRACE = 7  # days a customer can go on after the plan ended
OWN = "own"  # the company that runs the service. No limits
WORDS = {"accounts": "cloud accounts", "servers": "servers", "apps": "web applications", "users": "users"}
SETTINGS = {"public_url": "", "signup": "closed", "show_cis": False, "fixes": False, "preview": "aws, azure, gcp", "contact": "", "terms": "", "privacy": "", "smtp_host": "", "smtp_port": 587, "smtp_user": "", "smtp_password": "", "smtp_from": ""}


def settings(store: Store) -> dict:
    return {**SETTINGS, **(store.setting("service") or {})}


def plans(store: Store) -> list[dict]:
    saved = store.setting("plans")
    return saved["plans"] if saved else json.loads((Path(__file__).parent / "plans.json").read_text())


def plan(store: Store, name: str) -> dict:
    if name == OWN:
        return {"id": OWN, "name": "Own company", "limits": {**dict.fromkeys(WORDS), "daily": True}}
    every = plans(store)
    return next((p for p in every if p["id"] == name), every[0])


def limits(store: Store, org: dict) -> dict:
    return {**plan(store, org["plan"])["limits"], **json.loads(org["extra"])}


def state(org: dict, now: float | None = None) -> str:
    """active, late (ended, still working), stopped (ended for too long), waiting (not approved yet) or closed."""
    if org["state"] != "active" or org["until"] is None:
        return org["state"]
    now = now or time.time()
    return "active" if now < org["until"] else "late" if now < org["until"] + GRACE * DAY else "stopped"


def used(store: Store, org: int, but: int | None = None) -> dict:
    out = dict.fromkeys(WORDS, 0)
    for r in store.all("SELECT kind, sum(size) AS n FROM targets WHERE org_id=? AND id<>? GROUP BY kind", org, but or 0):
        out[LIMIT[r["kind"]]] += r["n"]
    out["users"] = store.one("SELECT count(*) AS n FROM users WHERE org_id=? AND disabled=0", org)["n"]
    return out


def room(store: Store, org: dict, what: str, but: int | None = None) -> int | None:
    """How many more fit in. None when there is no limit."""
    most = limits(store, org).get(what)
    return None if most is None else max(0, most - used(store, org["id"], but)[what])


def need_room(store: Store, org: dict, what: str, size: int = 1, but: int | None = None) -> None:
    left = room(store, org, what, but)
    if left is not None and size > left:
        most = limits(store, org)[what]
        raise Problem(f"Your plan covers {most} {WORDS[what] if most != 1 else WORDS[what].removesuffix('s')}, and there is room for {left} more. An admin can ask for a larger plan under Plan.")


def need_active(org: dict) -> None:
    s = state(org)
    if s in ("active", "late"):
        return
    raise Problem({"waiting": "Your organisation has not been approved yet.", "stopped": "Your plan has ended, so scans are paused. Nothing was deleted. An admin can ask for a plan under Plan."}.get(s, "This organisation is closed."))
