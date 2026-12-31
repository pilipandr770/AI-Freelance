"""Horoscope for private customers: form -> Stripe (fixed price, paid first) -> Astrolog calculates text + PDF ->
owner looks at it -> customer reads it on a secret link and can ask follow-up questions (answers by Felix, AI).

Imported at the end of app.main. The text is entertainment and self-reflection, never advice on health, money or law.
"""
import base64
import json
import logging
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import owner_alerts
from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf
from ..models import HoroskopMessage, HoroskopOrder, Owner
from ..orders import mailer, pricing, stripe_pay
from ..services import audit, automation_stopped
from . import astrolog

log = logging.getLogger("felix.horoskop")
router = APIRouter()

CONSENT_VERSION = "2026-12-18"
CONSENTS = {
    "alter": "Ich bin mindestens 18 Jahre alt.",
    "agb": "Ich habe die Bedingungen und die Widerrufsbelehrung gelesen und akzeptiere sie.",
    "datenschutz": "Ich habe die Datenschutzerklärung gelesen.",
    "ki": "Mir ist klar, dass Text und Antworten von einer KI erstellt werden. Das Horoskop dient der Unterhaltung "
          "und Selbstreflexion und ersetzt keine Beratung (Gesundheit, Geld, Recht).",
    "widerruf": "Ich verlange ausdrücklich, dass Felix sofort mit der Erstellung beginnt. Mir ist bekannt, dass mein "
                "Widerrufsrecht erlischt, sobald das Horoskop vollständig erstellt und mir bereitgestellt ist.",
}
METHODS = {"lal_kitab": "Lal Kitab (die „Rote Bibel“, Häuser und Planeten)",
           "jyotish": "Jyotish (vedische Astrologie, Mondphasen und Perioden)"}
STYLES = {"warm": "warm und persönlich", "humorous": "humorvoll", "business": "sachlich", "romantic": "romantisch"}
# Sprache des Horoskops: Schlüssel = Code, der an Astrolog geht; "auto" = wie das Anliegen geschrieben ist (sonst Deutsch)
LANGUAGES = {"auto": "Automatisch (Sprache Ihres Anliegens, sonst Deutsch)", "de": "Deutsch", "en": "English",
             "ru": "Русский", "uk": "Українська", "pl": "Polski", "tr": "Türkçe", "fr": "Français",
             "es": "Español", "it": "Italiano"}
LIMITS = {"name": 120, "email": 255, "birth_place": 200, "wish": 800}
MAX_ORDERS_PER_HOUR = 20
MAX_QUESTIONS = 15
POLL_SECONDS = 6
POLL_TIMEOUT = 9 * 60
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DOCS_DIR = "horoskop"


def _open(request: Request) -> bool:
    return settings.horoskop_enabled or bool(request.session.get("owner_id"))


def _by_token(db: Session, token: str) -> HoroskopOrder:
    order = db.scalar(select(HoroskopOrder).where(HoroskopOrder.token == token[:64]))
    if order is None:
        raise HTTPException(404)
    return order


def _split_price(gross: int) -> tuple[int, int, int]:
    vat = int(round(gross - gross / (1 + settings.vat_rate / 100)))
    return gross - vat, vat, gross


def pdf_path(order_id: int) -> Path:
    return Path(settings.data_dir) / DOCS_DIR / f"{order_id}.pdf"


def _notify(to: str, subject: str, body: str) -> None:
    try:
        mailer.send(to, subject, body)
    except Exception as exc:  # e-mail must never break the flow
        log.warning("mail failed: %s", type(exc).__name__)


def _link(order: HoroskopOrder) -> str:
    return f"{settings.base_url}/horoskop/{order.token}"


# ---------------------------------------------------------------- public

@router.get("/horoskop", response_class=HTMLResponse)
def form_page(request: Request):
    return render(request, "public/horoskop.html", open=_open(request), error="", form={}, methods=METHODS,
                  styles=STYLES, languages=LANGUAGES, consents=CONSENTS, price=pricing.eur(settings.horoskop_price_cents),
                  today=date.today().isoformat())


@router.get("/horoskop/bedingungen", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "public/horoskop_bedingungen.html", price=pricing.eur(settings.horoskop_price_cents),
                  version=CONSENT_VERSION)


