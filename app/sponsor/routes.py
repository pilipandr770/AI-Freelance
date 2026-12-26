"""Sponsored posts: a business buys a labelled advertising post on Felix's accounts.

Form -> Stripe (paid first) -> text from the client or written by Felix (Claude) -> the owner checks it ->
approved drafts (always with the "Anzeige" label in the first line) that the owner schedules like any other draft.
Nothing is published without the owner; a rejected order is refunded by the owner in Stripe (Felix has no access).

Imported by app.offers.mount() at the end of app.main. Closed on the public site until SPONSOR_ENABLED=true.
"""
import json
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import owner_alerts
from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf
from ..models import Connection, Draft, Owner, SponsorOrder
from ..orders import claude_run, mailer, pricing, stripe_pay, uploads
from ..services import audit, automation_stopped

log = logging.getLogger("felix.sponsor")
router = APIRouter()

CONSENT_VERSION = "2026-12-23"
CONSENTS = {
    "unternehmer": "Ich bestelle als Unternehmer (§ 14 BGB) für mein Geschäft, nicht als Verbraucher.",
    "agb": "Ich habe die Bedingungen gelesen und akzeptiere sie, auch dass der Post als „Anzeige“ gekennzeichnet wird.",
    "datenschutz": "Ich habe die Datenschutzerklärung gelesen.",
    "rechte": "Ich besitze alle Rechte an Text, Bildern und Logos, die ich einreiche, oder habe die Erlaubnis dazu. "
              "Alle Angaben im Post sind wahr und belegbar.",
    "themen": "Mein Post enthält keine verbotenen Inhalte (Politik und Wahlwerbung, Heilversprechen, Glücksspiel, "
              "Erwachseneninhalte, Krypto-Anlageversprechen, Waffen, Täuschung, Angriffe auf Dritte).",
    "pruefung": "Mir ist klar, dass ein Mensch jeden Post vor der Veröffentlichung prüft und ablehnen kann. "
                "Dann erhalte ich den vollen Preis zurück.",
}
MODES = {"own": "Ich liefere Text (und Bilder) selbst", "felix": "Felix schreibt den Text nach meinem Briefing"}
NETWORKS = {"facebook": "Facebook", "instagram": "Instagram", "threads": "Threads", "x": "X", "linkedin": "LinkedIn"}
# quantity -> discount in percent. Change here; the base prices come from SPONSOR_PRICE_*_CENTS.
PACKS = {1: 0, 3: 10, 5: 15}
LABEL = "Anzeige · Gesponsert von {company}"
# Networks where Felix may publish a sponsored post on its own. Meta (Facebook, Instagram, Threads) and LinkedIn require the
# platform's own paid-partnership label for paid organic posts; Felix cannot set it through the publishing API, so these
# are posted by the owner by hand with the label. Extend with SPONSOR_AUTO_NETWORKS=x,facebook once an API way is verified.
AUTO_NETWORKS = tuple(n.strip() for n in (os.environ.get("SPONSOR_AUTO_NETWORKS") or "x").split(",") if n.strip())
NETWORK_LIMITS = {"x": 280, "threads": 500, "instagram": 2200, "facebook": 5000, "linkedin": 3000}
X_LINK_CHARS = 25  # X counts every link as 23 characters, plus the blank line before it
LIMITS = {"name": 120, "email": 255, "company": 120, "brief": 2000, "link": 500}
MAX_IMAGES = 2
MAX_ORDERS_PER_HOUR = 10
DOCS_DIR = "sponsor"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,60}\.webp$")


def total_cents(mode: str, quantity: int) -> int:
    """Price of the whole order in cents (Kleinunternehmer: no VAT line; otherwise the price is gross)."""
    unit = settings.sponsor_price_felix_cents if mode == "felix" else settings.sponsor_price_own_cents
    return int(round(unit * quantity * (100 - PACKS[quantity]) / 100))


def label_for(company: str) -> str:
    return LABEL.format(company=company.strip())


def max_text_chars(networks: list[str], company: str, link: str) -> int:
    """How many characters of the client's text fit once the label (and the link) are added, in the tightest network."""
    room = []
    for n in networks:
        extra = len(label_for(company)) + 2 + ((X_LINK_CHARS if n == "x" else len(link) + 2) if link else 0)
        room.append(NETWORK_LIMITS[n] - extra)
    return max(0, min(room)) if room else 0


