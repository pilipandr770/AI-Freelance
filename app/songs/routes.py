"""Songs on order for private customers: form -> free lyrics (Claude) -> customer edits / asks for a rewrite -> pays
(Stripe, fixed price) -> the music generator sings it -> owner listens (unless auto-delivery) -> customer plays and
downloads it on a secret link. The music provider is replaceable (app/songs/generators.py).

Imported at the end of app.main. Closed to the public until SONGS_ENABLED=true; the logged-in owner can always test.
"""
import hashlib
import json
import logging
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import owner_alerts, usage as api_usage
from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf
from ..media import gemini
from ..models import ApiUsage, Owner, SongOrder
from ..orders import claude_run, mailer, pricing, stripe_pay, uploads
from ..services import audit, automation_stopped
from . import clip, generators, lyrics as ly

log = logging.getLogger("felix.songs")
router = APIRouter()

CONSENT_VERSION = "2026-12-26"
# Asked on the form (before the free lyrics) ...
FORM_CONSENTS = {
    "alter": "Ich bin mindestens 18 Jahre alt.",
    "rechte": "Die Angaben und der Text, die ich eintrage, stammen von mir oder ich darf sie verwenden. Die genannten "
              "Personen sind damit einverstanden, dass sie in einem Lied vorkommen.",
    "ki": "Mir ist klar, dass Text und Gesang von einer KI erstellt werden und dass der Klang nicht vorhersehbar ist.",
    "datenschutz": "Ich habe die Datenschutzerklärung gelesen.",
}
# ... and at the moment of payment
PAY_CONSENTS = {
    "agb": "Ich habe die Bedingungen und die Widerrufsbelehrung gelesen und akzeptiere sie.",
    "widerruf": "Ich verlange ausdrücklich, dass Felix sofort mit der Erstellung meines Liedes beginnt. Mir ist bekannt, "
                "dass mein Widerrufsrecht erlischt, sobald das Lied vollständig erstellt und mir bereitgestellt ist.",
}
# Only for the package with video: photos are uploaded here, so the rights are confirmed here, with a typed signature.
# Draft wording for a lawyer (KUG §§ 22, 23, DSGVO Art. 6 and 7, § 1687 BGB for children).
PHOTO_CONSENTS = {
    "bildrechte": "Ich habe die Rechte an allen hochgeladenen Fotos (selbst aufgenommen oder mit Erlaubnis der Fotografin "
                  "oder des Fotografen).",
    "personen": "Alle erkennbaren Personen auf den Fotos sind damit einverstanden, in diesem Video zu erscheinen. Für Kinder "
                "und Jugendliche haben die Sorgeberechtigten eingewilligt (bei gemeinsamem Sorgerecht beide), bei Jugendlichen "
                "ab etwa 14 Jahren zusätzlich sie selbst. Es sind keine Prominenten oder unwissenden Dritten abgebildet.",
    "verwendung": "Felix verwendet die Fotos nur für dieses Video, gibt sie nicht an Dritte weiter (Ausnahme: das eine Sänger-Foto, wenn ich "
                  "unten die Comic-Figur wähle) und löscht sie nach der Lieferung. Wenn ich das Video selbst veröffentliche, etwa in sozialen Netzwerken, bin ich dafür verantwortlich.",
}
# Extra confirmation when a comic singer is made from a photo: the photo goes to Google (Gemini) after payment.
HERO_CONSENT = ("Die Person auf dem Sänger-Foto ist erwachsen und damit einverstanden, als Comic-Figur gezeichnet zu werden. "
                "Es ist kein Kind und keine prominente Person. Mir ist klar, dass dieses eine Foto nach der Bezahlung an "
                "Google (Gemini, USA) geschickt wird, um die Figur zu zeichnen, und danach bei uns gelöscht wird.")
HERO_PROMPT = ("Draw a friendly, clearly illustrated cartoon character of the adult person in the reference photo, in a flat "
               "vector comic style, shown as a happy singer holding a microphone, simple deep-blue background. It must "
               "look like a drawing, never like a photo or a realistic face. Keep hair, glasses, beard and clothing colours "
               "recognisable. Square image.")
HERO_RULES = ("Absolutely no text, letters, numbers, logos or watermarks in the image. Illustration only, not photorealistic. "
              "No celebrities, no brand names. Friendly and flattering, never mocking.")
