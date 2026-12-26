"""Alerts to the owner for money and failures: a paid order, a failed run, a result waiting for review.

Two channels so that nothing is missed: Telegram (phone, immediate) and e-mail (record). Either may be unset or down; the
work that triggers an alert must never fail because of it. Texts never contain what the customer wrote.
"""
import logging

from .config import settings

log = logging.getLogger("felix.alerts")


def telegram(text: str) -> None:
    from .schedule import _tell_owner
    _tell_owner(text)


def tell(subject: str, link: str = "", *, mail: bool = True) -> None:
    """Telegram plus (unless mail=False, because the caller already mails) an e-mail to OWNER_EMAIL."""
    telegram(f"{subject}\n{link}".strip())
    if not mail:
        return
    try:
        from .orders import mailer
        mailer.send(settings.owner_email, subject, link or subject)
    except Exception as exc:
        log.warning("alert mail failed: %s", type(exc).__name__)


def paid(kind: str, order_id: int, eur: str, link: str) -> None:
    tell(f"Bezahlt: {kind} #{order_id} ({eur})", link)


def failed(kind: str, order_id: int, link: str, *, mail: bool = True) -> None:
    tell(f"Fehler bei bezahltem Auftrag: {kind} #{order_id}. Der Kunde sieht „Verzögert“.", link, mail=mail)
