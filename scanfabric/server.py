"""Linux servers, in a data centre or anywhere else. A script on the server looks at it and sends a report, so nothing
has to be opened in a firewall and no password leaves the server."""

from __future__ import annotations

import hashlib
import re

from .providers import Place, Problem

FIELDS: tuple = ()
SECRETS: tuple = ()
MOST = 1_000_000  # bytes in a report


def clean(c: dict, secrets: dict, own: bool) -> tuple[dict, dict]:
    raise Problem("Servers add themselves when you run the script on them.")


def test(*_: object) -> dict:
    raise Problem("Servers report by themselves.")


places = test


class ServerPlace(Place):
    def __init__(self, parts: dict[str, list[str]], account: str, name: str):
        super().__init__(account, name, "server", ("account",))
        self.parts = parts

    def lines(self, name: str) -> list[str] | None:
        """The lines of one part of the report. None when the server could not say."""
        return self.parts.get(name)

    def pairs(self, name: str, by: str) -> dict[str, str]:
        return {k.strip().lower(): v.strip().strip('"') for k, sep, v in (x.partition(by) for x in self.parts.get(name) or []) if sep}


def read(text: str) -> ServerPlace:
    parts: dict[str, list[str]] = {}
    now: list[str] = []
    for line in text.replace("\r", "").split("\n"):
        line = "".join(c for c in line if c.isprintable())[:2000]
        if m := re.fullmatch(r"=== ([a-z0-9-]{1,20})", line):
            now = parts.setdefault(m[1], [])
        elif line.strip():
            now.append(line)
    machine, host = "".join(parts.get("machine") or [])[:64], "".join(parts.get("host") or [])[:200]
    if parts.get("version") != ["1"] or "end" not in parts or not re.fullmatch(r"[0-9a-f]{32}", machine) or not host:
        raise Problem("The report is not complete. Get the script again from the Platforms page.")
    return ServerPlace(parts, hashlib.sha256(b"scan fabric " + machine.encode()).hexdigest()[:16], host)


def about(p: ServerPlace) -> dict:
    os = p.pairs("os", "=")
    return {"system": os.get("pretty_name", "Linux")[:100], "kernel": (p.lines("kernel") or [""])[0][:100]}
