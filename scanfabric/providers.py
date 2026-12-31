"""What every platform has in common. Each one is a module with FIELDS, clean(), test() and places()."""

from __future__ import annotations

import threading
from typing import Any, Callable


class Problem(Exception):
    """Something the person has to put right. The text is shown to them."""


class Failed(Exception):
    """One question to a platform was refused or not answered."""

    def __init__(self, code: str, message: str, denied: bool = False):
        super().__init__(message)
        self.code, self.denied = code, denied


class Place:
    """One account, or one region of it, as the checks see it. Every answer is asked for once and kept for the scan."""
    Failed = Failed

    def __init__(self, account: str, name: str, region: str, scopes: tuple[str, ...]):
        self.account, self.account_name, self.region, self.scopes = account, name, region, scopes
        self._kept: dict[Any, tuple[bool, Any]] = {}
        self._lock = threading.RLock()

    def once(self, key: Any, ask: Callable[[], Any]) -> Any:
        with self._lock:
            if key not in self._kept:
                try:
                    self._kept[key] = True, ask()
                except Failed as exc:
                    self._kept[key] = False, exc
            fine, got = self._kept[key]
        if fine:
            return got
        raise got

    def close(self) -> None:
        """Forget the answers, which can be large."""
        with self._lock:
            self._kept.clear()


def kept(every: list[dict], config: dict, unit: str) -> tuple[list[dict], list[dict]]:
    """(accounts to scan, accounts to leave out). There is always one to scan, because a scan of nothing looks like a good one."""
    leave = set(filter(None, config["leave_out"].split(", ")))
    stay, out = [a for a in every if a["id"] not in leave], [a for a in every if a["id"] in leave]
    if every and not stay:
        names = ", ".join(a["name"] if a["name"] == a["id"] else f"{a['name']} ({a['id']})" for a in out[:5])
        what = f"The only {unit}, {names}, is" if len(out) == 1 else f"All {len(out)} {unit}s are"
        raise Problem(f"{what} in the field \u201c{unit.capitalize()}s to leave out\u201d, so there is nothing to scan. Empty that field{', or keep only the ones you do not want to scan' if len(out) > 1 else ''}.")
    return stay, out


def module(kind: str):
    from . import aws, azure, gcp, server, web
    return {"aws": aws, "azure": azure, "gcp": gcp, "server": server, "web": web}[kind]


KINDS = ("aws", "azure", "gcp", "server", "web")
LABELS = {"aws": "Amazon Web Services", "azure": "Microsoft Azure", "gcp": "Google Cloud", "server": "Servers", "web": "Web applications"}
# Which limit of the plan each platform counts against.
LIMIT = {"aws": "accounts", "azure": "accounts", "gcp": "accounts", "server": "servers", "web": "apps"}
