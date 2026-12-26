"""'Vorbereitung aufs Anwaltsgespräch' for private customers: form -> Stripe (fixed price, paid first) -> Felix finds
matching federal law sections (laws service) and explains them in general terms -> owner looks at it -> customer
reads it on a secret link.

Imported at the end of app.main. Never legal advice: no assessment of the individual case (RDG), law texts verbatim.
"""
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import owner_alerts
from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf
from ..models import GesetzeOrder, Owner
from ..orders import mailer, pricing, stripe_pay
from ..services import audit, automation_stopped
from . import laws, report

log = logging.getLogger("felix.gesetze")
router = APIRouter()

CONSENT_VERSION = "2026-12-18"
CONSENTS = {
    "alter": "Ich bin mindestens 18 Jahre alt.",
    "agb": "Ich habe die Bedingungen und die Widerrufsbelehrung gelesen und akzeptiere sie.",
    "datenschutz": "Ich habe die Datenschutzerklärung gelesen.",
    "keine_beratung": "Mir ist klar: Felix ist eine KI und gibt keine Rechtsberatung. Ich bekomme passende "
                      "Gesetzestexte mit allgemeinen Erklärungen und Fragen für ein Gespräch mit einer Anwältin oder "
                      "einem Anwalt, aber keine Prüfung meines Falls.",
    "widerruf": "Ich verlange ausdrücklich, dass Felix sofort beginnt. Mir ist bekannt, dass mein Widerrufsrecht "
                "erlischt, sobald die Unterlage vollständig erstellt und mir bereitgestellt ist.",
}
LIMITS = {"name": 120, "email": 255, "situation": 3000}
MIN_SITUATION = 40
MAX_ORDERS_PER_HOUR = 20
RETENTION_DAYS = 365


def _open(request: Request) -> bool:
    return settings.gesetze_enabled or bool(request.session.get("owner_id"))


def _price() -> str:
    return pricing.eur(settings.gesetze_price_cents)


def _by_token(db: Session, token: str) -> GesetzeOrder:
    order = db.scalar(select(GesetzeOrder).where(GesetzeOrder.token == token[:64]))
    if order is None:
        raise HTTPException(404)
    return order


def _split_price(gross: int) -> tuple[int, int, int]:
    vat = int(round(gross - gross / (1 + settings.vat_rate / 100)))
    return gross - vat, vat, gross


def _notify(to: str, subject: str, body: str) -> None:
    try:
        mailer.send(to, subject, body)
    except Exception as exc:  # e-mail must never break the flow
        log.warning("mail failed: %s", type(exc).__name__)


# ---------------------------------------------------------------- public

@router.get("/gesetze", response_class=HTMLResponse)
def form_page(request: Request):
    return render(request, "public/gesetze.html", open=_open(request), error="", form={}, consents=CONSENTS,
                  price=_price(), limit=LIMITS["situation"])


@router.get("/gesetze/bedingungen", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "public/gesetze_bedingungen.html", price=_price(), version=CONSENT_VERSION)


