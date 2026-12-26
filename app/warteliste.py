"""Waiting list: "Sagen Sie mir Bescheid, wenn Felix startet". Double opt-in (confirmation link by e-mail), one mail per
request, confirm and unsubscribe need a click on a button (link scanners cannot use them up). The page never says
whether an address is already on the list. Felix mails nobody from here: the owner reads the list in /admin/warteliste
and writes himself when something opens. Imported at the end of app.main.
"""
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import settings
from .db import SessionLocal, get_db
from .main import app, current_owner, render, require_csrf
from .models import Owner, WaitlistEntry
from .orders import mailer
from .services import audit

log = logging.getLogger("felix.warteliste")
INTERESTS = {"": "Alles", "horoskop": "Horoskop", "entwickler": "Projekt für den Entwickler",
             "werbung": "Sponsoren-Post", "auftraege": "Aufträge (Dokumente, SEO, Prüfungen)"}
MAX_MAILS_PER_HOUR = 40
UNCONFIRMED_DAYS = 7


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def purge_old() -> None:
    with SessionLocal() as db:
        db.execute(delete(WaitlistEntry).where(WaitlistEntry.confirmed_at.is_(None),
                                               WaitlistEntry.created_at < _now() - timedelta(days=UNCONFIRMED_DAYS)))
        db.commit()


def _send_confirmation(entry_id: int) -> None:
    with SessionLocal() as db:
        entry = db.get(WaitlistEntry, entry_id)
        if entry is None or entry.confirmed_at:
            return
        sent_last_hour = db.scalar(select(func.count(WaitlistEntry.id)).where(
            WaitlistEntry.last_mail_at > _now() - timedelta(hours=1)))
        if sent_last_hour > MAX_MAILS_PER_HOUR:
            log.warning("waitlist confirmation not sent: hourly limit reached")
            return
        entry.last_mail_at = _now()
        email, token = entry.email, entry.token
        db.commit()
    try:
        mailer.send(email, "Bitte bestätigen: Felix sagt Ihnen Bescheid", (
            "Guten Tag,\n\nSie (oder jemand mit Ihrer Adresse) haben sich auf der Seite von Felix eingetragen, "
            "um zu erfahren, wann Felix Aufträge annimmt.\n\n"
            f"Bitte bestätigen Sie mit diesem Link:\n{settings.base_url}/warteliste/bestaetigen?t={token}\n\n"
            "Ohne Bestätigung speichern wir nichts weiter und löschen den Eintrag nach einer Woche. "
            "Sie haben sich nicht eingetragen? Dann ignorieren Sie diese E-Mail."))
    except Exception as exc:
        log.warning("waitlist mail failed: %s", type(exc).__name__)


@app.post("/warteliste", response_class=HTMLResponse)
def join(request: Request, background: BackgroundTasks, email: str = Form(""), interest: str = Form(""),
         consent: str = Form(""), website: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if not mailer.configured():
        raise HTTPException(503, "Die Warteliste ist gerade nicht verfügbar.")
    email = email.strip().lower()
    error = ""
    if not consent:
        error = "Bitte stimmen Sie zu, dass Felix Ihnen eine E-Mail schickt."
    elif not (len(email) <= 255 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
        error = "Bitte geben Sie eine gültige E-Mail-Adresse ein."
    if error:
        return render(request, "public/warteliste.html", state="form", error=error, interests=INTERESTS, form={"email": email,
                      "interest": interest}, entry=None)
    if not website:  # honeypot: bots fill the hidden field
        entry = db.scalar(select(WaitlistEntry).where(WaitlistEntry.email == email))
        if entry is None:
            entry = WaitlistEntry(email=email, interest=interest if interest in INTERESTS else "",
                                  token=secrets.token_urlsafe(24))
            db.add(entry)
            db.commit()
            background.add_task(_send_confirmation, entry.id)
        elif not entry.confirmed_at and (entry.last_mail_at is None
                                         or _aware(entry.last_mail_at) < _now() - timedelta(hours=1)):
            background.add_task(_send_confirmation, entry.id)
    return render(request, "public/warteliste.html", state="sent", error="", interests=INTERESTS, form={}, entry=None)


@app.get("/warteliste", response_class=HTMLResponse)
def page(request: Request):
    if settings.orders_enabled:  # orders are open: the list has no purpose, send people to the order page
        return RedirectResponse("/auftrag", status_code=302)
    return render(request, "public/warteliste.html", state="form" if mailer.configured() else "off", error="",
                  interests=INTERESTS, form={}, entry=None)


def _entry(db: Session, token: str) -> WaitlistEntry | None:
    return db.scalar(select(WaitlistEntry).where(WaitlistEntry.token == (token or "x"))) if token else None


@app.get("/warteliste/bestaetigen", response_class=HTMLResponse)
def confirm_page(request: Request, t: str = "", db: Session = Depends(get_db)):
    entry = _entry(db, t)
    return render(request, "public/warteliste.html", state="confirm" if entry else "invalid", error="", interests=INTERESTS,
                  form={}, entry=entry, token=t)


@app.post("/warteliste/bestaetigen", response_class=HTMLResponse)
def confirm(request: Request, t: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    entry = _entry(db, t)
    if entry is None:
        return render(request, "public/warteliste.html", state="invalid", error="", interests=INTERESTS, form={}, entry=None)
    if not entry.confirmed_at:
        entry.confirmed_at = _now()
        db.commit()
    return render(request, "public/warteliste.html", state="confirmed", error="", interests=INTERESTS, form={}, entry=entry,
                  token=t)


@app.get("/warteliste/abmelden", response_class=HTMLResponse)
def leave_page(request: Request, t: str = "", db: Session = Depends(get_db)):
    entry = _entry(db, t)
    return render(request, "public/warteliste.html", state="leave" if entry else "invalid", error="", interests=INTERESTS,
                  form={}, entry=entry, token=t)


@app.post("/warteliste/abmelden", response_class=HTMLResponse)
def leave(request: Request, t: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    entry = _entry(db, t)
    if entry is not None:
        db.delete(entry)
        db.commit()
    return render(request, "public/warteliste.html", state="left", error="", interests=INTERESTS, form={}, entry=None)


@app.get("/admin/warteliste", response_class=HTMLResponse)
def admin_list(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    rows = db.scalars(select(WaitlistEntry).order_by(WaitlistEntry.created_at.desc())).all()
    confirmed = [r for r in rows if r.confirmed_at]
    by_interest: dict[str, int] = {}
    for r in confirmed:
        by_interest[INTERESTS.get(r.interest, "Alles")] = by_interest.get(INTERESTS.get(r.interest, "Alles"), 0) + 1
    return render(request, "admin/warteliste.html", rows=rows, confirmed=len(confirmed), by_interest=by_interest,
                  interests=INTERESTS)


@app.post("/admin/warteliste/{entry_id}/loeschen")
def admin_delete(entry_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                 db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    entry = db.get(WaitlistEntry, entry_id)
    if entry is not None:
        db.delete(entry)
        db.commit()
        audit(db, owner.email, "waitlist_deleted", f"id {entry_id}")
    return RedirectResponse("/admin/warteliste", status_code=303)
