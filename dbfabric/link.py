"""Signing up for Compliance and Security, a separate app, together with DB Fabric.

This service may not connect to its own server (see network.py), so the two apps never talk to each other. The
customer's browser carries a ticket from here to there instead: who signed up and whether the email address was
confirmed, signed with a key that only the two apps know. deploy/link.sh writes the key and the addresses.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time

from fastapi import Request

HOUR = 3600


def scan_url(request: Request) -> str:
    """Where the customer's browser finds the other app, or an empty text when the two are not linked."""
    url = os.environ.get("LINK_SCAN_URL", "").strip().rstrip("/")
    if not url or not os.environ.get("LINK_KEY"):
        return ""
    if url.startswith(":"):  # without a domain: another port of the address this page came from
        host = request.url.hostname or ""
        return f"http://{host}{url}" if re.fullmatch(r"[A-Za-z0-9.-]+", host) else ""
    return url


def ticket(company: str, name: str, email: str, plan: str, confirmed: bool) -> str:
    body = json.dumps({"for": "scan-signup", "company": company, "name": name, "email": email, "plan": plan, "confirmed": confirmed, "until": time.time() + HOUR})
    data = base64.urlsafe_b64encode(body.encode()).decode()
    return data + "." + hmac.new(os.environ["LINK_KEY"].encode(), data.encode(), hashlib.sha256).hexdigest()
