"""Passwords, sessions and API keys."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

from .store import Store, data_dir

SESSION_SECONDS = 7 * 24 * 3600
N, R, P = 2**15, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, maxmem=2**26)
    return f"scrypt${N}${R}${P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), maxmem=2**26)
    return hmac.compare_digest(got.hex(), digest)


_DUMMY = hash_password(secrets.token_hex(8))  # keeps timing equal for unknown users


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Throttle:
    """Slows down password guessing."""

    def __init__(self, tries: int = 10, seconds: int = 900):
        self.tries, self.seconds = tries, seconds
        self.failures: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def blocked(self, key: str) -> bool:
        with self.lock:
            recent = [t for t in self.failures.get(key, []) if t > time.time() - self.seconds]
            self.failures[key] = recent
            if not recent:
                self.failures.pop(key)
            return len(recent) >= self.tries

    def failed(self, key: str) -> None:
        with self.lock:
            self.failures.setdefault(key, []).append(time.time())

    def clear(self, key: str) -> None:
        with self.lock:
            self.failures.pop(key, None)


def setup_code(store: Store) -> str | None:
    """The one-time code that proves the first visitor controls the server."""
    path = data_dir() / "setup-code"
    if store.one("SELECT id FROM users LIMIT 1"):
        path.unlink(missing_ok=True)
        return None
    if not path.exists():
        path.touch(mode=0o600)
        path.write_text(secrets.token_hex(4) + "\n")
    return path.read_text().strip()


def create_user(store: Store, username: str, password: str) -> int:
    return store.run("INSERT INTO users(username, password, created) VALUES (?,?,?)", username, hash_password(password), time.time())


def login(store: Store, username: str, password: str) -> str | None:
    user = store.one("SELECT * FROM users WHERE username=?", username)
    if not verify_password(password, user["password"] if user else _DUMMY) or not user:
        return None
    return open_session(store, user["id"])


def open_session(store: Store, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    store.run("DELETE FROM sessions WHERE expires < ?", time.time())
    store.run("INSERT INTO sessions(token, user_id, expires) VALUES (?,?,?)", sha(token), user_id, time.time() + SESSION_SECONDS)
    return token


def session_user(store: Store, token: str | None) -> dict | None:
    if not token:
        return None
    return store.one("SELECT u.id, u.username FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token=? AND s.expires>?", sha(token), time.time())


def new_api_key() -> tuple[str, str, str]:
    key = "dbf_" + secrets.token_urlsafe(32)
    return key, key[:10], sha(key)