@router.post("/gesetze")
async def submit(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    require_csrf(request, str(form.get("csrf", "")))
    if not _open(request):
        raise HTTPException(403, "Dieses Angebot ist noch nicht freigeschaltet.")
    if form.get("website_hp"):
        return RedirectResponse("/gesetze", status_code=303)
    f = {k: str(form.get(k, "")).strip() for k in ("name", "email", "situation")}

    def again(error: str, status: int = 200):
        r = render(request, "public/gesetze.html", open=True, error=error, form=f, consents=CONSENTS, price=_price(),
                   limit=LIMITS["situation"])
        r.status_code = status
        return r

    if not f["name"] or "@" not in f["email"] or any(len(f[k]) > LIMITS[k] for k in LIMITS):
        return again("Bitte Name und eine gültige E-Mail-Adresse angeben (Beschreibung höchstens 3000 Zeichen).")
    if len(f["situation"]) < MIN_SITUATION:
        return again("Bitte beschreiben Sie Ihre Lage in ein paar Sätzen.")
    if any(form.get(f"consent_{c}") != "1" for c in CONSENTS):
        return again("Bitte alle Pflicht-Häkchen setzen.")
    if not laws.configured(settings):
        return again("Der Gesetzes-Dienst ist noch nicht verbunden.", 503)
    if not stripe_pay.configured(settings):
        return again("Die Online-Zahlung ist noch nicht eingerichtet.", 503)
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    if db.scalar(select(func.count()).select_from(GesetzeOrder).where(GesetzeOrder.created_at >= hour_ago)) >= MAX_ORDERS_PER_HOUR:
        raise HTTPException(429, "Gerade sind sehr viele Anfragen eingegangen. Bitte später erneut versuchen.")
    net, vat, gross = _split_price(settings.gesetze_price_cents)
    order = GesetzeOrder(token=secrets.token_urlsafe(24), customer_name=f["name"], customer_email=f["email"].lower(),
                         situation=f["situation"], consents=",".join(CONSENTS), consent_text_version=CONSENT_VERSION,
                         net_cents=net, vat_cents=vat, gross_cents=gross)
    db.add(order)
    db.commit()
    audit(db, "client", "gesetze_created", f"#{order.id}")
    return _to_checkout(db, order)


def _to_checkout(db: Session, order: GesetzeOrder):
    try:
        session = stripe_pay.create_checkout(
            settings, order_id=order.id, token=order.token, title="Gesetze", gross_cents=order.gross_cents,
            email=order.customer_email, client=getattr(app.state, "stripe_http", None), meta_key="gesetze_id",
            path="gesetze", product_name=f"Felix KI: Vorbereitung aufs Anwaltsgespräch (Bestellung #{order.id})")
    except stripe_pay.StripeError as exc:
        audit(db, "system", "stripe_error", f"gesetze #{order.id}: {exc}")
        raise HTTPException(502, "Zahlung konnte nicht gestartet werden. Bitte später erneut versuchen.")
    order.stripe_session_id = session["id"]
    db.commit()
    return RedirectResponse(session["url"], status_code=303)


@router.get("/gesetze/{token}", response_class=HTMLResponse)
def status_page(token: str, request: Request, bezahlt: str = "", db: Session = Depends(get_db)):
    order = _by_token(db, token)
    return render(request, "public/gesetze_status.html", order=order, rep=json.loads(order.report_json or "{}"),
                  just_paid=bool(bezahlt), price=pricing.eur(order.gross_cents))


@router.post("/gesetze/{token}/bezahlen")
def pay_again(token: str, request: Request, csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    if order.status != "new":
        raise HTTPException(400, "Diese Bestellung kann gerade nicht bezahlt werden.")
    return _to_checkout(db, order)


# ---------------------------------------------------------------- payment and generation

def mark_paid(db: Session, order: GesetzeOrder, ref: str, actor: str) -> None:
    order.status = "paid"
    order.paid_at = datetime.now(timezone.utc)
    order.payment_ref = ref[:255]
    db.commit()
    audit(db, actor, "gesetze_paid", f"#{order.id} {pricing.eur(order.gross_cents)}")
    owner_alerts.paid("Gesetze", order.id, pricing.eur(order.gross_cents), f"{settings.base_url}/admin/gesetze/{order.id}")


def handle_stripe_event(db: Session, obj: dict, background: BackgroundTasks) -> None:
    """Called by the shared /stripe/webhook for sessions that carry gesetze_id metadata."""
    order_id = int((obj.get("metadata") or {}).get("gesetze_id") or 0)
    order = db.get(GesetzeOrder, order_id)
    if order and obj.get("payment_status") == "paid" and order.status == "new" \
            and obj.get("id") == order.stripe_session_id and obj.get("amount_total") == order.gross_cents:
        mark_paid(db, order, str(obj.get("payment_intent") or obj.get("id")), "stripe")
        background.add_task(run_gesetze, order.id)
    elif order:
        audit(db, "stripe", "webhook_ignored", f"gesetze #{order_id} status={order.status} pay={obj.get('payment_status')}")


def run_gesetze(order_id: int, claude=None, http=None) -> None:
    """Plan search phrases, search the laws service, write the explanations, leave the result for the owner."""
    with SessionLocal() as db:
        order = db.get(GesetzeOrder, order_id)
        if order is None or order.status not in ("paid", "failed"):
            return
        if automation_stopped(db):
            audit(db, "system", "gesetze_run_blocked", f"#{order_id}: Stopp-Schalter aktiv")
            return
        order.status = "running"
        order.error = ""
        db.commit()
        http = http or getattr(app.state, "laws_http", None)
        try:
            p = report.plan(order.situation, settings, client=claude)
            hits = laws.collect(settings, p["queries"], client=http)
            if not hits:
                raise laws.LawsError("keine passenden Vorschriften gefunden")
            rep, _usage = report.write(order.situation, p["language"], hits, settings, client=claude)
            rep["area"], rep["queries"] = p["area"], p["queries"]
        except Exception as exc:  # anything: the owner restarts or rejects
            order.status = "failed"
            order.error = f"{type(exc).__name__}: {exc}"[:1000]
            db.commit()
            audit(db, "agent", "gesetze_failed", f"#{order_id}: {order.error[:300]}")
            _notify(settings.owner_email, f"Gesetze #{order_id}: Fehler", f"{settings.base_url}/admin/gesetze/{order_id}")
            owner_alerts.failed("Gesetze", order_id, f"{settings.base_url}/admin/gesetze/{order_id}", mail=False)
            return
        order.hits_json = json.dumps(hits, ensure_ascii=False)
        order.report_json = json.dumps(rep, ensure_ascii=False)
        order.status = "review"
        db.commit()
        audit(db, "agent", "gesetze_draft_ready", f"#{order_id}: {len(rep['sections'])} Vorschriften")
        _notify(settings.owner_email, f"Gesetze #{order_id}: zur Prüfung", f"{settings.base_url}/admin/gesetze/{order_id}")
        owner_alerts.telegram(f"Gesetze #{order_id}: zur Prüfung\n{settings.base_url}/admin/gesetze/{order_id}")


def _deliver(db: Session, order: GesetzeOrder, actor: str) -> None:
    order.status = "delivered"
    order.delivered_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, actor, "gesetze_delivered", f"#{order.id}")
    _notify(order.customer_email, "Ihre Unterlage von Felix ist fertig",
            f"Guten Tag {order.customer_name},\n\nIhre Vorbereitung auf das Anwaltsgespräch ist fertig:\n"
            f"{settings.base_url}/gesetze/{order.token}\n\nBitte bewahren Sie diesen Link auf und geben Sie ihn nicht weiter.")


# ---------------------------------------------------------------- erasure

def erase(db: Session, order: GesetzeOrder, actor: str) -> None:
    """Deletes personal data and the report; keeps only amounts and dates (tax records)."""
    order.customer_name, order.customer_email, order.situation = "(gelöscht)", "", ""
    order.hits_json, order.report_json, order.owner_note, order.error = "[]", "{}", "", ""
    order.erased_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, actor, "gesetze_erased", f"#{order.id}")