def compose(order: SponsorOrder) -> str:
    """The text of the post: the advertising label always comes first, the owner cannot forget it."""
    text = f"{label_for(order.company)}\n\n{order.final_text.strip()}"
    return f"{text}\n\n{order.link_url}" if order.link_url else text


def _open(request: Request) -> bool:
    return settings.sponsor_enabled or bool(request.session.get("owner_id"))


def _by_token(db: Session, token: str) -> SponsorOrder:
    order = db.scalar(select(SponsorOrder).where(SponsorOrder.token == token[:64]))
    if order is None:
        raise HTTPException(404)
    return order


def _split_price(gross: int) -> tuple[int, int, int]:
    if settings.kleinunternehmer:
        return gross, 0, gross
    vat = int(round(gross - gross / (1 + settings.vat_rate / 100)))
    return gross - vat, vat, gross


def _notify(to: str, subject: str, body: str) -> None:
    try:
        mailer.send(to, subject, body)
    except Exception as exc:  # e-mail must never break the flow
        log.warning("mail failed: %s", type(exc).__name__)


def image_dir(order_id: int) -> Path:
    return Path(settings.data_dir) / DOCS_DIR / str(int(order_id))


def image_url(order: SponsorOrder, name: str) -> str:
    return f"{settings.base_url}/werbung/bild/{order.token}/{name}"


def _price_table() -> dict:
    return {m: {q: pricing.eur(total_cents(m, q)) for q in PACKS} for m in MODES}


def _form_ctx(**extra) -> dict:
    return {"open": True, "error": "", "form": {}, "modes": MODES, "networks": NETWORKS, "packs": PACKS,
            "consents": CONSENTS, "prices": _price_table(), "max_images": MAX_IMAGES, "auto": AUTO_NETWORKS, **extra}


# ---------------------------------------------------------------- public

@router.get("/werbung", response_class=HTMLResponse)
def form_page(request: Request):
    return render(request, "public/sponsor.html", **_form_ctx(open=_open(request), selected=["facebook", "threads"]))


@router.get("/werbung/bedingungen", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "public/sponsor_bedingungen.html", prices=_price_table(), packs=PACKS,
                  version=CONSENT_VERSION, label=label_for("Ihr Unternehmen"), modes=MODES)


