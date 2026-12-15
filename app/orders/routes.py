"""Order flow: form -> price by code -> owner approves quote -> Stripe -> Felix works -> owner reviews -> client.

Imported at the end of app.main (shares render, CSRF and owner login helpers).
"""
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from markdown_it import MarkdownIt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf, templates
from ..models import Order, Owner
from ..services import audit, automation_stopped
from . import mailer, pricing, stripe_pay
from .catalog import SERVICES
from .sitecheck import UnsafeURL, normalize_url

log = logging.getLogger("felix.orders")
router = APIRouter()
MAX_ORDERS_PER_HOUR = 30
CONSENTS = ("agb", "datenschutz", "ki", "unternehmer")
STATUS_LABELS = {
    "new": "Eingegangen – Preis wird geprüft", "quoted": "Angebot bereit – bitte bezahlen",
    "paid": "Bezahlt – Felix legt los", "running": "Felix arbeitet", "review": "Ergebnis wird von einem Menschen geprüft",
    "delivered": "Geliefert", "rejected": "Abgelehnt", "failed": "Verzögert – wir kümmern uns",
}
_md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")
templates.env.globals.update(eur=pricing.eur, status_labels=STATUS_LABELS, services=SERVICES)
templates.env.filters["markdown"] = lambda text: _md.render(text or "")


def _order_runners() -> dict:
    """Service key -> callable(inputs) -> (markdown, usage). Tests replace app.state.order_runners."""
    runners = getattr(app.state, "order_runners", None)
    if runners is None:
        from . import ki_check, seccheck
        runners = {"ki-sichtbarkeit": lambda inputs: ki_check.run(inputs, settings),
                   "sicherheits-check": lambda inputs: seccheck.run(inputs, settings)}
    return runners


def _notify(to: str, subject: str, body: str) -> None:
    try:
        mailer.send(to, subject, body)
    except Exception as exc:  # e-mail must never break the order flow
        log.warning("mail to %s failed: %s", to.split("@")[-1], exc)


def _status_link(order: Order) -> str:
    return f"{settings.base_url}/auftrag/{order.token}"


def _orders_open(request: Request) -> bool:
    # The owner can test the flow while orders are still closed for the public
    return settings.orders_enabled or bool(request.session.get("owner_id"))


# ---------------------------------------------------------------- public

@router.get("/auftrag", response_class=HTMLResponse)
def order_form(request: Request, service: str = ""):
    if service not in SERVICES:  # overview of all services with their prices
        quotes = {k: pricing.quote(v, settings) for k, v in SERVICES.items()}
        return render(request, "public/leistungen.html", open=_orders_open(request), quotes=quotes)
    quote = pricing.quote(SERVICES[service], settings)
    return render(request, "public/auftrag.html", open=_orders_open(request), service=service,
                  svc=SERVICES[service], quote=quote, error="", form={})


