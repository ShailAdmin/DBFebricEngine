"""Reading IAM and resource policies."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import unquote

# A condition on one of these narrows down who can use a statement that names everybody.
NARROW = {"aws:sourcearn", "aws:sourceaccount", "aws:sourceowner", "aws:sourceorgid", "aws:sourceorgpaths", "aws:principalarn", "aws:principalaccount", "aws:principalorgid",
          "aws:principalorgpaths", "aws:sourcevpc", "aws:sourcevpce", "aws:sourceip", "aws:vpcsourceip", "aws:userid", "aws:username", "kms:calleraccount", "s3:dataaccesspointaccount",
          "s3:dataaccesspointarn", "lambda:eventsourcetoken"}


def as_list(v: Any) -> list:
    return [] if v is None else v if isinstance(v, list) else [v]


def statements(doc: Any) -> list[dict]:
    if isinstance(doc, str):
        doc = json.loads(unquote(doc) if doc.lstrip().startswith("%") else doc)
    return [s for s in as_list((doc or {}).get("Statement")) if isinstance(s, dict)]


def _narrowed(condition: dict) -> bool:
    for operator, tests in (condition or {}).items():
        op = operator.lower()
        if op.endswith("ifexists") or "not" in op or not op.removeprefix("foranyvalue:").startswith(("stringequals", "stringlike", "arnequals", "arnlike", "ipaddress")):
            continue
        for key, values in tests.items():
            if key.lower() in NARROW and as_list(values) and not any(str(v) in ("*", "0.0.0.0/0", "::/0", "arn:aws:*") or str(v).startswith("arn:*") for v in as_list(values)):
                return True
    return False


def everybody(principal: Any) -> bool:
    return principal == "*" or isinstance(principal, dict) and "*" in as_list(principal.get("AWS"))


def public(doc: Any) -> list[str]:
    """The actions a resource policy allows to everybody, with nothing that narrows it down."""
    out: list[str] = []
    for s in statements(doc):
        if s.get("Effect") == "Allow" and everybody(s.get("Principal")) and not _narrowed(s.get("Condition") or {}):
            out += [str(a) for a in as_list(s.get("Action"))] or ["everything except " + ", ".join(as_list(s.get("NotAction")))]
    return out


def full_admin(doc: Any) -> bool:
    return any(s.get("Effect") == "Allow" and any(a in ("*", "*:*") for a in as_list(s.get("Action"))) and "*" in as_list(s.get("Resource")) and not s.get("Condition")
               for s in statements(doc))
