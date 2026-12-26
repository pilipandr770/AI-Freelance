"""Order flow: form -> price by code -> owner approves quote -> Stripe -> Felix works -> owner reviews -> client.

Imported at the end of app.main (shares render, CSRF and owner login helpers).
"""
import io
import json
import logging
import secrets
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markdown_it import MarkdownIt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf, templates
from ..models import Order, Owner, Watch, WatchReport
from ..security import decrypt, encrypt
from ..services import audit, automation_stopped
from .. import owner_alerts
from . import mailer, pricing, shop_csv, shop_setup, stripe_pay, uploads, waechter
from .catalog import SERVICES
from .shop_import import EXPORT_FILE, ShopImportError
from .sitecheck import UnsafeURL, normalize_url

log = logging.getLogger("felix.orders")
router = APIRouter()
MAX_ORDERS_PER_HOUR = 30
CONSENTS = ("agb", "datenschutz", "ki", "unternehmer")
STATUS_LABELS = {
    "new": "Eingegangen – Preis wird geprüft", "quoted": "Angebot bereit – bitte bezahlen",
    "paid": "Bezahlt – Felix legt los", "running": "Felix arbeitet", "review": "Ergebnis wird von einem Menschen geprüft",
    "delivered": "Geliefert", "rejected": "Abgelehnt", "failed": "Verzögert – wir kümmern uns",
    "revision": "Änderungswunsch eingegangen",
}
_md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")
templates.env.globals.update(eur=pricing.eur, status_labels=STATUS_LABELS, services=SERVICES)
templates.env.filters["markdown"] = lambda text: _md.render(text or "")


def _order_runners() -> dict:
    """Service key -> callable(inputs) -> (markdown, usage). Tests replace app.state.order_runners."""
    runners = getattr(app.state, "order_runners", None)
    if runners is None:  # each service file brings its own run(inputs, settings)
        runners = {key: (lambda inputs, run=svc["run"]: run(inputs, settings)) for key, svc in SERVICES.items()}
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
        return render(request, "public/leistungen.html", open=_orders_open(request), quotes=quotes,
                      horoskop_price=settings.horoskop_price_cents)
    quote = pricing.quote(SERVICES[service], settings)
    return render(request, "public/auftrag.html", open=_orders_open(request), service=service,
                  svc=SERVICES[service], quote=quote, error="", form={})