@router.post("/auftrag")
async def order_submit(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    form = await request.form()
    require_csrf(request, str(form.get("csrf", "")))
    if not _orders_open(request):
        raise HTTPException(403, "Aufträge sind noch nicht möglich.")
    if form.get("website_hp"):  # honeypot field, invisible for people
        return RedirectResponse("/auftrag", status_code=303)
    service = str(form.get("service", ""))
    if service not in SERVICES:
        raise HTTPException(400, "Unbekannte Leistung.")
    svc = SERVICES[service]
    f = {k: str(form.get(k, "")).strip() for k in
         ("name", "email", "company", "url", "region", "zielgruppe", "wettbewerber", "hinweise")}

    def again(error: str):
        return render(request, "public/auftrag.html", open=True, service=service, svc=svc,
                      quote=pricing.quote(svc, settings), error=error, form=f)

    if not f["name"] or "@" not in f["email"] or len(f["email"]) > 255:
        return again("Bitte Name und eine gültige E-Mail-Adresse angeben.")
    required = list(CONSENTS) + list(svc.get("extra_consents", {}))
    missing = [c for c in required if form.get(f"consent_{c}") != "1"]
    if missing:
        return again("Bitte alle Pflicht-Häkchen setzen.")
    try:
        url = normalize_url(f["url"])
        competitors = [normalize_url(u) for u in f["wettbewerber"].replace(",", "\n").split() if u.strip()][:2]
    except UnsafeURL as exc:
        return again(str(exc))
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    if db.scalar(select(func.count()).select_from(Order).where(Order.created_at >= hour_ago)) >= MAX_ORDERS_PER_HOUR:
        raise HTTPException(429, "Gerade sind sehr viele Anfragen eingegangen. Bitte später erneut versuchen.")

    q = pricing.quote(svc, settings)
    consents = required + (["case_study"] if form.get("consent_case_study") == "1" else [])
    inputs = {"url": url, "wettbewerber": competitors, "region": f["region"][:200],
              "zielgruppe": f["zielgruppe"][:500], "hinweise": f["hinweise"][:2000]}
    inputs = {k: v for k, v in inputs.items() if k in svc["fields"]}
    order = Order(
        token=secrets.token_urlsafe(24), service=service, customer_name=f["name"][:255],
        customer_email=f["email"].lower(), company=f["company"][:255],
        inputs_json=json.dumps(inputs, ensure_ascii=False),
        consents=",".join(consents), est_api_cents=int(round(q.api_eur * 100)), net_cents=q.net_cents,
        vat_cents=q.vat_cents, gross_cents=q.gross_cents, price_breakdown=json.dumps(q.as_dict()),
    )
    db.add(order)
    db.commit()
    audit(db, "client", "order_created", f"#{order.id} {service} {url}")
    background.add_task(_notify, order.customer_email, f"Ihr Auftrag #{order.id} bei Felix ist eingegangen",
                        f"Guten Tag {order.customer_name},\n\nIhr Auftrag „{svc['title']}“ ist eingegangen. "
                        "Ein Mensch prüft jetzt den Preis. Den Stand sehen Sie jederzeit hier:\n"
                        f"{_status_link(order)}\n\nBitte bewahren Sie diesen Link auf.")
    background.add_task(_notify, settings.owner_email, f"Neuer Auftrag #{order.id}",
                        f"{svc['title']}\n{url}\n{settings.base_url}/admin/orders/{order.id}")
    return RedirectResponse(f"/auftrag/{order.token}", status_code=303)


def _by_token(db: Session, token: str) -> Order:
    order = db.scalar(select(Order).where(Order.token == token[:64]))
    if order is None:
        raise HTTPException(404)
    return order


@router.get("/auftrag/{token}", response_class=HTMLResponse)
def order_status(token: str, request: Request, bezahlt: str = "", db: Session = Depends(get_db)):
    order = _by_token(db, token)
    return render(request, "public/auftrag_status.html", order=order, svc=SERVICES.get(order.service, {}),
                  inputs=json.loads(order.inputs_json), usage=json.loads(order.usage_json or "{}"),
                  just_paid=bool(bezahlt), stripe_ready=stripe_pay.configured(settings))


@router.post("/auftrag/{token}/bezahlen")
def order_pay(token: str, request: Request, csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    if order.status != "quoted":
        raise HTTPException(400, "Dieser Auftrag kann gerade nicht bezahlt werden.")
    if not stripe_pay.configured(settings):
        raise HTTPException(503, "Online-Zahlung ist noch nicht eingerichtet.")
    try:
        session = stripe_pay.create_checkout(settings, order_id=order.id, token=order.token,
                                             title=SERVICES[order.service]["title"],
                                             gross_cents=order.gross_cents, email=order.customer_email,
                                             client=getattr(app.state, "stripe_http", None))
    except stripe_pay.StripeError as exc:
        audit(db, "system", "stripe_error", f"#{order.id}: {exc}")
        raise HTTPException(502, "Zahlung konnte nicht gestartet werden. Bitte später erneut versuchen.")
    order.stripe_session_id = session["id"]
    db.commit()
    return RedirectResponse(session["url"], status_code=303)


@router.post("/stripe/webhook")
async def stripe_webhook(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    if not settings.stripe_webhook_secret:
        raise HTTPException(404)
    payload = await request.body()
    try:
        event = stripe_pay.verify_webhook(payload, request.headers.get("stripe-signature", ""),
                                          settings.stripe_webhook_secret)
    except (stripe_pay.StripeError, ValueError):
        raise HTTPException(400, "invalid signature")
    if event.get("type") in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        obj = event["data"]["object"]
        order_id = int((obj.get("metadata") or {}).get("order_id") or 0)
        order = db.get(Order, order_id)
        if order and obj.get("payment_status") == "paid" and order.status == "quoted" \
                and obj.get("id") == order.stripe_session_id and obj.get("amount_total") == order.gross_cents:
            _mark_paid(db, order, str(obj.get("payment_intent") or obj.get("id")), "stripe")
            background.add_task(run_order, order.id)
        elif order:
            audit(db, "stripe", "webhook_ignored", f"#{order_id} status={order.status} pay={obj.get('payment_status')}")
    return {"ok": True}


def _mark_paid(db: Session, order: Order, ref: str, actor: str) -> None:
    order.status = "paid"
    order.paid_at = datetime.now(timezone.utc)
    order.payment_ref = ref[:255]
    db.commit()
    audit(db, actor, "order_paid", f"#{order.id} {pricing.eur(order.gross_cents)}")


def run_order(order_id: int) -> None:
    """Runs the service for a paid order and leaves the draft for the owner's review."""
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        if order is None or order.status not in ("paid", "failed"):
            return
        if automation_stopped(db):
            audit(db, "system", "order_run_blocked", f"#{order_id}: Stopp-Schalter aktiv")
            return
        order.status = "running"
        order.error = ""
        db.commit()
        audit(db, "agent", "order_started", f"#{order_id}")
        try:
            report, usage = _order_runners()[order.service](json.loads(order.inputs_json))
        except Exception as exc:
            order.status = "failed"
            order.error = f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()
            audit(db, "agent", "order_failed", f"#{order_id}: {order.error[:300]}")
            return
        order.result_md = report
        order.usage_json = json.dumps(usage, ensure_ascii=False)
        order.status = "review"
        db.commit()
        audit(db, "agent", "order_draft_ready", f"#{order_id} API {usage.get('api_cost_eur', 0):.2f} €")
        _notify(settings.owner_email, f"Auftrag #{order_id}: Ergebnis zur Prüfung",
                f"{settings.base_url}/admin/orders/{order_id}")


# ---------------------------------------------------------------- owner

def _order(db: Session, order_id: int) -> Order:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(404)
    return order


@router.get("/admin/orders", response_class=HTMLResponse)
def orders_list(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    orders = db.scalars(select(Order).order_by(Order.id.desc()).limit(200)).all()
    return render(request, "admin/orders.html", orders=orders, orders_enabled=settings.orders_enabled,
                  ai_ready=bool(settings.anthropic_api_key), stripe_ready=stripe_pay.configured(settings),
                  mail_ready=mailer.configured())


@router.get("/admin/orders/{order_id}", response_class=HTMLResponse)
def order_admin(order_id: int, request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    order = _order(db, order_id)
    return render(request, "admin/order.html", order=order, svc=SERVICES.get(order.service, {}),
                  inputs=json.loads(order.inputs_json), usage=json.loads(order.usage_json or "{}"),
                  breakdown=json.loads(order.price_breakdown or "{}"), stopped=automation_stopped(db),
                  flash=request.session.pop("flash", ""))


def _back(order_id: int) -> RedirectResponse:
    return RedirectResponse(f"/admin/orders/{order_id}", status_code=303)


@router.post("/admin/orders/{order_id}/quote")
def order_quote(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                net_eur: str = Form(""), note: str = Form(""), owner: Owner = Depends(current_owner),
                db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status not in ("new", "quoted"):
        raise HTTPException(400, "Preis kann nur vor der Zahlung geändert werden.")
    if net_eur.strip():
        try:
            net_cents = int(round(float(net_eur.replace(",", ".")) * 100))
        except ValueError:
            raise HTTPException(400, "Preis ungültig.")
        if not 100 <= net_cents <= 1_000_000:
            raise HTTPException(400, "Preis außerhalb 1–10.000 €.")
        order.net_cents, order.vat_cents, order.gross_cents = pricing.with_vat(net_cents, settings)
    order.owner_note = note.strip()[:2000]
    order.status = "quoted"
    order.quoted_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, owner.email, "order_quoted", f"#{order.id} {pricing.eur(order.gross_cents)}")
    background.add_task(_notify, order.customer_email, f"Ihr Angebot für Auftrag #{order.id}",
                        f"Guten Tag {order.customer_name},\n\nder Preis für Ihren Auftrag steht fest: "
                        f"{pricing.eur(order.gross_cents)} inkl. {settings.vat_pct:g} % USt.\n"
                        f"Hier können Sie bezahlen und den Stand verfolgen:\n{_status_link(order)}")
    return _back(order_id)


@router.post("/admin/orders/{order_id}/reject")
def order_reject(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                 note: str = Form(""), owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status not in ("new", "quoted"):
        raise HTTPException(400, "Bezahlte Aufträge werden nicht hier abgelehnt (Erstattung nur manuell in Stripe).")
    order.status = "rejected"
    order.owner_note = note.strip()[:2000]
    db.commit()
    audit(db, owner.email, "order_rejected", f"#{order.id}")
    background.add_task(_notify, order.customer_email, f"Ihr Auftrag #{order.id}",
                        f"Guten Tag {order.customer_name},\n\nleider können wir diesen Auftrag nicht annehmen."
                        f"{(' ' + order.owner_note) if order.owner_note else ''}\nEs wurde nichts berechnet.")
    return RedirectResponse("/admin/orders", status_code=303)


@router.post("/admin/orders/{order_id}/mark-paid")
def order_mark_paid(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                    owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    """For payments outside Stripe (e.g. bank transfer) and for the owner's own test orders."""
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "quoted":
        raise HTTPException(400, "Nur Aufträge mit Angebot können als bezahlt markiert werden.")
    _mark_paid(db, order, "manuell", owner.email)
    background.add_task(run_order, order.id)
    request.session["flash"] = "Als bezahlt markiert. Felix startet."
    return _back(order_id)


@router.post("/admin/orders/{order_id}/run")
def order_run(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
              owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    if order.status not in ("paid", "failed"):
        raise HTTPException(400, "Nur bezahlte oder fehlgeschlagene Aufträge können gestartet werden.")
    audit(db, owner.email, "order_run_requested", f"#{order.id}")
    background.add_task(run_order, order.id)
    request.session["flash"] = "Felix startet. Seite in ein paar Minuten neu laden."
    return _back(order_id)


@router.post("/admin/orders/{order_id}/result")
def order_save_result(order_id: int, request: Request, csrf: str = Form(""), result_md: str = Form(""),
                      review_minutes: int = Form(0), owner: Owner = Depends(current_owner),
                      db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review":
        raise HTTPException(400, "Nur Ergebnisse in Prüfung können bearbeitet werden.")
    order.result_md = result_md.strip()[:200_000]
    order.review_minutes = max(0, min(int(review_minutes), 24 * 60))
    db.commit()
    audit(db, owner.email, "order_result_edited", f"#{order.id}")
    request.session["flash"] = "Gespeichert."
    return _back(order_id)


@router.post("/admin/orders/{order_id}/deliver")
def order_deliver(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                  owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review" or not order.result_md.strip():
        raise HTTPException(400, "Nur geprüfte Ergebnisse können geliefert werden.")
    order.status = "delivered"
    order.delivered_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, owner.email, "order_delivered", f"#{order.id}")
    background.add_task(_notify, order.customer_email, f"Ihr Ergebnis für Auftrag #{order.id} ist fertig",
                        f"Guten Tag {order.customer_name},\n\nIhr Ergebnis ist fertig und wurde von einem Menschen "
                        f"geprüft. Sie finden es hier, zusammen mit dem Transparenzbericht:\n{_status_link(order)}")
    return _back(order_id)


app.include_router(router)