@router.post("/werbung")
async def submit(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    require_csrf(request, str(form.get("csrf", "")))
    if not _open(request):
        raise HTTPException(403, "Sponsoren-Posts sind noch nicht freigeschaltet.")
    if form.get("website_hp"):
        return RedirectResponse("/werbung", status_code=303)
    f = {k: str(form.get(k, "")).strip() for k in ("mode", "name", "email", "company", "brief", "link", "quantity")}
    nets = [n for n in NETWORKS if form.get(f"net_{n}") == "1"]

    def again(error: str, status: int = 200):
        r = render(request, "public/sponsor.html", **_form_ctx(error=error, form=f, selected=nets))
        r.status_code = status
        return r

    try:
        qty = int(f["quantity"] or 1)
    except ValueError:
        qty = 0
    if f["mode"] not in MODES or qty not in PACKS or not nets:
        return again("Bitte Variante, Anzahl und mindestens ein Netzwerk wählen.")
    if not f["name"] or "@" not in f["email"] or not f["company"] or any(len(f[k]) > LIMITS[k] for k in LIMITS):
        return again("Bitte Name, Firma und eine gültige E-Mail-Adresse angeben.")
    if f["link"] and not f["link"].startswith("https://"):
        return again("Der Link muss mit https:// beginnen.")
    if len(f["brief"]) < 20:
        return again("Bitte den Text bzw. das Briefing etwas ausführlicher schreiben (mindestens 20 Zeichen).")
    if f["mode"] == "own":
        room = max_text_chars(nets, f["company"], f["link"])
        if len(f["brief"]) > room:
            return again(f"Der Text ist für die gewählten Netzwerke zu lang: höchstens {room} Zeichen "
                         "(die Kennzeichnung „Anzeige“ und der Link zählen mit; X ist am kürzesten).")
    if any(form.get(f"consent_{c}") != "1" for c in CONSENTS):
        return again("Bitte alle Pflicht-Häkchen setzen.")
    if "instagram" in nets and not [u for u in form.getlist("images") if getattr(u, "filename", "")]:
        return again("Instagram braucht mindestens ein Bild. Bitte ein Bild hochladen oder Instagram abwählen.")
    if not stripe_pay.configured(settings):
        return again("Die Online-Zahlung ist noch nicht eingerichtet.", 503)
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    if db.scalar(select(func.count()).select_from(SponsorOrder).where(SponsorOrder.created_at >= hour_ago)) >= MAX_ORDERS_PER_HOUR:
        raise HTTPException(429, "Gerade sind sehr viele Anfragen eingegangen. Bitte später erneut versuchen.")
    files = []
    for up in form.getlist("images")[:MAX_IMAGES + 1]:
        if getattr(up, "filename", ""):
            files.append((up.filename, await up.read()))
    gross = total_cents(f["mode"], qty)
    net, vat, gross = _split_price(gross)
    order = SponsorOrder(token=secrets.token_urlsafe(24), mode=f["mode"], customer_name=f["name"],
                         customer_email=f["email"].lower(), company=f["company"], quantity=qty, networks=",".join(nets),
                         brief=f["brief"], link_url=f["link"], final_text=f["brief"] if f["mode"] == "own" else "",
                         consents=",".join(CONSENTS), consent_text_version=CONSENT_VERSION,
                         net_cents=net, vat_cents=vat, gross_cents=gross)
    db.add(order)
    db.flush()
    try:
        order.images_json = json.dumps(_save_images(order.id, files))
    except uploads.UploadError as exc:
        db.rollback()
        return again(str(exc))
    db.commit()
    audit(db, "client", "sponsor_created", f"#{order.id} {f['mode']} x{qty} {','.join(nets)}")
    return _to_checkout(db, order)


def _save_images(order_id: int, files: list[tuple[str, bytes]]) -> list[dict]:
    if len(files) > MAX_IMAGES:
        raise uploads.UploadError(f"Höchstens {MAX_IMAGES} Bilder.")
    target = image_dir(order_id)
    meta = []
    for i, (name, raw) in enumerate(files, 1):
        fname, data, (w, h) = uploads.process(raw, name, i)
        target.mkdir(parents=True, exist_ok=True)
        (target / fname).write_bytes(data)
        meta.append({"name": fname, "width": w, "height": h})
    return meta


def _to_checkout(db: Session, order: SponsorOrder):
    try:
        session = stripe_pay.create_checkout(
            settings, order_id=order.id, token=order.token, title="Sponsoren-Post", gross_cents=order.gross_cents,
            email=order.customer_email, client=getattr(app.state, "stripe_http", None), meta_key="sponsor_id",
            path="werbung", service_days=14,
            product_name=f"Felix KI: Sponsoren-Post x{order.quantity} (Bestellung #{order.id})")
    except stripe_pay.StripeError as exc:
        audit(db, "system", "stripe_error", f"sponsor #{order.id}: {exc}")
        raise HTTPException(502, "Zahlung konnte nicht gestartet werden. Bitte später erneut versuchen.")
    order.stripe_session_id = session["id"]
    db.commit()
    return RedirectResponse(session["url"], status_code=303)


STATUS_TEXT = {
    "new": "Die Zahlung ist noch offen.",
    "paid": "Danke, die Zahlung ist da. Wir bereiten Ihren Post vor.",
    "running": "Felix schreibt gerade den Text.",
    "review": "Ein Mensch prüft jetzt Ihren Post. Sie hören von uns, sobald er freigegeben ist.",
    "approved": "Ihr Post ist freigegeben und wird zu den vereinbarten Zeiten veröffentlicht.",
    "failed": "Es gab ein technisches Problem. Wir kümmern uns darum und melden uns.",
    "rejected": "Der Post wurde nicht freigegeben. Der volle Preis wird erstattet.",
}


@router.get("/werbung/{token}", response_class=HTMLResponse)
def status_page(token: str, request: Request, bezahlt: str = "", db: Session = Depends(get_db)):
    order = _by_token(db, token)
    return render(request, "public/sponsor_status.html", order=order, price=pricing.eur(order.gross_cents),
                  info=STATUS_TEXT.get(order.status, ""), just_paid=bool(bezahlt), preview=compose(order) if order.final_text else "",
                  nets=[NETWORKS[n] for n in order.networks.split(",") if n in NETWORKS])


@router.post("/werbung/{token}/bezahlen")
def pay_again(token: str, request: Request, csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    if order.status != "new":
        raise HTTPException(400, "Diese Bestellung kann gerade nicht bezahlt werden.")
    return _to_checkout(db, order)


@router.get("/werbung/bild/{token}/{name}")
def public_image(token: str, name: str, db: Session = Depends(get_db)):
    """Meta, Threads, X and LinkedIn fetch the image by URL; only for orders that are approved."""
    order = _by_token(db, token)
    path = image_dir(order.id) / name
    if order.status != "approved" or order.erased_at or not NAME_RE.match(name) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "public, max-age=86400",
                                                                "X-Robots-Tag": "noindex"})