def purge_old() -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    with SessionLocal() as db:
        old = db.scalars(select(GesetzeOrder).where(
            GesetzeOrder.status.in_(("delivered", "rejected", "failed")), GesetzeOrder.erased_at.is_(None),
            GesetzeOrder.created_at < cutoff).limit(50)).all()
        for order in old:
            erase(db, order, "system")
        return len(old)


def recover_stale() -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=25)
    with SessionLocal() as db:
        stuck = db.scalars(select(GesetzeOrder).where(GesetzeOrder.status == "running",
                                                      GesetzeOrder.paid_at < cutoff)).all()
        for order in stuck:
            order.status = "failed"
            order.error = "Unterbrochen (Neustart?). Bitte neu starten."
        db.commit()
        for order in stuck:
            owner_alerts.failed("Gesetze", order.id, f"{settings.base_url}/admin/gesetze/{order.id}")
        return len(stuck)


# ---------------------------------------------------------------- owner

def _order(db: Session, order_id: int) -> GesetzeOrder:
    order = db.get(GesetzeOrder, order_id)
    if order is None:
        raise HTTPException(404)
    return order


def _back(order_id: int) -> RedirectResponse:
    return RedirectResponse(f"/admin/gesetze/{order_id}", status_code=303)


@router.get("/admin/gesetze", response_class=HTMLResponse)
def admin_list(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    orders = db.scalars(select(GesetzeOrder).order_by(GesetzeOrder.id.desc()).limit(200)).all()
    return render(request, "admin/gesetze.html", orders=orders, ready=laws.configured(settings),
                  enabled=settings.gesetze_enabled, stripe_ready=stripe_pay.configured(settings), price=_price())


@router.get("/admin/gesetze/{order_id}", response_class=HTMLResponse)
def admin_detail(order_id: int, request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    order = _order(db, order_id)
    return render(request, "admin/gesetze_order.html", order=order, rep=json.loads(order.report_json or "{}"),
                  price=pricing.eur(order.gross_cents))


@router.post("/admin/gesetze/{order_id}/deliver")
def admin_deliver(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                  db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review":
        raise HTTPException(400, "Nur geprüfte Unterlagen können geliefert werden.")
    _deliver(db, order, owner.email)
    return _back(order_id)


@router.post("/admin/gesetze/{order_id}/mark-paid")
def admin_mark_paid(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                    owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "new":
        raise HTTPException(400, "Nur offene Bestellungen können als bezahlt markiert werden.")
    mark_paid(db, order, "manuell", owner.email)
    background.add_task(run_gesetze, order.id)
    return _back(order_id)


@router.post("/admin/gesetze/{order_id}/rerun")
def admin_rerun(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status not in ("failed", "review"):
        raise HTTPException(400, "Nur fehlgeschlagene oder noch nicht gelieferte Unterlagen können neu erstellt werden.")
    order.status = "paid"
    db.commit()
    audit(db, owner.email, "gesetze_rerun", f"#{order.id}")
    background.add_task(run_gesetze, order.id)
    return _back(order_id)


@router.post("/admin/gesetze/{order_id}/reject")
def admin_reject(order_id: int, request: Request, csrf: str = Form(""), note: str = Form(""),
                 owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status in ("delivered", "rejected"):
        raise HTTPException(400, "Diese Bestellung ist bereits abgeschlossen.")
    order.status = "rejected"
    order.owner_note = note.strip()[:2000]
    db.commit()
    audit(db, owner.email, "gesetze_rejected", f"#{order.id}")
    return _back(order_id)


@router.post("/admin/gesetze/{order_id}/erase")
def admin_erase(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status in ("new", "paid", "running", "review"):
        raise HTTPException(400, "Erst ablehnen oder liefern, dann löschen.")
    erase(db, order, owner.email)
    return _back(order_id)


app.include_router(router)
