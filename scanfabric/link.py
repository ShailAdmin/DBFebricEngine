"""Customers who sign up in DB Fabric, a separate app, for this one too. The other half is dbfabric/link.py."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time

from fastapi import Request


def fabric_url(request: Request) -> str:
    """Where the customer's browser finds DB Fabric, or an empty text when the two are not linked."""
    url = os.environ.get("LINK_FABRIC_URL", "").strip().rstrip("/")
    if not url or not os.environ.get("LINK_KEY"):
        return ""
    if url.startswith(":"):  # without a domain: another port of the address this page came from
        host = request.url.hostname or ""
        return f"http://{host}{url}" if re.fullmatch(r"[A-Za-z0-9.-]+", host) else ""
    return url


def read(ticket: str) -> dict | None:
    """What DB Fabric says about a new customer. None when it did not write this, or too long ago."""
    key, (data, _, seal) = os.environ.get("LINK_KEY", ""), ticket.partition(".")
    if not key or not hmac.compare_digest(hmac.new(key.encode(), data.encode(), hashlib.sha256).hexdigest().encode(), seal.encode()):
        return None
    d = json.loads(base64.urlsafe_b64decode(data))
    return d if d.get("for") == "scan-signup" and d["until"] > time.time() else None
