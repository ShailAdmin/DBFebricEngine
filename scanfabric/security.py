"""Passwords, sessions and roles."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

from .store import Store

SESSION = 7 * 24 * 3600
N, R, P = 2**15, 8, 1
ROLES = ("reader", "maintainer", "admin")  # each one can do everything the ones before it can


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${N}${R}${P}${salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, maxmem=2**26).hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), maxmem=2**26).hex(), digest)


_DUMMY = hash_password(secrets.token_hex(8))  # keeps the time equal for people who do not exist


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Throttle:
    """Slows down guessing."""

    def __init__(self, tries: int = 10, seconds: int = 900):
        self.tries, self.seconds, self.seen, self.lock = tries, seconds, {}, threading.Lock()

    def blocked(self, who: str) -> bool:
        with self.lock:
            recent = [t for t in self.seen.pop(who, []) if t > time.time() - self.seconds]
            if recent:
                self.seen[who] = recent
            return len(recent) >= self.tries

    def count(self, who: str) -> None:
        with self.lock:
            if len(self.seen) > 50_000:
                self.seen.clear()
            self.seen.setdefault(who, []).append(time.time())

    def clear(self, who: str) -> None:
        with self.lock:
            self.seen.pop(who, None)


def setup_code(store: Store) -> str | None:
    """The one-time code that proves the first visitor controls the server."""
    path = store.folder / "setup-code"
    if store.one("SELECT id FROM users LIMIT 1"):
        path.unlink(missing_ok=True)
        return None
    if not path.exists():
        path.touch(mode=0o600)
        path.write_text(secrets.token_hex(4) + "\n")
    return path.read_text().strip()


def temporary_password() -> str:
    letters = "abcdefghjkmnpqrstuvwxyz23456789"  # nothing that reads like something else
    return "-".join("".join(secrets.choice(letters) for _ in range(5)) for _ in range(3))


def check_login(store: Store, email: str, password: str) -> dict | None:
    user = store.one("SELECT * FROM users WHERE email=?", email)
    fine = verify_password(password, user["password"] if user else _DUMMY)
    return user if fine and user and not user["disabled"] else None


def open_session(store: Store, user_id: int) -> str:
    token, now = secrets.token_urlsafe(32), time.time()
    store.run("DELETE FROM sessions WHERE expires < ?", now)
    store.run("INSERT INTO sessions(token, user_id, expires) VALUES (?,?,?)", sha(token), user_id, now + SESSION)
    store.run("UPDATE users SET last_login=? WHERE id=?", now, user_id)
    return token


def session_user(store: Store, token: str | None) -> dict | None:
    """Who is signed in. Read on every request, so changes apply at once."""
    return store.one("SELECT u.id, u.org_id, u.email, u.name, u.role, u.operator, u.must_change FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.disabled=0",
                     sha(token), time.time()) if token else None