@router.post("/horoskop")
async def submit(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    require_csrf(request, str(form.get("csrf", "")))
    if not _open(request):
        raise HTTPException(403, "Das Horoskop ist noch nicht freigeschaltet.")
    if form.get("website_hp"):
        return RedirectResponse("/horoskop", status_code=303)
    f = {k: str(form.get(k, "")).strip() for k in ("name", "email", "method", "birth_date", "birth_time",
                                                 "birth_place", "wish", "style", "language")}

    def again(error: str, status: int = 200):
        r = render(request, "public/horoskop.html", open=True, error=error, form=f, methods=METHODS, styles=STYLES, languages=LANGUAGES,
                   consents=CONSENTS, price=pricing.eur(settings.horoskop_price_cents), today=date.today().isoformat())
        r.status_code = status
        return r

    if not f["name"] or "@" not in f["email"] or any(len(f[k]) > LIMITS[k] for k in ("name", "email", "birth_place", "wish")):
        return again("Bitte Name und eine gültige E-Mail-Adresse angeben.")
    if f["method"] not in METHODS or (f["style"] and f["style"] not in STYLES):
        return again("Ungültige Auswahl.")
    if not f["birth_date"] or not f["birth_place"]:
        return again("Bitte Geburtsdatum und Geburtsort angeben.")
    if f["birth_time"] and not TIME_RE.match(f["birth_time"]):
        return again("Die Geburtszeit ist ungültig. Leer lassen, wenn Sie sie nicht kennen.")
    if any(form.get(f"consent_{c}") != "1" for c in CONSENTS):
        return again("Bitte alle Pflicht-Häkchen setzen.")
    if not stripe_pay.configured(settings):
        return again("Die Online-Zahlung ist noch nicht eingerichtet.", 503)
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    if db.scalar(select(func.count()).select_from(HoroskopOrder).where(HoroskopOrder.created_at >= hour_ago)) >= MAX_ORDERS_PER_HOUR:
        raise HTTPException(429, "Gerade sind sehr viele Anfragen eingegangen. Bitte später erneut versuchen.")
    inputs = {"method": f["method"], "birth_date": f["birth_date"], "birth_time": f["birth_time"] or "unbekannt",
              "birth_place": f["birth_place"], "wish": f["wish"], "style": f["style"] or "warm",
              "language": f["language"] if f["language"] in LANGUAGES else "auto"}
    try:  # cheap check before the customer pays: date, time and place must make sense
        place = astrolog.check(settings, inputs, client=getattr(app.state, "astrolog_http", None))
    except astrolog.InputRejected as exc:
        return again(str(exc))
    except astrolog.AstrologError as exc:
        log.warning("astrolog check failed: %s", exc)
        return again("Der Horoskop-Dienst ist gerade nicht erreichbar. Bitte in ein paar Minuten erneut versuchen.", 503)
    inputs["place_resolved"] = place.get("place", "")
    net, vat, gross = _split_price(settings.horoskop_price_cents)
    order = HoroskopOrder(token=secrets.token_urlsafe(24), ref="h" + secrets.token_urlsafe(16),
                          customer_name=f["name"], customer_email=f["email"].lower(),
                          inputs_json=json.dumps(inputs, ensure_ascii=False), consents=",".join(CONSENTS),
                          consent_text_version=CONSENT_VERSION, net_cents=net, vat_cents=vat, gross_cents=gross)
    db.add(order)
    db.commit()
    audit(db, "client", "horoskop_created", f"#{order.id} {inputs['method']}")
    return _to_checkout(db, order)


def _to_checkout(db: Session, order: HoroskopOrder):
    try:
        session = stripe_pay.create_checkout(
            settings, order_id=order.id, token=order.token, title="Horoskop", gross_cents=order.gross_cents,
            email=order.customer_email, client=getattr(app.state, "stripe_http", None), meta_key="horoskop_id",
            path="horoskop", product_name=f"Felix KI: Persönliches Horoskop (Bestellung #{order.id})")
    except stripe_pay.StripeError as exc:
        audit(db, "system", "stripe_error", f"horoskop #{order.id}: {exc}")
        raise HTTPException(502, "Zahlung konnte nicht gestartet werden. Bitte später erneut versuchen.")
    order.stripe_session_id = session["id"]
    db.commit()
    return RedirectResponse(session["url"], status_code=303)


@router.get("/horoskop/{token}", response_class=HTMLResponse)
def status_page(token: str, request: Request, bezahlt: str = "", db: Session = Depends(get_db)):
    order = _by_token(db, token)
    msgs = db.scalars(select(HoroskopMessage).where(HoroskopMessage.order_id == order.id)
                      .order_by(HoroskopMessage.id)).all()
    asked = sum(1 for m in msgs if m.role == "customer")
    return render(request, "public/horoskop_status.html", order=order, inputs=json.loads(order.inputs_json),
                  methods=METHODS, messages=msgs, questions_left=max(0, MAX_QUESTIONS - asked), just_paid=bool(bezahlt),
                  price=pricing.eur(order.gross_cents), error=request.session.pop("horoskop_error", ""))


@router.post("/horoskop/{token}/bezahlen")
def pay_again(token: str, request: Request, csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    if order.status != "new":
        raise HTTPException(400, "Dieses Horoskop kann gerade nicht bezahlt werden.")
    return _to_checkout(db, order)


@router.get("/horoskop/{token}/horoskop.pdf")
def client_pdf(token: str, db: Session = Depends(get_db)):
    order = _by_token(db, token)
    if order.status != "delivered":
        raise HTTPException(404)
    return _pdf_response(order)


def _pdf_response(order: HoroskopOrder) -> Response:
    p = pdf_path(order.id)
    if not order.has_pdf or not p.is_file():
        raise HTTPException(404)
    return Response(p.read_bytes(), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="horoskop.pdf"', "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex"})


@router.post("/horoskop/{token}/frage")
def question(token: str, request: Request, csrf: str = Form(""), text: str = Form(""),
             db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    text = text.strip()[:1000]
    back = RedirectResponse(f"/horoskop/{order.token}#fragen", status_code=303)
    if order.status != "delivered" or not text:
        return back
    asked = db.scalar(select(func.count()).select_from(HoroskopMessage)
                      .where(HoroskopMessage.order_id == order.id, HoroskopMessage.role == "customer"))
    if asked >= MAX_QUESTIONS:
        request.session["horoskop_error"] = "Die Fragen zu diesem Horoskop sind aufgebraucht."
        return back
    if automation_stopped(db):
        request.session["horoskop_error"] = "Felix pausiert gerade. Bitte später noch einmal fragen."
        return back
    try:
        reply = astrolog.ask(settings, order.ref, text, client=getattr(app.state, "astrolog_http", None))
    except astrolog.InputRejected as exc:
        request.session["horoskop_error"] = str(exc)
        return back
    except astrolog.AstrologError as exc:
        log.warning("astrolog ask failed: %s", exc)
        request.session["horoskop_error"] = "Felix kann gerade nicht antworten. Bitte später erneut versuchen."
        return back
    db.add(HoroskopMessage(order_id=order.id, role="customer", text=text))
    db.add(HoroskopMessage(order_id=order.id, role="felix", text=reply[:6000]))
    db.commit()
    return back


# ---------------------------------------------------------------- payment and generation

def mark_paid(db: Session, order: HoroskopOrder, ref: str, actor: str) -> None:
    order.status = "paid"
    order.paid_at = datetime.now(timezone.utc)
    order.payment_ref = ref[:255]
    db.commit()
    audit(db, actor, "horoskop_paid", f"#{order.id} {pricing.eur(order.gross_cents)}")
    owner_alerts.paid("Horoskop", order.id, pricing.eur(order.gross_cents), f"{settings.base_url}/admin/horoskop/{order.id}")


def handle_stripe_event(db: Session, obj: dict, background: BackgroundTasks) -> None:
    """Called by the shared /stripe/webhook for sessions that carry horoskop_id metadata."""
    order_id = int((obj.get("metadata") or {}).get("horoskop_id") or 0)
    order = db.get(HoroskopOrder, order_id)
    if order and obj.get("payment_status") == "paid" and order.status == "new" \
            and obj.get("id") == order.stripe_session_id and obj.get("amount_total") == order.gross_cents:
        mark_paid(db, order, str(obj.get("payment_intent") or obj.get("id")), "stripe")
        background.add_task(run_horoskop, order.id)
    elif order:
        audit(db, "stripe", "webhook_ignored", f"horoskop #{order_id} status={order.status} pay={obj.get('payment_status')}")


def run_horoskop(order_id: int, poll_seconds: float | None = None) -> None:
    """Asks Astrolog for the report, waits for it, stores text and PDF, leaves it for the owner (or delivers)."""
    poll = POLL_SECONDS if poll_seconds is None else poll_seconds
    client = getattr(app.state, "astrolog_http", None)
    with SessionLocal() as db:
        order = db.get(HoroskopOrder, order_id)
        if order is None or order.status not in ("paid", "failed"):
            return
        if automation_stopped(db):
            audit(db, "system", "horoskop_run_blocked", f"#{order_id}: Stopp-Schalter aktiv")
            return
        order.status = "running"
        order.error = ""
        db.commit()
        inputs = json.loads(order.inputs_json)
        result: dict = {}
        try:
            astrolog.start(settings, order.ref, inputs, client=client)
            deadline = time.monotonic() + POLL_TIMEOUT
            while time.monotonic() < deadline:
                result = astrolog.status(settings, order.ref, client=client)
                if result.get("status") in ("done", "failed"):
                    break
                time.sleep(poll)
            if result.get("status") != "done":
                raise astrolog.AstrologError(f"status={result.get('status')} {result.get('error', '')}"[:300])
            pdf = base64.b64decode(result["pdf_base64"], validate=True)
            if not pdf.startswith(b"%PDF"):
                raise astrolog.AstrologError("kein PDF erhalten")
            if settings.horoskop_auto_deliver and (len(str(result.get("interpretation", "")).strip()) < 200 or len(pdf) < 1500):
                # nobody reads it before the customer does: an empty or truncated result must never go out
                raise astrolog.AstrologError("Ergebnis leer oder zu kurz, nicht automatisch geliefert")
        except (astrolog.AstrologError, astrolog.InputRejected, ValueError, KeyError) as exc:
            order.status = "failed"
            order.error = f"{type(exc).__name__}: {exc}"[:1000]
            db.commit()
            audit(db, "agent", "horoskop_failed", f"#{order_id}: {order.error[:300]}")
            _notify(settings.owner_email, f"Horoskop #{order_id}: Fehler", f"{settings.base_url}/admin/horoskop/{order_id}")
            owner_alerts.failed("Horoskop", order_id, f"{settings.base_url}/admin/horoskop/{order_id}", mail=False)
            return
        p = pdf_path(order.id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(pdf)
        order.has_pdf = True
        order.interpretation_md = str(result.get("interpretation", ""))[:200_000]
        order.calendar_end_date = str(result.get("calendar_end_date") or "")
        order.status = "review"
        db.commit()
        audit(db, "agent", "horoskop_draft_ready", f"#{order_id}")
        if settings.horoskop_auto_deliver:
            _deliver(db, order, "system")
        else:
            _notify(settings.owner_email, f"Horoskop #{order_id}: zur Prüfung", f"{settings.base_url}/admin/horoskop/{order_id}")
            owner_alerts.telegram(f"Horoskop #{order_id}: zur Prüfung\n{settings.base_url}/admin/horoskop/{order_id}")


def _deliver(db: Session, order: HoroskopOrder, actor: str) -> None:
    order.status = "delivered"
    order.delivered_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, actor, "horoskop_delivered", f"#{order.id}")
    _notify(order.customer_email, "Ihr Horoskop von Felix ist fertig",
            f"Guten Tag {order.customer_name},\n\nIhr Horoskop ist fertig. Sie können es hier lesen, als PDF "
            f"herunterladen und Felix Fragen dazu stellen:\n{_link(order)}\n\nBitte bewahren Sie diesen Link auf.")


# ---------------------------------------------------------------- erasure

RETENTION_DAYS = 365


def erase(db: Session, order: HoroskopOrder, actor: str) -> bool:
    """Deletes personal data and the report here and in Astrolog; keeps only amounts and dates (tax records)."""
    try:
        astrolog.delete(settings, order.ref, client=getattr(app.state, "astrolog_http", None))
    except astrolog.AstrologError as exc:
        log.warning("astrolog delete failed for #%s: %s", order.id, exc)
        return False
    except astrolog.InputRejected:
        pass
    pdf_path(order.id).unlink(missing_ok=True)
    for m in db.scalars(select(HoroskopMessage).where(HoroskopMessage.order_id == order.id)).all():
        db.delete(m)
    order.customer_name, order.customer_email = "(gelöscht)", ""
    order.inputs_json, order.interpretation_md, order.owner_note, order.error = "{}", "", "", ""
    order.has_pdf = False
    order.erased_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, actor, "horoskop_erased", f"#{order.id}")
    return True


def purge_old() -> int:
    """Called from the periodic sweep: erase finished orders after the retention period."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    done = 0
    with SessionLocal() as db:
        old = db.scalars(select(HoroskopOrder).where(
            HoroskopOrder.status.in_(("delivered", "rejected", "failed")), HoroskopOrder.erased_at.is_(None),
            HoroskopOrder.created_at < cutoff).limit(20)).all()
        for order in old:
            done += erase(db, order, "system")
    return done


def recover_stale() -> int:
    """A restart can kill a running background task: after 25 minutes such an order counts as failed (re-startable)."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=25)
    with SessionLocal() as db:
        stuck = db.scalars(select(HoroskopOrder).where(HoroskopOrder.status == "running",
                                                       HoroskopOrder.paid_at < cutoff)).all()
        for order in stuck:
            order.status = "failed"
            order.error = "Unterbrochen (Neustart?). Bitte neu starten."
        db.commit()
        for order in stuck:
            owner_alerts.failed("Horoskop", order.id, f"{settings.base_url}/admin/horoskop/{order.id}")
        return len(stuck)


# ---------------------------------------------------------------- owner

def _order(db: Session, order_id: int) -> HoroskopOrder:
    order = db.get(HoroskopOrder, order_id)
    if order is None:
        raise HTTPException(404)
    return order


def _back(order_id: int) -> RedirectResponse:
    return RedirectResponse(f"/admin/horoskop/{order_id}", status_code=303)


@router.get("/admin/horoskop", response_class=HTMLResponse)
def admin_list(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    orders = db.scalars(select(HoroskopOrder).order_by(HoroskopOrder.id.desc()).limit(200)).all()
    return render(request, "admin/horoskop.html", orders=orders, methods=METHODS, ready=astrolog.configured(settings),
                  enabled=settings.horoskop_enabled, auto=settings.horoskop_auto_deliver,
                  stripe_ready=stripe_pay.configured(settings), price=pricing.eur(settings.horoskop_price_cents))


@router.get("/admin/horoskop/{order_id}", response_class=HTMLResponse)
def admin_detail(order_id: int, request: Request, zeige: str = "", owner: Owner = Depends(current_owner),
                 db: Session = Depends(get_db)):
    order = _order(db, order_id)
    # automatic delivery: the owner does not read it by default (questions can be personal); "zeige=1" opens it for support
    hide = settings.horoskop_auto_deliver and order.status != "review" and not zeige
    msgs = db.scalars(select(HoroskopMessage).where(HoroskopMessage.order_id == order.id)
                      .order_by(HoroskopMessage.id)).all()
    return render(request, "admin/horoskop_order.html", order=order, inputs=json.loads(order.inputs_json),
                  methods=METHODS, messages=msgs, price=pricing.eur(order.gross_cents), hide=hide)


@router.get("/admin/horoskop/{order_id}/horoskop.pdf")
def admin_pdf(order_id: int, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    return _pdf_response(_order(db, order_id))


@router.post("/admin/horoskop/{order_id}/deliver")
def admin_deliver(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                  db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review" or not order.has_pdf:
        raise HTTPException(400, "Nur geprüfte Horoskope können geliefert werden.")
    _deliver(db, order, owner.email)
    return _back(order_id)


@router.post("/admin/horoskop/{order_id}/mark-paid")
def admin_mark_paid(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                    owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "new":
        raise HTTPException(400, "Nur offene Bestellungen können als bezahlt markiert werden.")
    mark_paid(db, order, "manuell", owner.email)
    background.add_task(run_horoskop, order.id)
    return _back(order_id)


@router.post("/admin/horoskop/{order_id}/rerun")
def admin_rerun(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "failed":
        raise HTTPException(400, "Nur fehlgeschlagene Horoskope können neu gestartet werden.")
    order.status = "paid"
    db.commit()
    audit(db, owner.email, "horoskop_rerun", f"#{order.id}")
    background.add_task(run_horoskop, order.id)
    return _back(order_id)


@router.post("/admin/horoskop/{order_id}/erase")
def admin_erase(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status in ("new", "paid", "running", "review"):
        raise HTTPException(400, "Erst ablehnen oder liefern, dann löschen.")
    if not erase(db, order, owner.email):
        request.session["flash"] = "Löschen im Astrolog-Dienst fehlgeschlagen. Bitte später erneut versuchen."
    return _back(order_id)


@router.post("/admin/horoskop/{order_id}/reject")
def admin_reject(order_id: int, request: Request, csrf: str = Form(""), note: str = Form(""),
                 owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status in ("delivered", "rejected"):
        raise HTTPException(400, "Dieses Horoskop ist bereits abgeschlossen.")
    order.status = "rejected"
    order.owner_note = note.strip()[:2000]
    db.commit()
    audit(db, owner.email, "horoskop_rejected", f"#{order.id}")
    return _back(order_id)

app.include_router(router)
