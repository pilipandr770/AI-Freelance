"""Customer account: all orders of one e-mail address in one place. No password: the customer gets a one-time
link by e-mail (valid 20 minutes). Opening the link only shows a button, so link scanners in mail programs
cannot use it up. The page never says whether an address is known.

Imported at the end of app.main.
"""
import hashlib
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from . import offers
from .config import settings
from .db import SessionLocal, get_db
from .main import app, render, require_csrf
from .models import CustomerLogin, GesetzeOrder, HoroskopOrder, Order
from .orders import mailer
from .orders.catalog import SERVICES
from .services import audit

log = logging.getLogger("felix.konto")
LINK_MINUTES = 20
SESSION_HOURS = 24
MAX_LINKS_PER_EMAIL_HOUR = 3
MAX_LINKS_PER_HOUR = 60
OFFER_ORDERS = {"horoskop": HoroskopOrder, "gesetze": GesetzeOrder}
# Offers are paid first, so "new" means something else there than for a business order.
OFFER_STATUS = {"new": "Wartet auf Zahlung", "paid": "Bezahlt – Felix legt los", "running": "Felix arbeitet",
                "review": "Wird von einem Menschen angesehen", "delivered": "Geliefert",
                "failed": "Verzögert – wir kümmern uns", "rejected": "Nicht geliefert"}


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _offer_models() -> list[tuple[dict, type]]:
    return [(o, OFFER_ORDERS[o["key"]]) for o in offers.installed() if o["key"] in OFFER_ORDERS]


def customer_email(request: Request) -> str:
    """E-mail of the signed-in customer, or ""."""
    if time.time() - float(request.session.get("customer_at") or 0) > SESSION_HOURS * 3600:
        return ""
    return request.session.get("customer_email") or ""


def has_orders(db: Session, email: str) -> bool:
    return any(db.scalar(select(m.id).where(m.customer_email == email).limit(1))
               for m in [Order] + [m for _, m in _offer_models()])


def orders_of(db: Session, email: str) -> list[dict]:
    """All orders of this address, newest first, with a link to the order's own page."""
    if not email:  # erased orders have an empty address
        return []
    from .orders.routes import STATUS_LABELS
    rows = []
    for o in db.scalars(select(Order).where(Order.customer_email == email)).all():
        rows.append({"title": SERVICES.get(o.service, {}).get("title", o.service), "url": f"/auftrag/{o.token}",
                     "label": STATUS_LABELS.get(o.status, o.status), "order": o})
    for offer, model in _offer_models():
        for o in db.scalars(select(model).where(model.customer_email == email)).all():
            rows.append({"title": offer["title"], "url": f"{offer['path']}/{o.token}",
                         "label": OFFER_STATUS.get(o.status, o.status), "order": o})
    return sorted(rows, key=lambda r: r["order"].created_at, reverse=True)


def purge_old() -> None:
    """Called from the periodic sweep: login links are deleted after a day."""
    with SessionLocal() as db:
        db.execute(delete(CustomerLogin).where(
            CustomerLogin.created_at < datetime.now(timezone.utc) - timedelta(days=1)))
        db.commit()


def send_link(email: str) -> None:
    """Runs after the response, so neither the text nor the response time tells whether the address is known."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        if not has_orders(db, email):
            return
        recent = select(func.count(CustomerLogin.id)).where(CustomerLogin.created_at > now - timedelta(hours=1))
        if (db.scalar(recent) >= MAX_LINKS_PER_HOUR
                or db.scalar(recent.where(CustomerLogin.email == email)) >= MAX_LINKS_PER_EMAIL_HOUR):
            log.warning("login link not sent: hourly limit reached")
            return
        code = secrets.token_urlsafe(32)
        db.add(CustomerLogin(email=email, code_hash=_hash(code), expires_at=now + timedelta(minutes=LINK_MINUTES)))
        db.commit()
    try:
        mailer.send(email, "Ihr Anmeldelink für Felix", (
            f"Guten Tag,\n\nmit diesem Link melden Sie sich bei Felix an und sehen Ihre Aufträge:\n\n"
            f"{settings.base_url}/konto/anmelden?code={code}\n\n"
            f"Der Link gilt {LINK_MINUTES} Minuten und nur einmal. Bitte geben Sie ihn nicht weiter.\n"
            f"Sie haben keinen Link angefordert? Dann können Sie diese E-Mail ignorieren."))
    except Exception as exc:
        log.warning("login link mail failed: %s", type(exc).__name__)


def _valid_login(db: Session, code: str) -> CustomerLogin | None:
    return db.scalar(select(CustomerLogin).where(
        CustomerLogin.code_hash == _hash(code or ""), CustomerLogin.used_at.is_(None),
        CustomerLogin.expires_at > datetime.now(timezone.utc)))


@app.get("/konto", response_class=HTMLResponse)
def account(request: Request, db: Session = Depends(get_db)):
    email = customer_email(request)
    return render(request, "public/konto.html", email=email, rows=orders_of(db, email), sent=False, error="",
                  mail_ready=mailer.configured(), link_minutes=LINK_MINUTES)


@app.post("/konto", response_class=HTMLResponse)
def request_link(request: Request, background: BackgroundTasks, email: str = Form(""), csrf: str = Form("")):
    require_csrf(request, csrf)
    if not mailer.configured():
        raise HTTPException(503, "Die Anmeldung per E-Mail ist gerade nicht verfügbar.")
    email = email.strip().lower()
    ok = len(email) <= 255 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
    if ok:
        background.add_task(send_link, email)
    return render(request, "public/konto.html", email="", rows=[], sent=bool(ok), mail_ready=True,
                  error="" if ok else "Bitte geben Sie eine gültige E-Mail-Adresse ein.", link_minutes=LINK_MINUTES)


@app.get("/konto/anmelden", response_class=HTMLResponse)
def confirm_page(request: Request, code: str = "", db: Session = Depends(get_db)):
    return render(request, "public/konto_anmelden.html", code=code, valid=_valid_login(db, code) is not None)


@app.post("/konto/anmelden")
def confirm(request: Request, code: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    login = _valid_login(db, code)
    # the UPDATE decides: two clicks at the same moment cannot both use the link
    if login is None or not db.execute(update(CustomerLogin).where(
            CustomerLogin.id == login.id, CustomerLogin.used_at.is_(None))
            .values(used_at=datetime.now(timezone.utc))).rowcount:
        return render(request, "public/konto_anmelden.html", code="", valid=False)
    db.commit()
    request.session["customer_email"] = login.email
    request.session["customer_at"] = int(time.time())
    audit(db, "customer", "customer_login", f"Link #{login.id}")
    return RedirectResponse("/konto", status_code=303)


@app.post("/konto/abmelden")
def logout(request: Request, csrf: str = Form("")):
    require_csrf(request, csrf)
    request.session.pop("customer_email", None)
    request.session.pop("customer_at", None)
    return RedirectResponse("/konto", status_code=303)