FIELD_LIMITS = {"url": 500, "region": 200, "zielgruppe": 500, "wettbewerber": 600, "hinweise": 2000,
                "firma": 200, "inhaber": 200, "vertreten": 200, "anschrift": 400, "kontakt_telefon": 60,
                "kontakt_email": 200, "ustid": 30, "registergericht": 120, "registernummer": 60, "branche": 200,
                "leistungen": 3000, "oeffnungszeiten": 500, "stil": 1000, "farben": 300, "texte": 8000,
                "bestehende_website": 500, "shop_url": 200, "alt_shop_url": 500, "ausschliessen": 300, "api_token": 120, "sortiment": 8000,
                "produkt": 200, "angebot": 5000, "funktionen": 2000, "preis": 200, "zielgruppe_typ": 20, "region_typ": 20,
                "weitere_seiten": 1000, "dokumenttyp": 20, "titel": 200, "zweck": 500, "inhalt": 15000,
                "umfang": 200}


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
    f = {k: str(form.get(k, "")).strip() for k in ("name", "email", "company", *svc["fields"])}

    def again(error: str):
        return render(request, "public/auftrag.html", open=True, service=service, svc=svc,
                      quote=pricing.quote(svc, settings), error=error, form=f)

    if not f["name"] or "@" not in f["email"] or len(f["email"]) > 255:
        return again("Bitte Name und eine gültige E-Mail-Adresse angeben.")
    if any(not f.get(k) for k in svc.get("required", ["url"])):
        return again("Bitte alle Pflichtfelder ausfüllen.")
    export = None  # "Shop-Umzug": a product export instead of (or in addition to) the old shop's address
    if svc.get("csv_upload"):
        item = form.get(svc["csv_upload"])
        if getattr(item, "filename", "") and hasattr(item, "read"):
            try:
                export = shop_csv.parse(await item.read(shop_csv.MAX_BYTES + 1))
            except ShopImportError as exc:
                return again(str(exc))
        elif not f.get("alt_shop_url"):
            return again("Bitte die Adresse des alten Shops angeben oder eine CSV-Datei hochladen.")
    required = list(CONSENTS) + list(svc.get("extra_consents", {}))
    missing = [c for c in required if form.get(f"consent_{c}") != "1"]
    if missing:
        return again("Bitte alle Pflicht-Häkchen setzen.")
    for key, allowed in svc.get("choices", {}).items():
        if f.get(key) and f[key] not in allowed:
            return again("Ungültige Auswahl.")
    secret_field = svc.get("secret_field", "")
    inputs = {k: f[k][:FIELD_LIMITS.get(k, 500)] for k in svc["fields"] if f.get(k) and k != secret_field}
    secret = f.get(secret_field, "") if secret_field else ""
    if "shop_url" in svc["fields"]:
        try:
            inputs["shop_url"] = shop_setup.normalize_shop_url(f["shop_url"], settings.smartshop_domain)
        except shop_setup.PlanError as exc:
            return again(str(exc))
        if not shop_setup.valid_token(secret):
            return again("Der API-Token sieht nicht richtig aus. Er beginnt mit ssk_ und wird im Shop-Admin unter „API-Token“ erstellt.")
    try:
        if "url" in svc["fields"] and f.get("url"):
            inputs["url"] = normalize_url(f["url"])
        if f.get("weitere_seiten") and inputs.get("url"):
            from .a11y import extra_pages
            inputs["weitere_seiten"] = "\n".join(extra_pages(f["weitere_seiten"], inputs["url"]))
        if f.get("bestehende_website"):
            inputs["bestehende_website"] = normalize_url(f["bestehende_website"])
        if f.get("alt_shop_url"):
            inputs["alt_shop_url"] = normalize_url(f["alt_shop_url"])
            if urlparse(inputs["alt_shop_url"]).hostname == urlparse(inputs["shop_url"]).hostname:
                return again("Der alte und der neue Shop müssen verschiedene Adressen haben.")
        if "wettbewerber" in svc["fields"]:
            inputs["wettbewerber"] = [normalize_url(u) for u in f["wettbewerber"].replace(",", "\n").split()
                                      if u.strip()][:2]
    except UnsafeURL as exc:
        return again(str(exc))
    images: list[tuple[str, bytes]] = []
    if svc.get("uploads"):
        for item in form.getlist("bilder"):
            if getattr(item, "filename", "") and hasattr(item, "read"):
                images.append((item.filename, await item.read(uploads.MAX_BYTES + 1)))
        try:
            if len(images) > uploads.MAX_FILES:
                raise uploads.UploadError(f"Höchstens {uploads.MAX_FILES} Bilder.")
            for i, (name, raw) in enumerate(images):
                uploads.process(raw, name, i + 1)  # validate before anything is stored
        except uploads.UploadError as exc:
            return again(str(exc))
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    if db.scalar(select(func.count()).select_from(Order).where(Order.created_at >= hour_ago)) >= MAX_ORDERS_PER_HOUR:
        raise HTTPException(429, "Gerade sind sehr viele Anfragen eingegangen. Bitte später erneut versuchen.")

    q = pricing.quote(svc, settings)
    consents = required + (["case_study"] if form.get("consent_case_study") == "1" else [])
    order = Order(
        token=secrets.token_urlsafe(24), service=service, customer_name=f["name"][:255],
        customer_email=f["email"].lower(), company=f["company"][:255],
        inputs_json=json.dumps(inputs, ensure_ascii=False),
        consents=",".join(consents), est_api_cents=int(round(q.api_eur * 100)), net_cents=q.net_cents,
        vat_cents=q.vat_cents, gross_cents=q.gross_cents, price_breakdown=json.dumps(q.as_dict()),
        secret_enc=encrypt(secret) if secret else "",
    )
    instant = bool(svc.get("instant_pay"))
    if instant:
        order.status, order.quoted_at = "quoted", datetime.now(timezone.utc)
    db.add(order)
    db.commit()
    if export:
        target = uploads.order_dir(order.id)
        target.mkdir(parents=True, exist_ok=True)
        (target / EXPORT_FILE).write_text(json.dumps(export, ensure_ascii=False), encoding="utf-8")
        inputs["export_csv"] = f"{len(export['products'])} Produkte ({export['platform']})"
        order.inputs_json = json.dumps(inputs, ensure_ascii=False)
        db.commit()
    if images:
        inputs["bilder"] = uploads.save_all(order.id, images)
        order.inputs_json = json.dumps(inputs, ensure_ascii=False)
        db.commit()
    subject = inputs.get("url") or inputs.get("shop_url") or inputs.get("firma", "")
    audit(db, "client", "order_created", f"#{order.id} {service} {subject}")
    background.add_task(_notify, order.customer_email, f"Ihr Auftrag #{order.id} bei Felix ist eingegangen",
                        f"Guten Tag {order.customer_name},\n\nIhr Auftrag „{svc['title']}“ ist eingegangen. "
                        + (f"Der Preis beträgt {pricing.eur(order.gross_cents)} ({settings.price_note.rstrip('.')}).\n"
                           "Felix beginnt nach der Zahlung. Hier können Sie bezahlen und den Stand verfolgen:\n"
                           if instant else
                           "Ein Mensch prüft jetzt den Preis. Den Stand sehen Sie jederzeit hier:\n")
                        + f"{_status_link(order)}\n\nBitte bewahren Sie diesen Link auf.")
    background.add_task(_notify, settings.owner_email, f"Neuer Auftrag #{order.id}",
                        f"{svc['title']}\n{subject}\n"
                        + ("Der Kunde kann sofort bezahlen, du musst nichts freigeben.\n" if instant
                           else "Bitte den Preis freigeben.\n")
                        + f"{settings.base_url}/admin/orders/{order.id}")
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
                  files=json.loads(order.files_json or "{}"), watch=_watch_of(db, order),
                  watch_reports=_watch_reports(db, order, sent_only=True),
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
                                             client=getattr(app.state, "stripe_http", None),
                                             service_days=SERVICES[order.service].get("service_days"))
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
        from .. import offers
        handler = offers.stripe_handler(obj.get("metadata") or {})  # own offers (horoscope, …) handle their payments
        if handler:
            handler(db, obj, background)
            return {"ok": True}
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
    owner_alerts.paid(SERVICES.get(order.service, {}).get("title", order.service), order.id, pricing.eur(order.gross_cents),
                      f"{settings.base_url}/admin/orders/{order.id}")


