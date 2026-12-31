"""Who the people using the app are, and what each of them has done in it."""

from __future__ import annotations

import re

from . import notify
from .store import Store

FIELDS = {"full_name": "Full name", "email": "Email", "phone": "Phone number", "job_title": "Job title", "department": "Department", "employee_id": "Employee ID"}
MANAGED = ("full_name", "email")  # Entra ID and Active Directory send these at each sign-in
PHONE = re.compile(r"^\+?[\d ()./-]{4,30}$")


def clean(given: dict) -> dict[str, str]:
    """Tidy up what was typed. Every detail is optional."""
    out = {}
    for name, label in FIELDS.items():
        if name not in given:
            continue
        value = " ".join(str(given[name] or "").split())
        if len(value) > 120:
            raise ValueError(f"{label} can have at most 120 characters.")
        if name == "email" and value:
            try:
                value = notify.address(value, label)
            except notify.EmailError as exc:
                raise ValueError(str(exc)) from None
        if name == "phone" and value and (not PHONE.match(value) or sum(c.isdigit() for c in value) < 4):
            raise ValueError("The phone number can only have digits, spaces and + ( ) - . /")
        out[name] = value
    return out


def save(store: Store, user: dict, given: dict) -> list[str]:
    """Store the details that changed and return their names."""
    new = clean(given)
    changed = [k for k, v in new.items() if v != user[k]]
    if user["source"] != "local" and any(k in MANAGED for k in changed):
        raise ValueError(f"The name and email of this person come from {'Microsoft Entra ID' if user['source'] == 'entra' else 'Active Directory'}. Change them there.")
    if changed:
        store.run(f"UPDATE users SET {', '.join(f'{k}=?' for k in changed)} WHERE id=?", *(new[k] for k in changed), user["id"])
    return [FIELDS[k] for k in changed]


def show(store: Store, uid: int) -> dict:
    """The person and their work. Holds no secrets and no rows of data."""
    person = store.one(f"SELECT id, username, role, source, disabled, must_change, created, last_login, {', '.join(FIELDS)} FROM users WHERE id=?", uid)
    migrations = store.all(
        "SELECT m.id, m.name, s.name AS source, t.name AS target, m.created, m.created_by IS ? AS made, count(r.id) AS runs, max(r.created) AS last_run, "
        "(SELECT status FROM runs x WHERE x.migration_id=m.id AND x.actor_id=? ORDER BY x.id DESC LIMIT 1) AS status, "
        "coalesce((SELECT sum(json_extract(j.value, '$.written')) FROM runs y, json_each(y.tables) j WHERE y.migration_id=m.id AND y.actor_id=?), 0) AS rows "
        "FROM migrations m JOIN connections s ON s.id=m.source_id JOIN connections t ON t.id=m.target_id LEFT JOIN runs r ON r.migration_id=m.id AND r.actor_id=? "
        "GROUP BY m.id HAVING made OR runs ORDER BY max(m.created, coalesce(max(r.created), 0)) DESC", uid, uid, uid, uid)
    return {
        "person": person, "migrations": migrations,
        "endpoints": store.all("SELECT e.id, e.name, e.method, e.path, e.enabled, e.created, c.name AS connection FROM endpoints e JOIN connections c ON c.id=e.connection_id "
                               "WHERE e.created_by=? ORDER BY e.created DESC", uid),
        "connections": store.all("SELECT id, name, engine, created FROM connections WHERE created_by=? ORDER BY created DESC", uid),
        "keys": store.all("SELECT id, name, prefix, created, last_used, expires FROM api_keys WHERE created_by=? ORDER BY created DESC", uid),
        # A name can be used again after an account is deleted, so older lines are someone else's.
        "activity": store.all("SELECT id, at, action, target, detail, client FROM audit WHERE actor=? AND at>=? ORDER BY id DESC LIMIT 20", person["username"], person["created"] - 1),
    }