# ---------------------------------------------------------------- payment and text

def mark_paid(db: Session, order: SponsorOrder, ref: str, actor: str, background: BackgroundTasks | None = None) -> None:
    order.status = "paid"
    order.paid_at = datetime.now(timezone.utc)
    order.payment_ref = ref[:255]
    db.commit()
    audit(db, actor, "sponsor_paid", f"#{order.id} {pricing.eur(order.gross_cents)}")
    owner_alerts.paid("Sponsoren-Post", order.id, pricing.eur(order.gross_cents), f"{settings.base_url}/admin/sponsor/{order.id}")
    if order.mode == "felix":
        if background is not None:
            background.add_task(run_text, order.id)
    else:
        _to_review(db, order)


def _to_review(db: Session, order: SponsorOrder) -> None:
    order.status = "review"
    db.commit()
    _notify(settings.owner_email, f"Sponsoren-Post #{order.id}: zur Prüfung", f"{settings.base_url}/admin/sponsor/{order.id}")
    owner_alerts.telegram(f"Sponsoren-Post #{order.id}: zur Prüfung\n{settings.base_url}/admin/sponsor/{order.id}")


def handle_stripe_event(db: Session, obj: dict, background: BackgroundTasks) -> None:
    """Called by the shared /stripe/webhook for sessions that carry sponsor_id metadata."""
    order_id = int((obj.get("metadata") or {}).get("sponsor_id") or 0)
    order = db.get(SponsorOrder, order_id)
    if order and obj.get("payment_status") == "paid" and order.status == "new" \
            and obj.get("id") == order.stripe_session_id and obj.get("amount_total") == order.gross_cents:
        mark_paid(db, order, str(obj.get("payment_intent") or obj.get("id")), "stripe", background)
    elif order:
        audit(db, "stripe", "webhook_ignored", f"sponsor #{order_id} status={order.status} pay={obj.get('payment_status')}")


SYSTEM = (
    "Du schreibst einen kurzen Werbe-Post für Social Media auf Deutsch (außer das Briefing ist in einer anderen "
    "Sprache, dann in dieser). Du bist Felix, ein KI-Agent, aber der Post spricht für das Unternehmen des Kunden. "
    "Regeln: nur Fakten aus dem Briefing, nichts erfinden (keine Zahlen, Preise, Zertifikate, Testergebnisse oder "
    "Kundenzitate, die nicht im Briefing stehen); keine Heilversprechen, keine Garantien, keine Angriffe auf "
    "Wettbewerber; kein Wort „Anzeige“ und keine Firmenkennzeichnung schreiben (die setzt das System davor); "
    "keinen Link in den Text schreiben (wird angehängt); höchstens zwei Emojis; zwei bis vier Hashtags am Ende. "
    "Gib nur den Post-Text aus, ohne Einleitung und ohne Anführungszeichen."
)


