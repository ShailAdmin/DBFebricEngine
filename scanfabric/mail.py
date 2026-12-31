"""Emails, through the operator's own mail server."""

from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage

from . import PRODUCT
from .providers import Problem

ADDRESS = re.compile(r"[^@\s<>\"',;:\\()\[\]]{1,64}@([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")


def send(c: dict, to: str, subject: str, text: str) -> None:
    if not c["smtp_host"] or not c["smtp_from"]:
        raise Problem("No mail server is set up.")
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = f"{PRODUCT} <{c['smtp_from']}>", to, subject
    m.set_content(text)
    try:
        secure = ssl.create_default_context()
        if int(c["smtp_port"]) == 465:
            server = smtplib.SMTP_SSL(c["smtp_host"], 465, timeout=20, context=secure)
        else:
            server = smtplib.SMTP(c["smtp_host"], int(c["smtp_port"]), timeout=20)
            server.starttls(context=secure)
        with server:
            if c["smtp_user"]:
                server.login(c["smtp_user"], c["smtp_password"])
            server.send_message(m)
    except (OSError, smtplib.SMTPException) as exc:
        raise Problem(f"The mail server did not take the email: {str(exc)[:200]}") from None