def run_order(order_id: int) -> None:
    """Runs the service for a paid order (or a client's change request) and leaves the draft for review."""
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        if order is None or order.status not in ("paid", "failed", "revision"):
            return
        if automation_stopped(db):
            audit(db, "system", "order_run_blocked", f"#{order_id}: Stopp-Schalter aktiv")
            return
        inputs = json.loads(order.inputs_json)
        inputs["_order_id"] = order.id
        files = json.loads(order.files_json or "{}")
        if order.revision_note and files.get("_docs"):
            inputs["_revision"] = {"feedback": order.revision_note, "document": files["_docs"][0]["name"],
                                   "round": order.revisions_used + 1}
        elif order.revision_note and files:
            inputs["_revision"] = {"feedback": order.revision_note, "index_html": files.get("index.html", ""),
                                   "style_css": files.get("style.css", "")}
        if order.secret_enc:  # only in memory for this run, never written back to inputs_json
            inputs["_secret"] = decrypt(order.secret_enc)
        order.status = "running"
        order.error = ""
        db.commit()
        audit(db, "agent", "order_started", f"#{order_id}" + (" (Änderung)" if "_revision" in inputs else ""))
        try:
            out = _order_runners()[order.service](inputs)
        except Exception as exc:
            order.status = "failed"
            order.error = f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()
            audit(db, "agent", "order_failed", f"#{order_id}: {order.error[:300]}")
            owner_alerts.failed(SERVICES.get(order.service, {}).get("title", order.service), order_id,
                                f"{settings.base_url}/admin/orders/{order_id}")
            return
        report, usage = out[0], out[1]
        if len(out) > 2 and "_plan" in out[2]:
            order.plan_json = json.dumps({"plan": out[2]["_plan"], "presets": out[2].get("_presets", {}),
                                          "limits": out[2].get("_limits")}, ensure_ascii=False)
            if out[2].get("_bilder"):  # images the service fetched itself (Shop-Umzug) behave like uploads
                order.inputs_json = json.dumps({**json.loads(order.inputs_json), "bilder": out[2]["_bilder"]},
                                               ensure_ascii=False)
        elif len(out) > 2:
            order.files_json = json.dumps(out[2], ensure_ascii=False)
        previous = json.loads(order.usage_json or "{}")
        if previous.get("api_cost_usd") and "_revision" in inputs:  # the transparency report shows the total
            usage["previous_runs_cost_usd"] = round(previous.get("api_cost_usd", 0) + previous.get("previous_runs_cost_usd", 0), 4)
        order.result_md = report
        order.usage_json = json.dumps(usage, ensure_ascii=False)
        order.status = "review"
        db.commit()
        audit(db, "agent", "order_draft_ready", f"#{order_id} API {usage.get('api_cost_eur', 0):.2f} €")
        _notify(settings.owner_email, f"Auftrag #{order_id}: Ergebnis zur Prüfung",
                f"{settings.base_url}/admin/orders/{order_id}")
        owner_alerts.telegram(f"Auftrag #{order_id}: Ergebnis zur Prüfung\n{settings.base_url}/admin/orders/{order_id}")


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
                  files=json.loads(order.files_json or "{}"),
                  plan=json.loads(order.plan_json).get("plan") if order.plan_json else None,
                  watch=_watch_of(db, order), watch_reports=_watch_reports(db, order),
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
    else:
        net_cents = order.net_cents
    # always recomputed: the VAT setting may have changed since the order came in
    order.net_cents, order.vat_cents, order.gross_cents = pricing.with_vat(net_cents, settings)
    order.owner_note = note.strip()[:2000]
    order.status = "quoted"
    order.quoted_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, owner.email, "order_quoted", f"#{order.id} {pricing.eur(order.gross_cents)}")
    background.add_task(_notify, order.customer_email, f"Ihr Angebot für Auftrag #{order.id}",
                        f"Guten Tag {order.customer_name},\n\nder Preis für Ihren Auftrag steht fest: "
                        f"{pricing.eur(order.gross_cents)} {settings.price_note}\n"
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
    order.secret_enc = ""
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
    if order.status not in ("paid", "failed", "revision"):
        raise HTTPException(400, "Nur bezahlte, fehlgeschlagene oder zu ändernde Aufträge können gestartet werden.")
    audit(db, owner.email, "order_run_requested", f"#{order.id}")
    background.add_task(run_order, order.id)
    request.session["flash"] = "Felix startet. Seite in ein paar Minuten neu laden."
    return _back(order_id)


@router.post("/admin/orders/{order_id}/result")
def order_save_result(order_id: int, request: Request, csrf: str = Form(""), result_md: str = Form(""),
                      review_minutes: int = Form(0), index_html: str = Form(""), style_css: str = Form(""),
                      owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review":
        raise HTTPException(400, "Nur Ergebnisse in Prüfung können bearbeitet werden.")
    files = json.loads(order.files_json or "{}")
    if files and index_html.strip():
        from .landing import sanitize, sanitize_css  # owner edits follow the same rules as Felix
        files["index.html"] = sanitize(index_html.replace("\r\n", "\n"))[0]
        files["style.css"] = sanitize_css(style_css.replace("\r\n", "\n"))[0]
        order.files_json = json.dumps(files, ensure_ascii=False)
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
    if order.plan_json and order.applied_at is None:
        raise HTTPException(400, "Erst den Plan im Shop anwenden, dann liefern.")
    order.status = "delivered"
    order.secret_enc = ""  # the client's shop token is deleted on delivery
    order.delivered_at = datetime.now(timezone.utc)
    order.revision_note = ""
    db.commit()
    audit(db, owner.email, "order_delivered", f"#{order.id}")
    if order.service == "website-waechter" and waechter.start_watch(db, order):
        audit(db, owner.email, "watch_started", f"#{order.id}")
    background.add_task(_notify, order.customer_email, f"Ihr Ergebnis für Auftrag #{order.id} ist fertig",
                        f"Guten Tag {order.customer_name},\n\nIhr Ergebnis ist fertig und wurde von einem Menschen "
                        f"geprüft. Sie finden es hier, zusammen mit dem Transparenzbericht:\n{_status_link(order)}")
    return _back(order_id)


# ---------------------------------------------------------------- SmartShop setup: plan review and apply

@router.post("/admin/orders/{order_id}/plan")
def order_save_plan(order_id: int, request: Request, csrf: str = Form(""), plan_json: str = Form(""),
                    owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review" or not order.plan_json or order.applied_at is not None:
        raise HTTPException(400, "Der Plan kann nur vor dem Anwenden bearbeitet werden.")
    stored = json.loads(order.plan_json)
    n_images = len(json.loads(order.inputs_json).get("bilder", []))
    try:
        plan = shop_setup.validate_plan(json.loads(plan_json), n_images, stored.get("presets"),
                                        limits=stored.get("limits"))
    except (ValueError, shop_setup.PlanError) as exc:
        request.session["flash"] = f"Plan nicht gespeichert: {exc}"
        return _back(order_id)
    order.plan_json = json.dumps({"plan": plan, "presets": stored.get("presets", {}), "limits": stored.get("limits")},
                                     ensure_ascii=False)
    db.commit()
    audit(db, owner.email, "order_plan_edited", f"#{order.id}")
    request.session["flash"] = "Plan gespeichert."
    return _back(order_id)


def apply_order(order_id: int, shop: shop_setup.ShopClient | None = None) -> None:
    """Sends the owner-approved plan to the client's shop. Runs once per order."""
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        if order is None or order.status != "review" or not order.plan_json or order.applied_at is not None:
            return
        if automation_stopped(db):
            audit(db, "system", "order_apply_blocked", f"#{order_id}: Stopp-Schalter aktiv")
            return
        if not order.secret_enc:
            order.error = "Kein API-Token mehr vorhanden."
            db.commit()
            return
        order.applied_at = datetime.now(timezone.utc)  # set first: never apply twice, even after a crash
        db.commit()
        inputs = json.loads(order.inputs_json)
        inputs["_order_id"] = order.id
        plan = json.loads(order.plan_json)["plan"]
        try:
            factory = getattr(app.state, "shop_client_factory", shop_setup.ShopClient)  # tests inject a fake
            shop = shop or factory(inputs["shop_url"], decrypt(order.secret_enc))
            log_ = shop_setup.apply(plan, inputs, shop)
        except Exception as exc:
            order.error = f"Anwenden fehlgeschlagen: {type(exc).__name__}: {exc}"[:2000]
            db.commit()
            audit(db, "agent", "order_apply_failed", f"#{order_id}: {order.error[:300]}")
            return
        notes = f"\n\n{plan['hinweise']}" if plan.get("hinweise") else ""
        order.result_md = shop_setup.apply_report(log_) + notes
        order.error = "; ".join(log_.failed)[:2000]
        db.commit()
        audit(db, "agent", "order_applied", f"#{order_id}: {len(log_.done)} ok, {len(log_.failed)} Fehler")


@router.post("/admin/orders/{order_id}/apply")
def order_apply(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    if order.status != "review" or not order.plan_json or order.applied_at is not None:
        raise HTTPException(400, "Nur ein geprüfter, noch nicht angewendeter Plan kann angewendet werden.")
    audit(db, owner.email, "order_apply_requested", f"#{order.id}")
    background.add_task(apply_order, order.id)
    request.session["flash"] = "Plan wird im Shop angewendet. Seite in einer Minute neu laden."
    return _back(order_id)


# ---------------------------------------------------------------- generated websites: preview, download, change request

SITE_CSP = ("sandbox allow-same-origin; default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
SITE_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".webp": "image/webp"}


def _site_file(order: Order, path: str) -> Response:
    files = json.loads(order.files_json or "{}")
    if "index.html" not in files and not path.startswith("img/"):
        raise HTTPException(404)
    if path.startswith("img/"):
        body = uploads.read(order.id, path[4:])
    else:
        body = files.get(path or "index.html")
        body = body.encode() if body is not None else None
    if body is None:
        raise HTTPException(404)
    ext = "." + path.rsplit(".", 1)[-1] if "." in path else ".html"
    return Response(body, media_type=SITE_TYPES.get(ext, "application/octet-stream"),
                    headers={"Content-Security-Policy": SITE_CSP, "X-Frame-Options": "SAMEORIGIN",
                             "X-Robots-Tag": "noindex", "Cache-Control": "no-store"})


def _site_zip(order: Order) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in json.loads(order.files_json or "{}").items():
            z.writestr(name, content)
        for im in json.loads(order.inputs_json).get("bilder", []):
            raw = uploads.read(order.id, im["name"])
            if raw:
                z.writestr(f"img/{im['name']}", raw)
    return buf.getvalue()


@router.get("/auftrag/{token}/website/{path:path}")
def client_site(token: str, path: str, db: Session = Depends(get_db)):
    order = _by_token(db, token)
    if order.status != "delivered":
        raise HTTPException(404)
    return _site_file(order, path)


@router.get("/auftrag/{token}/website.zip")
def client_site_zip(token: str, db: Session = Depends(get_db)):
    order = _by_token(db, token)
    if order.status != "delivered" or "index.html" not in json.loads(order.files_json or "{}"):
        raise HTTPException(404)
    return Response(_site_zip(order), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="website-auftrag-{order.id}.zip"'})


@router.post("/auftrag/{token}/aenderung")
def client_revision(token: str, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                    feedback: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    allowed = SERVICES.get(order.service, {}).get("revisions", 0)
    if order.status != "delivered" or order.revisions_used >= allowed:
        raise HTTPException(400, "Für diesen Auftrag ist keine Änderung mehr möglich.")
    if len(feedback.strip()) < 10:
        raise HTTPException(400, "Bitte beschreiben Sie, was geändert werden soll.")
    order.revision_note = feedback.strip()[:3000]
    order.revisions_used += 1
    order.status = "revision"
    db.commit()
    audit(db, "client", "order_revision_requested", f"#{order.id}")
    background.add_task(_notify, settings.owner_email, f"Auftrag #{order.id}: Änderungswunsch",
                        f"{settings.base_url}/admin/orders/{order.id}")
    return RedirectResponse(f"/auftrag/{order.token}", status_code=303)


# ---------------------------------------------------------------- generated documents: download, owner replacement

def _doc_response(order: Order, name: str) -> Response:
    from .documents import mime_for, read_doc
    listed = {d["name"] for d in json.loads(order.files_json or "{}").get("_docs", [])}
    body = read_doc(order.id, name) if name in listed else None
    if body is None:
        raise HTTPException(404)
    return Response(body, media_type=mime_for(name),
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff",
                             "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@router.get("/auftrag/{token}/dokument/{name}")
def client_document(token: str, name: str, db: Session = Depends(get_db)):
    order = _by_token(db, token)
    if order.status != "delivered":
        raise HTTPException(404)
    return _doc_response(order, name)


@router.get("/admin/orders/{order_id}/dokument/{name}")
def admin_document(order_id: int, name: str, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    return _doc_response(_order(db, order_id), name)


@router.post("/admin/orders/{order_id}/dokument")
async def admin_document_replace(order_id: int, request: Request, owner: Owner = Depends(current_owner),
                                 db: Session = Depends(get_db)):
    """The owner fixes the file in PowerPoint/Word/Excel and uploads the corrected version before delivery."""
    from .documents import MAX_FILE_BYTES, DocumentError, docs_dir, inspect_file
    form = await request.form()
    require_csrf(request, str(form.get("csrf", "")))
    order = _order(db, order_id)
    files = json.loads(order.files_json or "{}")
    docs = files.get("_docs", [])
    name = str(form.get("name", ""))
    item = form.get("datei")
    if order.status != "review" or name not in {d["name"] for d in docs} or not hasattr(item, "read"):
        raise HTTPException(400, "Nur Dateien in Prüfung können ersetzt werden.")
    data = await item.read(MAX_FILE_BYTES + 1)
    if not str(getattr(item, "filename", "")).lower().endswith(name.rsplit(".", 1)[-1]):
        request.session["flash"] = "Bitte eine Datei mit derselben Endung hochladen."
        return _back(order_id)
    try:
        info = inspect_file(name, data)
    except DocumentError as exc:
        request.session["flash"] = f"Nicht ersetzt: {exc}"
        return _back(order_id)
    (docs_dir(order.id) / name).write_bytes(data)
    for d in docs:
        if d["name"] == name:
            d.clear()
            d.update({"name": name, "size": len(data), "edited_by_owner": True, **info})
    order.files_json = json.dumps(files, ensure_ascii=False)
    db.commit()
    audit(db, owner.email, "order_document_replaced", f"#{order.id} {name}")
    request.session["flash"] = f"{name} ersetzt."
    return _back(order_id)


# ---------------------------------------------------------------- Website-Wächter: monthly reports

def _watch_of(db: Session, order: Order) -> Watch | None:
    return db.scalar(select(Watch).where(Watch.order_id == order.id))


def _watch_reports(db: Session, order: Order, sent_only: bool = False) -> list[WatchReport]:
    watch = _watch_of(db, order)
    if watch is None:
        return []
    q = select(WatchReport).where(WatchReport.watch_id == watch.id)
    if sent_only:
        q = q.where(WatchReport.status == "sent")
    return list(db.scalars(q.order_by(WatchReport.number.desc())).all())


def _watch_notify(order: Order, number: int, alerts: int) -> None:
    flag = "❗ " if alerts else ""
    _notify(settings.owner_email, f"{flag}Wächter #{order.id}: Prüfung {number} zur Freigabe",
            f"{alerts} Warnung(en).\n{settings.base_url}/admin/orders/{order.id}")


def run_watches() -> int:
    return waechter.run_due(SessionLocal, notify=_watch_notify, stopped=automation_stopped)


def _report(db: Session, order_id: int, report_id: int) -> tuple[Order, WatchReport]:
    order = _order(db, order_id)
    watch = _watch_of(db, order)
    rep = db.get(WatchReport, report_id)
    if watch is None or rep is None or rep.watch_id != watch.id:
        raise HTTPException(404)
    return order, rep


@router.post("/admin/orders/{order_id}/waechter/{report_id}")
def watch_report_action(order_id: int, report_id: int, request: Request, background: BackgroundTasks,
                        csrf: str = Form(""), action: str = Form(""), report_md: str = Form(""),
                        owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order, rep = _report(db, order_id, report_id)
    if rep.status != "review" or action not in ("send", "skip", "save"):
        raise HTTPException(400, "Dieser Bericht ist schon erledigt.")
    if report_md.strip():
        rep.report_md = report_md.strip()[:100_000]
    if action == "send":
        rep.status, rep.sent_at = "sent", datetime.now(timezone.utc)
        background.add_task(_notify, order.customer_email, f"Website-Wächter: Prüfung {rep.number} für Auftrag #{order.id}",
                            f"Guten Tag {order.customer_name},\n\nFelix hat Ihre Website erneut geprüft"
                            f"{' und etwas gefunden, das Sie sich bald ansehen sollten' if rep.alerts else ''}. "
                            f"Den Bericht finden Sie hier:\n{_status_link(order)}")
    elif action == "skip":
        rep.status = "skipped"
    db.commit()
    audit(db, owner.email, f"watch_report_{action}", f"#{order.id} Prüfung {rep.number}")
    request.session["flash"] = {"send": "An den Kunden gesendet.", "skip": "Nicht gesendet.", "save": "Gespeichert."}[action]
    return _back(order_id)


@router.post("/admin/orders/{order_id}/waechter-jetzt")
def watch_run_now(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                  owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    """Brings the next scheduled check forward (it still counts as one of the paid checks)."""
    require_csrf(request, csrf)
    order = _order(db, order_id)
    watch = _watch_of(db, order)
    if watch is None or not watch.active:
        raise HTTPException(400, "Kein aktiver Wächter.")
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    watch.next_run_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, owner.email, "watch_run_now", f"#{order.id}")
    background.add_task(run_watches)
    request.session["flash"] = "Prüfung läuft. Seite in einer Minute neu laden."
    return _back(order_id)


@router.get("/admin/orders/{order_id}/website/{path:path}")
def admin_site(order_id: int, path: str, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    return _site_file(_order(db, order_id), path)


app.include_router(router)


def _start_watch_scheduler() -> None:
    if settings.watch_scheduler:
        waechter.Scheduler(SessionLocal, _watch_notify, automation_stopped).start()


app.router.on_startup.append(_start_watch_scheduler)