def run_text(order_id: int) -> None:
    """Felix writes the post from the brief (one Claude call), then the owner checks it."""
    with SessionLocal() as db:
        order = db.get(SponsorOrder, order_id)
        if order is None or order.status not in ("paid", "failed"):
            return
        if automation_stopped(db):
            order.status, order.error = "failed", "Stopp-Schalter aktiv."
            db.commit()
            return
        order.status, order.error = "running", ""
        db.commit()
        nets = [n for n in order.networks.split(",") if n in NETWORKS]
        room = max_text_chars(nets, order.company, order.link_url)
        prompt = (f"Firma: {order.company}\nNetzwerke: {', '.join(NETWORKS[n] for n in nets)}\n"
                  f"Höchstlänge des Textes: {room} Zeichen (inklusive Hashtags).\n\nBriefing des Kunden:\n{order.brief}")
        try:
            client = getattr(app.state, "sponsor_claude", None)
            text, cost = claude_run.write_report(SYSTEM, prompt, settings, client=client, max_tokens=2000, task="sponsor")
        except Exception as exc:  # any failure goes to the owner, not into a crash
            log.exception("sponsor text #%s failed", order_id)
            order.status, order.error = "failed", f"{type(exc).__name__}: {exc}"[:1000]
            db.commit()
            audit(db, "agent", "sponsor_failed", f"#{order.id}: {order.error[:200]}")
            _notify(settings.owner_email, f"Sponsoren-Post #{order.id}: Fehler", f"{settings.base_url}/admin/sponsor/{order.id}")
            owner_alerts.failed("Sponsoren-Post", order.id, f"{settings.base_url}/admin/sponsor/{order.id}", mail=False)
            return
        order.final_text = text.strip()
        order.cost_json = json.dumps(cost, ensure_ascii=False)
        if len(order.final_text) > room:  # the owner shortens it; a cut text would be worse
            order.error = f"Text ist {len(order.final_text)} Zeichen lang, erlaubt sind {room}. Bitte vor der Freigabe kürzen."
        audit(db, "agent", "sponsor_text_ready", f"#{order.id}")
        _to_review(db, order)


# ---------------------------------------------------------------- admin

def _order(db: Session, order_id: int) -> SponsorOrder:
    order = db.get(SponsorOrder, order_id)
    if order is None:
        raise HTTPException(404)
    return order


def _back(order_id: int) -> RedirectResponse:
    return RedirectResponse(f"/admin/sponsor/{order_id}", status_code=303)