PHOTOS_MIN, PHOTOS_MAX = 3, 8
MAX_PER_IP_HOUR, MAX_PER_IP_DAY, MAX_PER_EMAIL_DAY = 3, 8, 5
LIMITS = {"name": 120, "email": 255, "hint": 300}
LYRICS_MIN, LYRICS_MAX = 40, 3000
MAX_REWRITES = 3
MAX_ORDERS_PER_HOUR = 20
RETENTION_DAYS = 180
AUDIO_DIR = "songs"
NOINDEX = {"X-Robots-Tag": "noindex", "Cache-Control": "no-store"}


def _open(request: Request) -> bool:
    return settings.songs_enabled or bool(request.session.get("owner_id"))


def _by_token(db: Session, token: str) -> SongOrder:
    order = db.scalar(select(SongOrder).where(SongOrder.token == token[:64]))
    if order is None:
        raise HTTPException(404)
    return order


def _split_price(gross: int) -> tuple[int, int, int]:
    vat = int(round(gross - gross / (1 + settings.vat_rate / 100)))
    return gross - vat, vat, gross


def audio_path(order_id: int) -> Path:
    return Path(settings.data_dir) / AUDIO_DIR / f"{order_id}.mp3"


def video_path(order_id: int) -> Path:
    return Path(settings.data_dir) / AUDIO_DIR / f"{order_id}.mp4"


def photo_dir(order_id: int) -> Path:
    return Path(settings.data_dir) / AUDIO_DIR / f"{order_id}-fotos"


def hero_path(order_id: int) -> Path:
    return photo_dir(order_id) / "figur.png"


def _ip_hash(request: Request) -> str:
    ip = request.client.host if request.client else ""
    return hashlib.sha256(f"{settings.secret_key}|songs|{ip}".encode()).hexdigest()[:20]


def price_for(video: bool) -> int:
    return settings.songs_video_price_cents if video else settings.songs_price_cents


def _notify(to: str, subject: str, body: str) -> None:
    try:
        mailer.send(to, subject, body)
    except Exception as exc:  # e-mail must never break the flow
        log.warning("mail failed: %s", type(exc).__name__)


def _link(order: SongOrder) -> str:
    return f"{settings.base_url}/lied/{order.token}"


def _admin_link(order_id: int) -> str:
    return f"{settings.base_url}/admin/songs/{order_id}"


def _form_ctx(**extra) -> dict:
    return {"open": True, "error": "", "form": {}, "occasions": ly.OCCASIONS, "common": ly.COMMON_QUESTIONS,
            "languages": ly.LANGUAGES, "styles": {k: v[0] for k, v in ly.STYLES.items()},
            "moods": {k: v[0] for k, v in ly.MOODS.items()}, "voices": ly.VOICES, "consents": FORM_CONSENTS,
            "own_limit": ly.OWN_LIMIT, "limits": ly.LIMITS, "price": pricing.eur(settings.songs_price_cents),
            "video_price": pricing.eur(settings.songs_video_price_cents), "photo_consents": PHOTO_CONSENTS,
            "photos_min": PHOTOS_MIN, "photos_max": PHOTOS_MAX, "hero_consent": HERO_CONSENT, **extra}


# ---------------------------------------------------------------- public

@router.get("/lied", response_class=HTMLResponse)
def form_page(request: Request):
    return render(request, "public/lied.html", **_form_ctx(open=_open(request)))


@router.get("/lied/bedingungen", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "public/lied_bedingungen.html", price=pricing.eur(settings.songs_price_cents),
                  video_price=pricing.eur(settings.songs_video_price_cents), version=CONSENT_VERSION, seconds=settings.songs_seconds)


