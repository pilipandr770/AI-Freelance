"""Plain-text e-mails about order status (optional: only when SMTP_* is set in .env)."""
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid


def _cfg() -> dict:
    return {k: os.environ.get(f"SMTP_{k.upper()}", "").strip() for k in ("host", "port", "user", "password", "from")}


def configured() -> bool:
    c = _cfg()
    return bool(c["host"] and c["from"])


def send(to: str, subject: str, body: str) -> bool:
    c = _cfg()
    if not (c["host"] and c["from"]):
        return False
    msg = EmailMessage()
    msg["From"] = formataddr(("Felix KI", c["from"]))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=c["from"].split("@")[-1])
    msg.set_content(body + "\n\n--\nFelix ist eine KI. Verantwortlich: der Betreiber laut Impressum.\n")
    port = int(c["port"] or 465)
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(c["host"], port, context=ctx, timeout=20) as s:
            if c["user"]:
                s.login(c["user"], c["password"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(c["host"], port, timeout=20) as s:
            s.starttls(context=ctx)
            if c["user"]:
                s.login(c["user"], c["password"])
            s.send_message(msg)
    return True