@router.get("/admin/sponsor", response_class=HTMLResponse)
def admin_list(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    orders = db.scalars(select(SponsorOrder).order_by(SponsorOrder.id.desc()).limit(100)).all()
    return render(request, "admin/sponsor.html", orders=orders, enabled=settings.sponsor_enabled,
                  stripe_ready=stripe_pay.configured(settings), price_own=pricing.eur(settings.sponsor_price_own_cents),
                  price_felix=pricing.eur(settings.sponsor_price_felix_cents), packs=PACKS, modes=MODES)


@router.get("/admin/sponsor/{order_id}", response_class=HTMLResponse)
def admin_detail(order_id: int, request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    order = _order(db, order_id)
    drafts = [int(i) for i in order.draft_ids.split(",") if i]
    return render(request, "admin/sponsor_order.html", order=order, modes=MODES, nets=[NETWORKS[n] for n in order.networks.split(",") if n in NETWORKS],
                  images=json.loads(order.images_json or "[]"), preview=compose(order), price=pricing.eur(order.gross_cents),
                  drafts=drafts, manual=[NETWORKS[n] for n in order.networks.split(",") if n in NETWORKS and n not in AUTO_NETWORKS],
                  image_url=lambda n: f"/admin/sponsor/{order.id}/bild/{n}")


@router.get("/admin/sponsor/{order_id}/bild/{name}")
def admin_image(order_id: int, name: str, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    order = _order(db, order_id)
    path = image_dir(order.id) / name
    if order.erased_at or not NAME_RE.match(name) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, no-store"})


@router.post("/admin/sponsor/{order_id}/text")
def admin_text(order_id: int, request: Request, csrf: str = Form(""), text: str = Form(""),
               owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status not in ("review", "failed"):
        raise HTTPException(400, "Der Text kann nur vor der Freigabe geändert werden.")
    order.final_text = text.strip()[:4000]
    nets = [n for n in order.networks.split(",") if n in NETWORKS]
    room = max_text_chars(nets, order.company, order.link_url)
    order.error = "" if len(order.final_text) <= room else f"Text ist {len(order.final_text)} Zeichen lang, erlaubt sind {room}."
    db.commit()
    audit(db, owner.email, "sponsor_text_edited", f"#{order.id}")
    return _back(order.id)


@router.post("/admin/sponsor/{order_id}/approve")
def admin_approve(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                  db: Session = Depends(get_db)):
    """Creates `quantity` approved drafts (same labelled text). The owner picks the dates in the normal draft view."""
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review" or not order.final_text.strip():
        raise HTTPException(400, "Nur geprüfte Bestellungen mit Text können freigegeben werden.")
    if order.error:
        raise HTTPException(400, order.error)
    nets = [n for n in order.networks.split(",") if n in AUTO_NETWORKS]
    images = [image_url(order, i["name"]) for i in json.loads(order.images_json or "[]")]
    ids = []
    order.status = "approved"  # before the drafts: the public image route only serves approved orders
    for _ in range(order.quantity if nets else 0):
        draft = Draft(text=compose(order)[:5000], image_url=images[0] if images else "", ai_generated_media=False,
                      targets=_targets(db, nets, bool(images)), status="approved", created_by="sponsor",
                      approved_at=datetime.now(timezone.utc))
        db.add(draft)
        db.flush()
        ids.append(draft.id)
    order.draft_ids = ",".join(str(i) for i in ids)
    db.commit()
    audit(db, owner.email, "sponsor_approved", f"#{order.id} -> Entwürfe {order.draft_ids or '–'}")
    _notify(order.customer_email, f"Ihr Sponsoren-Post #{order.id} ist freigegeben",
            f"Guten Tag {order.customer_name},\n\nIhr Post ist geprüft und freigegeben. Er wird {order.quantity}x "
            f"veröffentlicht, gekennzeichnet als „{label_for(order.company)}“ (auf Facebook, Instagram, Threads und LinkedIn "
            f"zusätzlich mit der Bezahlte-Partnerschaft-Markierung der Plattform, die wir dort von Hand setzen).\nStatus: {settings.base_url}/werbung/{order.token}\n")
    return RedirectResponse(f"/admin/drafts/{ids[0]}" if ids else f"/admin/sponsor/{order.id}", status_code=303)


def _targets(db: Session, nets: list[str], has_media: bool) -> str:
    conns = db.scalars(select(Connection).where(Connection.platform.in_(nets)).order_by(Connection.id)).all()
    return ",".join(str(c.id) for c in conns if has_media or c.platform != "instagram")


@router.post("/admin/sponsor/{order_id}/reject")
def admin_reject(order_id: int, request: Request, csrf: str = Form(""), note: str = Form(""),
                 owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status in ("approved", "rejected"):
        raise HTTPException(400, "Diese Bestellung ist schon abgeschlossen.")
    order.status, order.owner_note = "rejected", note.strip()[:500]
    db.commit()
    audit(db, owner.email, "sponsor_rejected", f"#{order.id}")
    if order.payment_ref:
        _notify(order.customer_email, f"Ihr Sponsoren-Post #{order.id} wurde nicht freigegeben",
                f"Guten Tag {order.customer_name},\n\nIhr Post konnte leider nicht freigegeben werden."
                f"{(chr(10) + 'Grund: ' + order.owner_note) if order.owner_note else ''}\n\n"
                "Sie erhalten den vollen Preis zurück; die Erstattung läuft über Stripe und dauert einige Tage.\n")
    return _back(order.id)


@router.post("/admin/sponsor/{order_id}/rerun")
def admin_rerun(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "failed" or order.mode != "felix":
        raise HTTPException(400, "Nur fehlgeschlagene Texte von Felix können neu gestartet werden.")
    background.add_task(run_text, order.id)
    return _back(order.id)


@router.post("/admin/sponsor/{order_id}/mark-paid")
def admin_mark_paid(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                    owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    """Test only: marks an unpaid order as paid without Stripe."""
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "new":
        raise HTTPException(400, "Nur offene Bestellungen.")
    mark_paid(db, order, "manuell (Test)", owner.email, background)
    return _back(order.id)


@router.post("/admin/sponsor/{order_id}/erase")
def admin_erase(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status not in ("rejected", "failed", "approved") or order.erased_at:
        raise HTTPException(400, "Nicht möglich.")
    if order.status == "approved" and db.scalar(select(func.count()).select_from(Draft).where(
            Draft.id.in_([int(i) for i in order.draft_ids.split(",") if i]), Draft.status.in_(("approved", "failed")))):
        raise HTTPException(400, "Es gibt noch nicht veröffentlichte Entwürfe zu dieser Bestellung.")
    for p in image_dir(order.id).glob("*") if image_dir(order.id).is_dir() else []:
        p.unlink(missing_ok=True)
    order.customer_name, order.customer_email, order.brief = "gelöscht", "gelöscht@invalid", ""
    order.images_json = "[]"
    order.erased_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, owner.email, "sponsor_erased", f"#{order.id}")
    return _back(order.id)


app.include_router(router)
