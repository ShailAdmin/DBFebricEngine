"""The numbers behind the charts on the first page."""

from __future__ import annotations

import time
from datetime import datetime, timezone

from . import alerts, protection, savings, standards
from .checks import SEVERITIES
from .engine import narrowed, summary

DAYS, WEEKS = 90, 12


def trend(store, org: int, target: int | None = None, now: float | None = None) -> dict:
    """What was open at the end of each day, and what came and went in each week. Accepting a finding closes it."""
    now = now or time.time()
    where, args = narrowed(org, target)
    first = store.one(f"SELECT min(finished) AS at FROM scans WHERE org_id=? AND status='done'{' AND target_id=?' if target else ''}", org, *([target] if target else []))["at"]
    if not first:
        return {"days": [], "weeks": []}
    today = int(now // 86400)
    start = max(today - DAYS + 1, int(first // 86400))
    shut = "CASE WHEN state='fixed' THEN fixed WHEN accepted IS NOT NULL AND (accepted_until IS NULL OR accepted_until>=:now) THEN accepted END"
    with store.lock:
        came = [tuple(r) for r in store.db.execute(f"SELECT severity, CAST(first_seen/86400 AS INTEGER) AS day, count(*) FROM findings WHERE {where} GROUP BY severity, day", args)]
        went = [tuple(r) for r in store.db.execute(f"SELECT severity, CAST({shut} / 86400 AS INTEGER) AS day, count(*) FROM findings WHERE {where} AND {shut} IS NOT NULL GROUP BY severity, day", args)]
    days = []
    for d in range(start, today + 1):
        n = [0] * len(SEVERITIES)
        for rows, sign in ((came, 1), (went, -1)):
            for level, day, count in rows:
                if day <= d:
                    n[level] += sign * count
        days.append({"at": d * 86400, **{s: max(0, n[i]) for i, s in enumerate(SEVERITIES)}})
    monday = today - datetime.fromtimestamp(today * 86400, timezone.utc).weekday()
    since = int(first // 86400)
    weeks = []
    for w in range(WEEKS - 1, -1, -1):
        a = monday - 7 * w
        if a + 7 > since:
            # The first scan finds everything at once, which would hide every other week.
            weeks.append({"at": a * 86400, "new": sum(c for _, d, c in came if a <= d < a + 7 and d > since), "closed": sum(c for _, d, c in went if a <= d < a + 7)})
    return {"days": days, "weeks": weeks}


def more(store, org: int, target: int | None) -> dict:
    found = alerts.services(store, org, target)
    guard = protection.review(store, org, target)
    groups = {g: [0, 0] for g in guard["groups"]}
    for m in guard["measures"]:
        if m["state"] in ("on", "accepted", "part", "off"):
            groups[m["group"]][0] += m["state"] in ("on", "accepted")
            groups[m["group"]][1] += 1
    platforms = []
    if not target:
        for t in store.all("SELECT id, name, kind FROM targets WHERE org_id=? ORDER BY name", org):
            s = summary(store, org, t["id"])
            if s["score"] is not None:
                platforms.append({"id": t["id"], "name": t["name"], "kind": t["kind"], "score": s["score"], "levels": s["levels"]})
    return {"trend": trend(store, org, target), "standards": [{k: s[k] for k in ("id", "name", "score", "fine", "open")} for s in standards.review(store, org, target) if s["score"] is not None],
            "services": [{k: s[k] for k in ("service", "provider", "on", "off", "error", "levels")} for s in found], "protection": {"on": guard["on"], "all": guard["all"], "free": guard["free"], "blind": len(guard["blind"]),
            "groups": [{"group": g, "on": n[0], "all": n[1]} for g, n in groups.items() if n[1]]}, "platforms": sorted(platforms, key=lambda p: p["score"]), "saving": savings.total(savings.rows(store, org, target))}