@router.post("/lied")
async def submit(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    form = await request.form()
    require_csrf(request, str(form.get("csrf", "")))
    if not _open(request):
        raise HTTPException(403, "Der Lied-Service ist noch nicht freigeschaltet.")
    if form.get("website_hp"):
        return RedirectResponse("/lied", status_code=303)
    f = {k: str(form.get(k, "")).strip() for k in ("name", "email", "occasion", "language", "style", "mood", "voice")}
    answers = {k: str(form.get(f"q_{k}", "")).strip() for k in (ly.question_keys(f["occasion"]) if f["occasion"] in ly.OCCASIONS else [])}
    f.update({f"q_{k}": v for k, v in answers.items()})
    video = str(form.get("package", "song")) == "video"
    f["package"] = "video" if video else "song"
    f["photo_sign"] = str(form.get("photo_sign", "")).strip()

    def again(error: str, status: int = 200):
        r = render(request, "public/lied.html", **_form_ctx(error=error, form=f))
        r.status_code = status
        return r

    if not f["name"] or "@" not in f["email"] or len(f["name"]) > LIMITS["name"] or len(f["email"]) > LIMITS["email"]:
        return again("Bitte Name und eine gültige E-Mail-Adresse angeben.")
    if f["occasion"] not in ly.OCCASIONS or f["language"] not in ly.LANGUAGES or f["style"] not in ly.STYLES \
            or f["mood"] not in ly.MOODS or f["voice"] not in ly.VOICES:
        return again("Ungültige Auswahl.")
    spec = {q[0]: q for q in ly.OCCASIONS[f["occasion"]]["questions"] + ly.COMMON_QUESTIONS}
    for key, value in answers.items():
        _, label, _, kind, required = spec[key]
        limit = ly.OWN_LIMIT if key == "own_text" else ly.LIMITS[kind]
        if len(value) > limit:
            return again(f"„{label}“ ist zu lang (höchstens {limit} Zeichen).")
        if required and not value:
            return again(f"Bitte „{label}“ ausfüllen.")
    if f["occasion"] == "own" and len(answers["own_text"]) < LYRICS_MIN:
        return again("Der eigene Text ist zu kurz für ein Lied.")
    if any(form.get(f"consent_{c}") != "1" for c in FORM_CONSENTS):
        return again("Bitte alle Pflicht-Häkchen setzen.")
    now = datetime.now(timezone.utc)
    hour_ago, day_ago = now - timedelta(hours=1), now - timedelta(days=1)

    def count(*where) -> int:
        return db.scalar(select(func.count()).select_from(SongOrder).where(*where))

    ip = _ip_hash(request)
    # Every free text costs a Claude call and the page is public: limit per visitor, per e-mail and overall
    if count(SongOrder.created_at >= hour_ago) >= MAX_ORDERS_PER_HOUR or count(SongOrder.ip_hash == ip, SongOrder.created_at >= hour_ago) >= MAX_PER_IP_HOUR \
            or count(SongOrder.ip_hash == ip, SongOrder.created_at >= day_ago) >= MAX_PER_IP_DAY \
            or count(SongOrder.customer_email == f["email"].lower(), SongOrder.created_at >= day_ago) >= MAX_PER_EMAIL_DAY:
        raise HTTPException(429, "Es sind schon mehrere Lieder von Ihnen in Arbeit oder gerade sehr viele Anfragen eingegangen. Bitte später erneut versuchen.")
    photos: list[tuple[str, bytes]] = []
    hero_raw: tuple[str, bytes] | None = None
    singer = "hero" if video and str(form.get("singer", "felix")) == "hero" else "felix"
    f["singer"] = singer
    if video:
        if any(form.get(f"consent_{c}") != "1" for c in PHOTO_CONSENTS) or not 3 <= len(f["photo_sign"]) <= 120:
            return again("Für das Video bitte die drei Bestätigungen zu den Fotos setzen und mit Ihrem vollen Namen unterschreiben.")
        for up in form.getlist("photos"):
            if getattr(up, "filename", ""):
                photos.append((up.filename, await up.read()))
        if not PHOTOS_MIN <= len(photos) <= PHOTOS_MAX:
            return again(f"Für das Video bitte {PHOTOS_MIN} bis {PHOTOS_MAX} Fotos hochladen.")
        if singer == "hero":
            up = form.get("singer_photo")
            if form.get("consent_figur") != "1" or not getattr(up, "filename", ""):
                return again("Für die Comic-Figur bitte ein Sänger-Foto hochladen und die Bestätigung dazu setzen.")
            hero_raw = (up.filename, await up.read())
        try:  # decode and re-encode now: a broken file is refused before anything is stored
            checked = [uploads.process(raw, name, i) for i, (name, raw) in enumerate(photos, 1)]
            hero_checked = uploads.process(hero_raw[1], hero_raw[0], 99) if hero_raw else None
        except uploads.UploadError as exc:
            return again(str(exc))
    own = f["occasion"] == "own"
    net, vat, gross = _split_price(price_for(video))
    inputs = {k: v for k, v in answers.items() if v and k != "own_text"}
    order = SongOrder(token=secrets.token_urlsafe(24), occasion=f["occasion"], language=f["language"], style=f["style"],
                      voice=f["voice"], customer_name=f["name"], customer_email=f["email"].lower(),
                      inputs_json=json.dumps({**inputs, "mood": f["mood"]}, ensure_ascii=False),
                      lyrics=answers["own_text"] if own else "", status="draft" if own else "writing",
                      consents=",".join([*FORM_CONSENTS, *(PHOTO_CONSENTS if video else []), *(["figur"] if singer == "hero" else [])]),
                      consent_text_version=CONSENT_VERSION, net_cents=net, vat_cents=vat, gross_cents=gross,
                      want_video=video, photo_count=len(photos), singer=singer, ip_hash=ip,
                      photo_consent_name=f["photo_sign"] if video else "",
                      photo_consent_at=datetime.now(timezone.utc) if video else None)
    db.add(order)
    db.commit()
    if video:
        target = photo_dir(order.id)
        target.mkdir(parents=True, exist_ok=True)
        for i, (_, data, _) in enumerate(checked, 1):
            (target / f"{i:02d}.webp").write_bytes(data)
        if hero_checked:
            (target / "singer.webp").write_bytes(hero_checked[1])
    audit(db, "client", "song_created", f"#{order.id} {order.occasion} {order.language} {'video' if video else 'lied'}")
    if not own:
        background.add_task(write_lyrics, order.id)
    return RedirectResponse(f"/lied/{order.token}", status_code=303)


@router.get("/lied/{token}", response_class=HTMLResponse)
def status_page(token: str, request: Request, bezahlt: str = "", db: Session = Depends(get_db)):
    order = _by_token(db, token)
    r = render(request, "public/lied_status.html", order=order, inputs=json.loads(order.inputs_json),
               occasions=ly.OCCASIONS, languages=ly.LANGUAGES, styles={k: v[0] for k, v in ly.STYLES.items()},
               pay_consents=PAY_CONSENTS, price=pricing.eur(order.gross_cents), just_paid=bool(bezahlt),
               rewrites_left=max(0, MAX_REWRITES - order.rewrites), lyrics_max=LYRICS_MAX,
               error=request.session.pop("song_error", ""))
    r.headers.update(NOINDEX)
    return r


def _save_lyrics(request: Request, order: SongOrder, text: str, db: Session) -> bool:
    text = text.replace("\r\n", "\n").strip()
    if len(text) < LYRICS_MIN or len(text) > LYRICS_MAX:
        request.session["song_error"] = f"Der Text muss zwischen {LYRICS_MIN} und {LYRICS_MAX} Zeichen lang sein."
        return False
    order.lyrics = text
    db.commit()
    return True


@router.post("/lied/{token}/speichern")
def save(token: str, request: Request, csrf: str = Form(""), text: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    if order.status == "draft":
        _save_lyrics(request, order, text, db)
    return RedirectResponse(f"/lied/{order.token}", status_code=303)


@router.post("/lied/{token}/neu")
def rewrite(token: str, request: Request, background: BackgroundTasks, csrf: str = Form(""), hint: str = Form(""),
            db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _by_token(db, token)
    if order.status == "draft" and order.occasion != "own":
        if order.rewrites >= MAX_REWRITES:
            request.session["song_error"] = "Mehr als drei neue Fassungen sind nicht möglich. Sie können den Text selbst ändern."
        else:
            order.rewrites += 1
            order.status = "writing"
            inputs = json.loads(order.inputs_json)
            inputs["_hint"] = hint.strip()[:LIMITS["hint"]]
            order.inputs_json = json.dumps(inputs, ensure_ascii=False)
            db.commit()
            background.add_task(write_lyrics, order.id, True)
    return RedirectResponse(f"/lied/{order.token}", status_code=303)


@router.post("/lied/{token}/bezahlen")
async def pay(token: str, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    require_csrf(request, str(form.get("csrf", "")))
    order = _by_token(db, token)
    if order.status not in ("draft", "new"):
        raise HTTPException(400, "Dieses Lied kann gerade nicht bezahlt werden.")
    if order.status == "draft" and not _save_lyrics(request, order, str(form.get("text", order.lyrics)), db):
        return RedirectResponse(f"/lied/{order.token}", status_code=303)
    if any(form.get(f"consent_{c}") != "1" for c in PAY_CONSENTS):
        request.session["song_error"] = "Bitte beide Häkchen zur Bestellung setzen."
        return RedirectResponse(f"/lied/{order.token}", status_code=303)
    if not stripe_pay.configured(settings):
        request.session["song_error"] = "Die Online-Zahlung ist noch nicht eingerichtet."
        return RedirectResponse(f"/lied/{order.token}", status_code=303)
    order.consents = ",".join([*FORM_CONSENTS, *(PHOTO_CONSENTS if order.want_video else []), *(["figur"] if order.singer == "hero" else []), *PAY_CONSENTS])
    order.consent_text_version = CONSENT_VERSION
    order.status = "new"
    db.commit()
    try:
        session = stripe_pay.create_checkout(
            settings, order_id=order.id, token=order.token, title="Lied", gross_cents=order.gross_cents,
            email=order.customer_email, client=getattr(app.state, "stripe_http", None), meta_key="song_id",
            path="lied", product_name=f"Felix KI: Persönliches Lied{' mit Video' if order.want_video else ''} (Bestellung #{order.id})")
    except stripe_pay.StripeError as exc:
        audit(db, "system", "stripe_error", f"song #{order.id}: {exc}")
        raise HTTPException(502, "Zahlung konnte nicht gestartet werden. Bitte später erneut versuchen.")
    order.stripe_session_id = session["id"]
    db.commit()
    return RedirectResponse(session["url"], status_code=303)


@router.get("/lied/{token}/lied.mp3")
def client_audio(token: str, db: Session = Depends(get_db)):
    order = _by_token(db, token)
    if order.status != "delivered":
        raise HTTPException(404)
    return _audio_response(order, "lied.mp3")


@router.get("/lied/{token}/video.mp4")
def client_video(token: str, db: Session = Depends(get_db)):
    order = _by_token(db, token)
    if order.status != "delivered":
        raise HTTPException(404)
    return _video_response(order)


def _video_response(order: SongOrder) -> Response:
    p = video_path(order.id)
    if not order.has_video or not p.is_file():
        raise HTTPException(404)
    return Response(p.read_bytes(), media_type="video/mp4",
                    headers={"Content-Disposition": 'inline; filename="lied.mp4"', "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex"})


def _audio_response(order: SongOrder, filename: str) -> Response:
    p = audio_path(order.id)
    if not order.has_audio or not p.is_file():
        raise HTTPException(404)
    return Response(p.read_bytes(), media_type="audio/mpeg",
                    headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex"})


# ---------------------------------------------------------------- lyrics (free, before payment)

def write_lyrics(order_id: int, again: bool = False) -> None:
    """One Claude call: the lyrics from the customer's answers. Never raises; a failure is shown on the page."""
    with SessionLocal() as db:
        order = db.get(SongOrder, order_id)
        if order is None or order.status != "writing":
            return
        if automation_stopped(db):
            order.status = "rejected"
            order.owner_note = "Felix pausiert gerade. Bitte später noch einmal bestellen."
            db.commit()
            return
        inputs = json.loads(order.inputs_json)
        hint = inputs.pop("_hint", "") if again else ""
        mood = inputs.pop("mood", "froehlich")
        prompt = ly.prompt_for(order.occasion, order.language, order.style, mood, inputs,
                               previous=order.lyrics if again else "", hint=hint)
        try:
            text, cost = claude_run.write_report(ly.SYSTEM, prompt, settings, client=getattr(app.state, "songs_claude", None),
                                                 max_tokens=2000, task="songs")
        except Exception as exc:  # budget, network, refusal: the customer sees a friendly page, the owner the log
            log.exception("song lyrics #%s failed", order_id)
            order.status = "rejected"
            order.owner_note = "Der Text konnte gerade nicht geschrieben werden. Bitte später noch einmal versuchen."
            order.error = f"{type(exc).__name__}: {exc}"[:1000]
            db.commit()
            audit(db, "agent", "song_lyrics_failed", f"#{order_id}: {order.error[:200]}")
            return
        text = text.strip()
        if text.upper().startswith("ABGELEHNT"):
            order.status = "rejected"
            order.owner_note = text.partition(":")[2].strip()[:300] or "Zu diesen Angaben schreibt Felix kein Lied."
            db.commit()
            audit(db, "agent", "song_lyrics_refused", f"#{order_id}")
            return
        inputs_all = json.loads(order.inputs_json)
        inputs_all.pop("_hint", None)
        order.inputs_json = json.dumps(inputs_all, ensure_ascii=False)
        order.lyrics = text[:LYRICS_MAX]
        order.cost_json = json.dumps({"lyrics": cost}, ensure_ascii=False)
        order.status = "draft"
        db.commit()


# ---------------------------------------------------------------- payment and generation

def mark_paid(db: Session, order: SongOrder, ref: str, actor: str) -> None:
    order.status = "paid"
    order.paid_at = datetime.now(timezone.utc)
    order.payment_ref = ref[:255]
    db.commit()
    audit(db, actor, "song_paid", f"#{order.id} {pricing.eur(order.gross_cents)}")
    owner_alerts.paid("Lied", order.id, pricing.eur(order.gross_cents), _admin_link(order.id))


def handle_stripe_event(db: Session, obj: dict, background: BackgroundTasks) -> None:
    """Called by the shared /stripe/webhook for sessions that carry song_id metadata."""
    order_id = int((obj.get("metadata") or {}).get("song_id") or 0)
    order = db.get(SongOrder, order_id)
    if order and obj.get("payment_status") == "paid" and order.status in ("new", "draft") \
            and obj.get("id") == order.stripe_session_id and obj.get("amount_total") == order.gross_cents:
        mark_paid(db, order, str(obj.get("payment_intent") or obj.get("id")), "stripe")
        background.add_task(run_song, order.id)
    elif order:
        audit(db, "stripe", "webhook_ignored", f"song #{order_id} status={order.status} pay={obj.get('payment_status')}")


def run_song(order_id: int) -> None:
    """Sends the approved lyrics to the music generator, stores the MP3 and leaves it for the owner (or delivers)."""
    with SessionLocal() as db:
        order = db.get(SongOrder, order_id)
        if order is None or order.status not in ("paid", "failed"):
            return
        if automation_stopped(db):
            audit(db, "system", "song_run_blocked", f"#{order_id}: Stopp-Schalter aktiv")
            return
        order.status, order.error = "running", ""
        db.commit()
        mood = json.loads(order.inputs_json).get("mood", "froehlich")
        seconds = settings.songs_seconds
        try:
            gen = generators.get(settings)
            audio = gen.render(settings, lyrics=order.lyrics, seconds=seconds, client=getattr(app.state, "songs_http", None),
                               style_prompt=ly.style_prompt(order.style, mood, order.voice, order.language))
        except generators.MusicError as exc:
            order.status, order.error = "failed", f"{type(exc).__name__}: {exc}"[:1000]
            db.commit()
            audit(db, "agent", "song_failed", f"#{order_id}: {order.error[:300]}")
            _notify(settings.owner_email, f"Lied #{order_id}: Fehler", _admin_link(order_id))
            owner_alerts.failed("Lied", order_id, _admin_link(order_id), mail=False)
            return
        p = audio_path(order.id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(audio)
        cost = json.loads(order.cost_json or "{}")
        cost["music"] = {"provider": gen.name, "seconds": seconds, "usd_estimate": gen.cost_usd(seconds)}
        order.cost_json = json.dumps(cost, ensure_ascii=False)
        api_usage.record("songs_music", gen.name, gen.cost_usd(seconds), settings, provider=gen.name, units=seconds,
                         note=f"Lied #{order.id}")
        order.provider, order.has_audio, order.status = gen.name, True, "review"
        db.commit()
        if order.want_video:
            make_video(db, order)
        audit(db, "agent", "song_ready", f"#{order_id}")
        if settings.songs_auto_deliver and (order.has_video or not order.want_video):
            _deliver(db, order, "system")
        else:
            _notify(settings.owner_email, f"Lied #{order_id}: zur Prüfung", _admin_link(order_id))
            owner_alerts.telegram(f"Lied #{order_id}: zur Prüfung\n{_admin_link(order_id)}")


def make_video(db: Session, order: SongOrder) -> bool:
    """Photos + the finished song -> MP4. A failure does not lose the song: it stays in review with a note for the owner."""
    photos = sorted(p for p in photo_dir(order.id).glob("*.webp") if p.stem != "singer")
    note = ""
    hero = None
    if order.singer == "hero":
        hero, note = _make_hero(order)
    mood_title = json.loads(order.inputs_json).get("person", "")
    try:
        clip.build(photos, audio_path(order.id), video_path(order.id),
                   title=mood_title or ly.OCCASIONS[order.occasion]["label"], subtitle="Ein Lied von Felix",
                   lyrics=order.lyrics, show_lyrics=settings.songs_video_lyrics, hero=hero)
    except (clip.ClipError, OSError) as exc:
        order.has_video, order.error = False, f"Video: {exc}"[:1000]
        db.commit()
        audit(db, "agent", "song_video_failed", f"#{order.id}: {order.error[:200]}")
        owner_alerts.failed("Lied-Video", order.id, _admin_link(order.id), mail=False)
        return False
    order.has_video, order.error = True, note
    db.commit()
    return True


def _make_hero(order: SongOrder) -> tuple[Path | None, str]:
    """The comic singer from the singer photo (one Gemini call, only after payment). The photo is deleted as soon as the
    figure exists. Without a figure the video still gets built with Felix as singer and the owner is told why."""
    if hero_path(order.id).is_file():
        return hero_path(order.id), ""
    src = photo_dir(order.id) / "singer.webp"
    if not src.is_file():
        return None, "Figur: Sänger-Foto fehlt, das Video zeigt Felix."
    try:
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.open(src).convert("RGB").save(buf, "PNG")
        png = gemini.generate_image(HERO_PROMPT, settings, aspect_ratio="1:1", reference=buf.getvalue(),
                                    reference_mime="image/png", rules=HERO_RULES,
                                    client=getattr(app.state, "songs_gemini", None))
        hero_path(order.id).write_bytes(png)
    except (gemini.ImageError, OSError) as exc:
        return None, f"Figur: {exc}"[:300] + " (Video mit Felix als Sänger; „Video neu bauen“ versucht es noch einmal.)"
    src.unlink(missing_ok=True)
    return hero_path(order.id), ""


def _drop_photos(order_id: int) -> None:
    shutil.rmtree(photo_dir(order_id), ignore_errors=True)


def _deliver(db: Session, order: SongOrder, actor: str) -> None:
    if order.want_video and not order.has_video:
        raise HTTPException(400, "Das Video fehlt noch. Bitte zuerst neu bauen.")
    _drop_photos(order.id)  # the photos were only needed for the video
    order.status = "delivered"
    order.delivered_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, actor, "song_delivered", f"#{order.id}")
    _notify(order.customer_email, "Ihr Lied von Felix ist fertig",
            f"Guten Tag {order.customer_name},\n\nIhr Lied ist fertig. Sie können es hier anhören und als MP3 "
            f"herunterladen:\n{_link(order)}\n\nBitte bewahren Sie diesen Link auf.")


# ---------------------------------------------------------------- erasure and housekeeping

def erase(db: Session, order: SongOrder, actor: str) -> bool:
    """Deletes personal data, lyrics and audio; keeps only amounts and dates (tax records)."""
    audio_path(order.id).unlink(missing_ok=True)
    video_path(order.id).unlink(missing_ok=True)
    _drop_photos(order.id)
    order.customer_name, order.customer_email = "(gelöscht)", ""
    order.inputs_json, order.lyrics, order.owner_note, order.error = "{}", "", "", ""
    order.has_audio = order.has_video = False
    order.photo_consent_name, order.ip_hash = "", ""
    order.erased_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, actor, "song_erased", f"#{order.id}")
    return True


def purge_old() -> int:
    """Periodic sweep: erase finished orders after the retention period, and unpaid drafts after 30 days."""
    now = datetime.now(timezone.utc)
    done = 0
    with SessionLocal() as db:
        old = db.scalars(select(SongOrder).where(
            SongOrder.erased_at.is_(None),
            ((SongOrder.status.in_(("delivered", "rejected", "failed"))) & (SongOrder.created_at < now - timedelta(days=RETENTION_DAYS)))
            | ((SongOrder.status.in_(("draft", "new", "writing"))) & (SongOrder.created_at < now - timedelta(days=30)))).limit(50)).all()
        for order in old:
            done += erase(db, order, "system")
    return done


def recover_stale() -> int:
    """A restart can kill a background task: after 25 minutes such an order counts as failed (re-startable)."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=25)
    with SessionLocal() as db:
        stuck = db.scalars(select(SongOrder).where(SongOrder.status == "running", SongOrder.paid_at < cutoff)).all()
        for order in stuck:
            order.status, order.error = "failed", "Unterbrochen (Neustart?). Bitte neu starten."
        writing = db.scalars(select(SongOrder).where(SongOrder.status == "writing",
                                                     SongOrder.created_at < datetime.now(timezone.utc) - timedelta(minutes=10))).all()
        for order in writing:  # lyrics are free: let the customer simply try again
            order.status, order.owner_note = "rejected", "Der Text konnte nicht geschrieben werden. Bitte noch einmal bestellen."
        db.commit()
        for order in stuck:
            owner_alerts.failed("Lied", order.id, _admin_link(order.id))
        return len(stuck)


# ---------------------------------------------------------------- owner

def _order(db: Session, order_id: int) -> SongOrder:
    order = db.get(SongOrder, order_id)
    if order is None:
        raise HTTPException(404)
    return order


def _back(order_id: int) -> RedirectResponse:
    return RedirectResponse(f"/admin/songs/{order_id}", status_code=303)


@router.get("/admin/songs", response_class=HTMLResponse)
def admin_list(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    orders = db.scalars(select(SongOrder).order_by(SongOrder.id.desc()).limit(200)).all()
    gen = generators.PROVIDERS.get(settings.songs_provider)
    month = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    used_s = db.scalar(select(func.coalesce(func.sum(ApiUsage.units), 0)).where(ApiUsage.task == "songs_music",
                                                                                 ApiUsage.created_at >= month)) or 0
    return render(request, "admin/songs.html", used_min=round(used_s / 60, 1), quota_min=settings.songs_quota_minutes, orders=orders, occasions=ly.OCCASIONS, enabled=settings.songs_enabled,
                  provider=settings.songs_provider, provider_ready=bool(gen and gen().configured(settings)),
                  stripe_ready=stripe_pay.configured(settings), price=pricing.eur(settings.songs_price_cents),
                  seconds=settings.songs_seconds, auto=settings.songs_auto_deliver)


@router.get("/admin/songs/{order_id}", response_class=HTMLResponse)
def admin_detail(order_id: int, request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    order = _order(db, order_id)
    return render(request, "admin/songs_order.html", order=order, inputs=json.loads(order.inputs_json),
                  occasions=ly.OCCASIONS, languages=ly.LANGUAGES, price=pricing.eur(order.gross_cents),
                  cost=json.loads(order.cost_json or "{}"), photos=sorted(p.name for p in photo_dir(order.id).glob("*.webp") if p.stem != "singer"),
                  hero=hero_path(order.id).is_file(),
                  photo_consents=PHOTO_CONSENTS)


@router.get("/admin/songs/{order_id}/lied.mp3")
def admin_audio(order_id: int, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    return _audio_response(_order(db, order_id), "lied.mp3")


@router.get("/admin/songs/{order_id}/video.mp4")
def admin_video(order_id: int, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    return _video_response(_order(db, order_id))


@router.get("/admin/songs/{order_id}/foto/{n}")
def admin_photo(order_id: int, n: int, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    _order(db, order_id)
    p = photo_dir(order_id) / f"{int(n):02d}.webp"
    if not p.is_file():
        raise HTTPException(404)
    return Response(p.read_bytes(), media_type="image/webp", headers={"Cache-Control": "no-store"})


@router.get("/admin/songs/{order_id}/figur")
def admin_hero(order_id: int, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    _order(db, order_id)
    if not hero_path(order_id).is_file():
        raise HTTPException(404)
    return Response(hero_path(order_id).read_bytes(), media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/admin/songs/{order_id}/video-neu")
def admin_video_again(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                      db: Session = Depends(get_db)):
    """Builds the video again from the stored song (no new music, no cost)."""
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review" or not order.want_video or not order.has_audio:
        raise HTTPException(400, "Nur für Lieder mit Video in der Prüfung.")
    make_video(db, order)
    return _back(order_id)


@router.post("/admin/songs/{order_id}/deliver")
def admin_deliver(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                  db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status != "review" or not order.has_audio:
        raise HTTPException(400, "Nur geprüfte Lieder können geliefert werden.")
    _deliver(db, order, owner.email)
    return _back(order_id)


@router.post("/admin/songs/{order_id}/mark-paid")
def admin_mark_paid(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                    owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status not in ("new", "draft") or len(order.lyrics) < LYRICS_MIN:
        raise HTTPException(400, "Nur Bestellungen mit fertigem Text können als bezahlt markiert werden.")
    mark_paid(db, order, "manuell", owner.email)
    background.add_task(run_song, order.id)
    return _back(order_id)


@router.post("/admin/songs/{order_id}/rerun")
def admin_rerun(order_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    """Another take: for a failed run, or when the owner does not like the result (costs one more generation)."""
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status not in ("failed", "review"):
        raise HTTPException(400, "Nur fehlgeschlagene oder noch nicht gelieferte Lieder können neu erzeugt werden.")
    order.status = "paid"
    db.commit()
    audit(db, owner.email, "song_rerun", f"#{order.id}")
    background.add_task(run_song, order.id)
    return _back(order_id)


@router.post("/admin/songs/{order_id}/erase")
def admin_erase(order_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status in ("new", "paid", "running", "review"):
        raise HTTPException(400, "Erst ablehnen oder liefern, dann löschen.")
    erase(db, order, owner.email)
    return _back(order_id)


@router.post("/admin/songs/{order_id}/reject")
def admin_reject(order_id: int, request: Request, csrf: str = Form(""), note: str = Form(""),
                 owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    order = _order(db, order_id)
    if order.status in ("delivered", "rejected"):
        raise HTTPException(400, "Dieses Lied ist bereits abgeschlossen.")
    order.status = "rejected"
    order.owner_note = note.strip()[:2000]
    db.commit()
    audit(db, owner.email, "song_rejected", f"#{order.id}")
    return _back(order_id)


app.include_router(router)
