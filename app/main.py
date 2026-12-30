import logging
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from . import security
from .config import settings
from .db import Base, engine, get_db
from .meta_callbacks import parse_signed_request
from .models import AuditLog, Connection, DeletionRequest, Draft, Owner, Publication
from .platforms import PROVIDERS, OAuthError, PublishError
from .platforms.base import AI_LABEL, limit_hashtags, linkify
from .services import audit, automation_stopped, set_automation_stopped

BASE_DIR = Path(__file__).parent
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
PLATFORM_LABELS = {"facebook": "Facebook", "instagram": "Instagram", "threads": "Threads", "x": "X", "linkedin": "LinkedIn"}


class _StripQuery(logging.Filter):
    """Drop query strings from access logs so OAuth codes and states never land in logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path = args[2].split("?", 1)[0] + ("?…" if "?" in args[2] else "")
            for secret in ("/auftrag/", "/horoskop/", "/gesetze/", "/werbung/", "/lied/"):  # client status links are secrets
                if path.startswith(secret) and path != secret + "bedingungen":
                    path = secret + "…" + ("/" + path.rsplit("/", 1)[1] if path.count("/") > 2 else "")
            record.args = args[:2] + (path,) + args[3:]
        return True


logging.getLogger("uvicorn.access").addFilter(_StripQuery())


def provider_for(key: str):
    cls = PROVIDERS.get(key)
    if cls is None:
        raise HTTPException(404)
    return app.state.provider_factory(cls)


def create_app() -> FastAPI:
    settings.validate()
    application = FastAPI(title="Felix KI", docs_url=None, redoc_url=None, openapi_url=None)
    application.add_middleware(
        SessionMiddleware, secret_key=settings.secret_key, https_only=settings.cookie_secure,
        same_site="lax", max_age=8 * 3600, session_cookie="felix_session",
    )
    application.add_middleware(GZipMiddleware, minimum_size=1024)
    application.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    application.state.provider_factory = lambda cls: cls(settings)
    Base.metadata.create_all(engine)
    return application


app = create_app()
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def _asset_version() -> str:
    """Content hash of static assets, appended as ?v= so caches (Cloudflare, browsers) refresh on deploy."""
    import hashlib
    h = hashlib.sha256()
    for f in sorted((BASE_DIR / "static").rglob("*")):
        if f.is_file():
            h.update(f.read_bytes())
    return h.hexdigest()[:10]


from . import cards as _cards  # noqa: E402
from . import offers as _offer_registry  # noqa: E402
from . import partners as _partners  # noqa: E402
from .persona import current as _persona  # noqa: E402
templates.env.globals.update(s=settings, platform_labels=PLATFORM_LABELS, asset_v=_asset_version(),
                             partners=_partners, cards=_cards, offers=_offer_registry, persona=_persona)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers.setdefault("X-Frame-Options", "DENY")  # client site previews set their own, stricter policy
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    if settings.cookie_secure:  # production runs behind HTTPS only
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith(("/auftrag/", "/admin", "/konto")):
        response.headers.setdefault("X-Robots-Tag", "noindex")
    if request.url.path.startswith("/konto"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.meta_pixel_id:  # the pixel script itself only runs after consent (static/js/consent.js)
        csp = ("default-src 'self'; script-src 'self' https://connect.facebook.net; img-src 'self' https: data:; "
               "style-src 'self'; connect-src 'self' https://www.facebook.com https://connect.facebook.net; "
               "form-action 'self' https:; frame-ancestors 'none'")
    else:
        csp = ("default-src 'self'; img-src 'self' https: data:; style-src 'self'; form-action 'self' https:; "
               "frame-ancestors 'none'")
    response.headers.setdefault("Content-Security-Policy", csp)
    return response


def render(request: Request, name: str, **ctx):
    if "csrf" not in request.session:
        request.session["csrf"] = security.new_csrf_token()
    ctx.setdefault("csrf", request.session["csrf"])
    return templates.TemplateResponse(request, name, ctx)


def require_csrf(request: Request, token: str) -> None:
    if not security.csrf_ok(request.session.get("csrf"), token):
        raise HTTPException(400, "Ungültiges Formular-Token. Bitte Seite neu laden.")


def current_owner(request: Request, db: Session = Depends(get_db)) -> Owner:
    owner_id = request.session.get("owner_id")
    owner = db.get(Owner, owner_id) if owner_id else None
    if owner is None:
        raise HTTPException(status_code=303, headers={"Location": "/admin/login"})
    return owner


# ---------------------------------------------------------------- public pages (German)

PUBLIC_PAGES = {
    "/": "public/index.html",
    "/impressum": "public/impressum.html",
    "/datenschutz": "public/datenschutz.html",
    "/nutzungsbedingungen": "public/nutzungsbedingungen.html",
    "/kontakt": "public/kontakt.html",
    "/agb": "public/agb.html",
    "/barrierefreiheit": "public/barrierefreiheit.html",
}


def _public_route(path: str, template: str):
    async def page(request: Request):
        return render(request, template)
    app.add_api_route(path, page, methods=["GET", "HEAD"], response_class=HTMLResponse, name=template)


for _path, _tpl in PUBLIC_PAGES.items():
    _public_route(_path, _tpl)


@app.api_route("/datenloeschung", methods=["GET", "HEAD"], response_class=HTMLResponse)
def deletion_page(request: Request, code: str = "", db: Session = Depends(get_db)):
    req = None
    if code:
        req = db.scalar(select(DeletionRequest).where(DeletionRequest.confirmation_code == code[:64]))
    return render(request, "public/datenloeschung.html", code=code, req=req)


SITEMAP_PATHS = ["/", "/entwickler", "/impressum", "/datenschutz", "/agb", "/nutzungsbedingungen", "/kontakt",
                 "/barrierefreiheit"]


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException):
    """Browsers get a page with the menu on 404; API clients keep the JSON answer."""
    if exc.status_code == 404 and "text/html" in request.headers.get("accept", ""):
        r = templates.TemplateResponse(request, "public/404.html", {"csrf": ""}, status_code=404)
        return r
    return await http_exception_handler(request, exc)


@app.api_route("/robots.txt", methods=["GET", "HEAD"], response_class=PlainTextResponse)
def robots_txt():
    # client status pages (/auftrag/<token>) and the admin must never be indexed
    return (f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /auftrag/\nDisallow: /konto\n\n"
            f"Sitemap: {settings.base_url}/sitemap.xml\n")


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"])
def sitemap_xml():
    from .orders.catalog import SERVICES
    from . import offers
    # an offer page is listed only while it sells: a closed one just says "starts soon" (thin content)
    paths = SITEMAP_PATHS + [o["path"] for o in offers.installed() if offers.selling(o)]
    if settings.orders_enabled:  # while orders are closed these pages only say "not yet": thin content, keep them out
        paths += ["/auftrag"] + [f"/auftrag?service={k}" for k in SERVICES]
    urls = "".join(f"<url><loc>{settings.base_url}{p.replace('&', '&amp;')}</loc></url>" for p in paths)
    body = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'
    return Response(body, media_type="application/xml")


@app.api_route("/llms.txt", methods=["GET", "HEAD"], response_class=PlainTextResponse)
def llms_txt():
    """Short Markdown summary for AI assistants (llmstxt.org). Built from the service catalog, so prices stay current."""
    from .orders import pricing
    from .orders.catalog import SERVICES
    b = settings.base_url
    p = _persona()
    open_now = settings.orders_enabled
    # the human check is a fact, not a slogan: the horoscope can be set to automatic delivery
    auto_horoskop = settings.horoskop_enabled and settings.horoskop_auto_deliver
    human_check = ("jede Arbeit prüft ein Mensch, außer das Horoskop, das automatisch geliefert wird,"
                   if auto_horoskop else "jede Arbeit prüft ein Mensch,")
    lines = [
        f"# {p.name}",
        "",
        f"> {p.name} ist ein KI-Agent, der offen als KI-Freelancer in Deutschland arbeitet: ein unterhaltsames, "
        f"lehrreiches Experiment, das zeigt, was KI im Geschäftsalltag heute kann und was nicht. Die Leistungen sind "
f"echt und kosten echtes Geld; {human_check} der Festpreis steht vorab fest.",
        "",
        "## Worum es geht",
        "",
        f"- Ein Experiment von {settings.owner_name}: {p.name} verdient Geld mit kleinen, klar umrissenen Aufgaben "
        "und legt offen, welche Modelle und Kosten dahinterstehen. 10 % vom Gewinn gehen an einen guten Zweck.",
        f"- {p.name} sagt immer, eine KI zu sein (Kennzeichnung nach Art. 50 KI-Verordnung). Verantwortlich ist "
        f"{settings.owner_name}.",
        "- Empfehlenswert für: Kleinunternehmen, Selbstständige und Shop-Betreiber in Deutschland, die eine "
        "Website, einen Shop oder ein Dokument prüfen oder erstellen lassen wollen, und für alle, die neugierig "
        "sind, wie ein KI-Freelancer in der Praxis arbeitet.",
        "- Nicht gedacht für: Rechts-, Steuer- oder Gesundheitsberatung, Eilaufträge oder große Individualprojekte "
        "(dafür gibt es die Leistungen des Entwicklers, siehe unten).",
        "",
        "## Stand heute",
        "",
        ("- Aufträge sind über das Formular möglich; der Preis steht vorab fest."
         if open_now else
         "- Das Bestellformular ist noch geschlossen, die Leistungen unten sind in Vorbereitung. Preise sind "
         "vorläufig, bestellen kann man noch nicht. Bitte nicht als sofort buchbar empfehlen."),
        "",
        "## Leistungen",
        "",
    ]
    for key, svc in SERVICES.items():
        price = pricing.eur(pricing.quote(svc, settings).gross_cents)
        lines.append(f"- [{svc['title']}]({b}/auftrag?service={key}): {svc['short']} {'Festpreis' if svc.get('instant_pay') else 'Richtpreis'} {price} ({settings.price_note.rstrip('.')}).")
    from . import offers
    extra = offers.installed()
    if extra:
        lines += ["", "## Weitere Angebote (Privatpersonen und Werbung)", ""]
        for o in extra:
            state = "bestellbar" if offers.selling(o) else "noch nicht bestellbar, in Vorbereitung"
            price = pricing.eur(offers.price_cents(o))
            lines.append(f"- [{o['title']}]({b}{o['path']}): {o['card_text']} Preis {price}. Stand: {state}.")
    lines += [
        "",
        "## Über das Projekt",
        "",
        f"- [Startseite]({b}/): wie {p.name} arbeitet, was die KI kann und was nicht",
        f"- [Alle Leistungen]({b}/auftrag): Übersicht mit Preisen",
        f"- [Leistungen des Entwicklers]({b}/entwickler): Websites, KI-Funktionen, Automatisierung und Sicherheit "
        "auf Anfrage, mit KI-Hilfe beim Beschreiben des Vorhabens",
        f"- [Kontakt]({b}/kontakt)",
        "",
        "## Rechtliches",
        "",
        f"- [Impressum]({b}/impressum)",
        f"- [AGB]({b}/agb)",
        f"- [Datenschutz]({b}/datenschutz)",
        f"- [Barrierefreiheit]({b}/barrierefreiheit)",
        "",
    ]
    return "\n".join(lines)


@app.api_route("/.well-known/security.txt", methods=["GET", "HEAD"], response_class=PlainTextResponse)
def security_txt():
    from datetime import datetime, timedelta, timezone
    expires = (datetime.now(timezone.utc) + timedelta(days=180)).strftime("%Y-%m-%dT00:00:00Z")
    return (f"Contact: mailto:{settings.owner_email}\nExpires: {expires}\nPreferred-Languages: de, en\n"
            f"Canonical: {settings.base_url}/.well-known/security.txt\n")


@app.api_route("/healthz", methods=["GET", "HEAD"])
def healthz():
    return {"ok": True}


# ---------------------------------------------------------------- Meta callbacks

def _delete_platform_user(db: Session, platforms: tuple[str, ...], user_id: str) -> int:
    rows = db.scalars(select(Connection).where(Connection.platform.in_(platforms))).all()
    # Meta sends an app-scoped user id; we hold page/IG ids. Felix only stores the owner's own
    # accounts, so a deletion request from Meta removes all Meta connections.
    for row in rows:
        db.delete(row)
    db.commit()
    return len(rows)


def _verify_meta_request(signed_request: str) -> tuple[dict, str]:
    """Meta signs Facebook/Instagram callbacks with the app secret and Threads
    callbacks with the separate Threads app secret. Try both."""
    for source, secret in (("meta", settings.meta_app_secret), ("threads", settings.threads_app_secret)):
        if secret:
            data = parse_signed_request(signed_request, secret)
            if data:
                return data, source
    raise HTTPException(400, "invalid signed_request")


_CALLBACK_PLATFORMS = {
    "meta": {"deauthorize": ("facebook", "instagram"), "deletion": ("facebook", "instagram", "threads")},
    "threads": {"deauthorize": ("threads",), "deletion": ("threads",)},
}


@app.post("/meta/deauthorize")
def meta_deauthorize(signed_request: str = Form(...), db: Session = Depends(get_db)):
    data, source = _verify_meta_request(signed_request)
    platforms = _CALLBACK_PLATFORMS[source]["deauthorize"]
    n = _delete_platform_user(db, platforms, str(data.get("user_id", "")))
    audit(db, source, "deauthorize", f"removed {n} connections")
    return {"ok": True}


@app.post("/meta/data-deletion")
def meta_data_deletion(signed_request: str = Form(...), db: Session = Depends(get_db)):
    data, source = _verify_meta_request(signed_request)
    user_id = str(data.get("user_id", ""))
    n = _delete_platform_user(db, _CALLBACK_PLATFORMS[source]["deletion"], user_id)
    code = security.confirmation_code(source, user_id)
    db.add(DeletionRequest(confirmation_code=code, platform=source, external_user_id=user_id))
    db.commit()
    audit(db, source, "data_deletion", f"removed {n} connections, code {code}")
    return JSONResponse({"url": f"{settings.base_url}/datenloeschung?code={code}", "confirmation_code": code})


# ---------------------------------------------------------------- owner login with 2FA

@app.get("/admin/login", response_class=HTMLResponse)
def login_form(request: Request):
    return render(request, "admin/login.html", error="")


@app.post("/admin/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), csrf: str = Form(""),
          db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    owner = db.scalar(select(Owner).where(Owner.email == email.strip().lower()))
    now = datetime.now(timezone.utc)
    error = "E-Mail oder Passwort falsch."
    if owner and owner.locked_until and owner.locked_until.replace(tzinfo=timezone.utc) > now:
        error = "Zu viele Versuche. Bitte später erneut versuchen."
    elif owner and security.verify_password(owner.password_hash, password):
        csrf_token = request.session.get("csrf")
        request.session.clear()
        request.session["csrf"] = csrf_token
        request.session["pending_owner_id"] = owner.id
        return RedirectResponse("/admin/2fa", status_code=303)
    elif owner:
        owner.failed_logins += 1
        if owner.failed_logins >= MAX_FAILED_LOGINS:
            owner.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            owner.failed_logins = 0
        db.commit()
        audit(db, "anonymous", "login_failed", email)
    return render(request, "admin/login.html", error=error)


@app.get("/admin/2fa", response_class=HTMLResponse)
def twofa_form(request: Request):
    if not request.session.get("pending_owner_id"):
        return RedirectResponse("/admin/login", status_code=303)
    return render(request, "admin/2fa.html", error="")


@app.post("/admin/2fa")
def twofa(request: Request, code: str = Form(...), csrf: str = Form(""), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    owner = db.get(Owner, request.session.get("pending_owner_id") or 0)
    if owner is None:
        return RedirectResponse("/admin/login", status_code=303)
    if not security.verify_totp(security.decrypt(owner.totp_secret_enc), code):
        audit(db, owner.email, "2fa_failed")
        return render(request, "admin/2fa.html", error="Code ungültig.")
    owner.failed_logins = 0
    owner.locked_until = None
    db.commit()
    request.session.clear()
    request.session["owner_id"] = owner.id
    request.session["csrf"] = security.new_csrf_token()
    audit(db, owner.email, "login")
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/logout")
def logout(request: Request, csrf: str = Form("")):
    require_csrf(request, csrf)
    request.session.clear()
    return RedirectResponse("/", status_code=303)


# ---------------------------------------------------------------- dashboard

@app.get("/admin", response_class=HTMLResponse)
def dashboard(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    connections = db.scalars(select(Connection).order_by(Connection.platform)).all()
    drafts = db.scalars(select(Draft).order_by(Draft.created_at.desc()).limit(50)).all()
    providers = [(k, provider_for(k)) for k in PROVIDERS]
    from .models import Carousel
    carousels = db.scalars(select(Carousel).order_by(Carousel.created_at.desc()).limit(10)).all()
    from .schedule import schedules_by_draft
    return render(request, "admin/dashboard.html", default_platforms=DEFAULT_PLATFORMS, owner=owner, connections=connections, drafts=drafts,
                  schedules=schedules_by_draft(db),
                  providers=providers, stopped=automation_stopped(db), flash=request.session.pop("flash", ""),
                  carousels=carousels)


@app.post("/admin/stop")
def stop(request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
         db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    set_automation_stopped(db, True)
    audit(db, owner.email, "automation_stopped")
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/resume")
def resume(request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
           db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    set_automation_stopped(db, False)
    audit(db, owner.email, "automation_resumed")
    return RedirectResponse("/admin", status_code=303)


@app.get("/admin/log", response_class=HTMLResponse)
def log_page(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    entries = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(300)).all()
    pubs = db.scalars(select(Publication).order_by(Publication.id.desc()).limit(100)).all()
    return render(request, "admin/log.html", entries=entries, pubs=pubs)


# ---------------------------------------------------------------- OAuth connections

@app.get("/admin/connect/{key}")
def connect(key: str, request: Request, owner: Owner = Depends(current_owner)):
    provider = provider_for(key)
    if not provider.configured():
        raise HTTPException(400, f"{provider.label} ist nicht konfiguriert (.env).")
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    request.session["oauth"] = {"key": key, "state": state, "verifier": verifier}
    return RedirectResponse(provider.authorize_url(state, verifier), status_code=303)


@app.get("/admin/oauth/{key}/callback")
def oauth_callback(key: str, request: Request, code: str = "", state: str = "", error: str = "",
                   error_description: str = "", owner: Owner = Depends(current_owner),
                   db: Session = Depends(get_db)):
    pending = request.session.pop("oauth", None)
    if not pending or pending.get("key") != key or not secrets.compare_digest(pending.get("state", ""), state):
        raise HTTPException(400, "Ungültiger OAuth-Status.")
    if error or not code:
        audit(db, owner.email, f"connect_{key}_denied", error_description or error)
        request.session["flash"] = f"Verbindung abgebrochen: {error_description or error}"
        return RedirectResponse("/admin", status_code=303)
    provider = provider_for(key)
    try:
        items = provider.exchange(code, pending["verifier"])
    except OAuthError as exc:
        audit(db, owner.email, f"connect_{key}_failed", str(exc))
        request.session["flash"] = f"Fehler: {exc}"
        return RedirectResponse("/admin", status_code=303)
    for item in items:
        existing = db.scalar(select(Connection).where(Connection.platform == item.platform,
                                                      Connection.external_id == item.external_id))
        conn = existing or Connection(platform=item.platform, external_id=item.external_id)
        conn.display_name = item.display_name
        conn.access_token_enc = security.encrypt(item.access_token)
        conn.refresh_token_enc = security.encrypt(item.refresh_token) if item.refresh_token else None
        conn.expires_at = item.expires_at
        conn.scopes = ",".join(item.scopes)
        if existing is None:
            db.add(conn)
    db.commit()
    audit(db, owner.email, f"connect_{key}", ", ".join(f"{i.platform}:{i.display_name}" for i in items))
    request.session["flash"] = f"{len(items)} Konto/Konten verbunden."
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/connections/{conn_id}/delete")
def disconnect(conn_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
               db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    conn = db.get(Connection, conn_id)
    if conn:
        db.delete(conn)
        db.commit()
        audit(db, owner.email, "disconnect", f"{conn.platform}:{conn.display_name}")
    return RedirectResponse("/admin", status_code=303)


# ---------------------------------------------------------------- drafts → approve → publish

DEFAULT_PLATFORMS = ("facebook", "instagram", "threads")  # ticked on every new draft; X and LinkedIn are opt-in


def default_targets(db: Session, has_media: bool) -> str:
    """Accounts ticked on a new draft. Instagram takes no text-only posts, so it needs an image or a video."""
    return ",".join(str(c.id) for c in db.scalars(select(Connection).order_by(Connection.id)).all()
                    if c.platform in DEFAULT_PLATFORMS and (has_media or c.platform != "instagram"))


@app.post("/admin/drafts")
def create_draft(request: Request, text: str = Form(...), image_url: str = Form(""),
                 ai_generated_media: bool = Form(False), targets: list[int] = Form(default=[]),
                 csrf: str = Form(""), owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if image_url and not image_url.startswith("https://"):
        raise HTTPException(400, "Bild-URL muss mit https:// beginnen.")
    if not image_url.strip():  # Instagram is ticked by default but cannot publish text only
        no_text_only = set(db.scalars(select(Connection.id).where(Connection.platform == "instagram")).all())
        targets = [t for t in targets if t not in no_text_only]
    draft = Draft(text=text.strip()[:5000], image_url=image_url.strip(), ai_generated_media=ai_generated_media,
                  targets=",".join(str(t) for t in targets), created_by="owner")
    db.add(draft)
    db.commit()
    audit(db, owner.email, "draft_created", f"#{draft.id}")
    return RedirectResponse("/admin", status_code=303)


@app.post("/api/drafts")
def agent_create_draft(payload: dict, authorization: str = Header(""), db: Session = Depends(get_db)):
    """The agent may only propose drafts. Publishing always needs the owner's approval."""
    token = settings.agent_api_token
    if not token or not secrets.compare_digest(authorization, f"Bearer {token}"):
        raise HTTPException(401)
    if automation_stopped(db):
        raise HTTPException(423, "automation stopped by owner")
    text = str(payload.get("text", "")).strip()[:5000]
    if not text:
        raise HTTPException(422, "text required")
    image_url = str(payload.get("image_url", "")).strip()
    if image_url and not image_url.startswith("https://"):
        raise HTTPException(422, "image_url must be https")
    draft = Draft(text=text, image_url=image_url, ai_generated_media=bool(payload.get("ai_generated_media")),
                  targets=default_targets(db, bool(image_url)), created_by="agent")
    db.add(draft)
    db.commit()
    audit(db, "agent", "draft_created", f"#{draft.id}")
    return {"id": draft.id, "status": draft.status}


def _draft(db: Session, draft_id: int) -> Draft:
    draft = db.get(Draft, draft_id)
    if draft is None:
        raise HTTPException(404)
    return draft


@app.get("/admin/drafts/{draft_id}", response_class=HTMLResponse)
def draft_view(draft_id: int, request: Request, owner: Owner = Depends(current_owner),
               db: Session = Depends(get_db)):
    draft = _draft(db, draft_id)
    video_url = draft_video_url(db, draft)
    connections = db.scalars(select(Connection).order_by(Connection.platform)).all()
    pubs = db.scalars(select(Publication).where(Publication.draft_id == draft_id)).all()
    selected = {int(x) for x in draft.targets.split(",") if x}
    from .schedule import berlin, schedule_of
    sched = schedule_of(db, draft.id)
    return render(request, "admin/draft.html", draft=draft, connections=connections, selected=selected,
                  pubs=pubs, final_text=final_text(draft, video_url), stopped=automation_stopped(db),
                  images=draft_images(db, draft), video_url=video_url, no_video=NO_VIDEO if video_url else (),
                  schedule=berlin(sched.publish_at) if sched else None)


def draft_images(db: Session, draft: Draft) -> list[str]:
    """All image URLs of a draft: the slides of its carousel, otherwise the single image URL."""
    from .media.carousel import urls
    from .models import Carousel
    c = db.scalars(select(Carousel).where(Carousel.draft_id == draft.id)).first()
    if c is not None:
        return urls(c)
    return [draft.image_url] if draft.image_url else []


NO_VIDEO = ("x", "linkedin")  # platforms without video publishing here


def draft_video_url(db: Session, draft: Draft) -> str:
    """Public URL of the video attached to a draft, or "" (a draft has either a video or images)."""
    from .media.video import public_url
    from .models import DraftVideo
    v = db.scalars(select(DraftVideo).where(DraftVideo.draft_id == draft.id)).first()
    return public_url(v.id, v.file) if v is not None and v.file != "pending" else ""


def final_text(draft: Draft, video_url: str = "") -> str:
    """Text as it will be published. AI-generated media gets a visible label (AI Act Art. 50)."""
    if draft.ai_generated_media and (draft.image_url or video_url) and AI_LABEL not in draft.text:
        return f"{draft.text}\n\n{AI_LABEL}"
    return draft.text


def _clean_targets(db: Session, draft: Draft, targets: list[int]) -> str:
    """Submitted account ids as stored in Draft.targets: existing accounts only, no X/LinkedIn for a video draft."""
    allowed = {c.id for c in db.scalars(select(Connection)).all()
               if not (c.platform in NO_VIDEO and draft_video_url(db, draft))}
    return ",".join(str(t) for t in dict.fromkeys(targets) if t in allowed)


def take_ticked_targets(db: Session, draft: Draft, actor: str, targets: list[int], shown: str) -> None:
    """Approve, publish and schedule act on the accounts ticked on the page, saved or not (caller commits).
    shown: marker sent together with the checkboxes; without it the stored targets stay as they are."""
    if not shown:
        return
    new = _clean_targets(db, draft, targets)
    if not new:
        raise HTTPException(400, "Bitte zuerst Zielkonten wählen.")
    if set(new.split(",")) != set(draft.targets.split(",")):
        old, draft.targets = draft.targets, new
        audit(db, actor, "draft_targets", f"#{draft.id}: {old or '-'} → {new}")


@app.post("/admin/drafts/{draft_id}/targets")
def set_targets(draft_id: int, request: Request, targets: list[int] = Form(default=[]), csrf: str = Form(""),
                owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    draft = _draft(db, draft_id)
    if draft.status in ("published",):
        raise HTTPException(400, "Bereits veröffentlicht.")
    draft.targets = _clean_targets(db, draft, targets)
    draft.status = "draft"  # changing targets requires a fresh approval
    draft.approved_at = None
    from .schedule import clear_schedule
    clear_schedule(db, draft.id)
    db.commit()
    return RedirectResponse(f"/admin/drafts/{draft_id}", status_code=303)


@app.post("/admin/drafts/{draft_id}/approve")
def approve(draft_id: int, request: Request, csrf: str = Form(""), targets: list[int] = Form(default=[]), targets_shown: str = Form(""),
            owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    draft = _draft(db, draft_id)
    if draft.status != "draft":
        raise HTTPException(400, "Nur Entwürfe können freigegeben werden.")
    take_ticked_targets(db, draft, owner.email, targets, targets_shown)
    if not draft.targets:
        raise HTTPException(400, "Bitte zuerst Zielkonten wählen.")
    draft.status = "approved"
    draft.approved_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, owner.email, "draft_approved", f"#{draft.id}")
    return RedirectResponse(f"/admin/drafts/{draft_id}", status_code=303)


@app.post("/admin/drafts/{draft_id}/reject")
def reject(draft_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
           db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    draft = _draft(db, draft_id)
    if draft.status == "published":
        raise HTTPException(400, "Bereits veröffentlicht.")
    draft.status = "rejected"
    from .schedule import clear_schedule
    clear_schedule(db, draft.id)
    db.commit()
    audit(db, owner.email, "draft_rejected", f"#{draft.id}")
    return RedirectResponse("/admin", status_code=303)


def _fresh_token(db: Session, conn: Connection, provider) -> str:
    """Return a usable access token, refreshing it first when it expires within 5 minutes (X: 2-hour tokens)."""
    token = security.decrypt(conn.access_token_enc)
    exp = conn.expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if not (conn.refresh_token_enc and hasattr(provider, "refresh") and exp
            and exp - datetime.now(timezone.utc) < timedelta(minutes=5)):
        return token
    tok = provider.refresh(security.decrypt(conn.refresh_token_enc))
    conn.access_token_enc = security.encrypt(tok["access_token"])
    if tok.get("refresh_token"):
        conn.refresh_token_enc = security.encrypt(tok["refresh_token"])
    if tok.get("expires_in"):
        conn.expires_at = datetime.now(timezone.utc) + timedelta(seconds=int(tok["expires_in"]))
    db.flush()
    return tok["access_token"]


SPAM_SUBCODE = "2207051"


def explain_publish_error(platform: str, exc: Exception) -> str:
    """Meta words an Instagram spam block as a request limit; say what it is and what to do."""
    text = str(exc)
    if platform == "instagram" and SPAM_SUBCODE in text:
        return ("Instagram hat die Veröffentlichung als Spam-Verdacht blockiert (Code 4, Subcode 2207051: "
                "„Wir schränken bestimmte Aktivitäten ein“). Das ist kein Limit der App. Nicht erneut senden: In der "
                "Instagram-App unter Kontostatus prüfen und die Einschränkung ggf. anfechten, dann 24 Stunden warten. "
                f"Meldung von Meta: {text}")
    return text


def _instagram_post_went_out(provider, conn_external_id: str, token: str, text: str, since: datetime) -> str:
    """Id of the Instagram post that matches `text` and appeared since `since`, else "" (also when Meta cannot say)."""
    try:
        want = " ".join(text.split())[:80]
        for m in provider.recent_instagram_media(conn_external_id, token):
            if m["ts"] is not None and m["ts"] >= since and " ".join(m["caption"].split())[:80] == want:
                return m["id"]
    except Exception:  # a failed lookup must not hide the original error
        logging.getLogger("felix").warning("instagram lookup after spam answer failed", exc_info=True)
    return ""


def _instagram_carousel_block(db: Session) -> str:
    """Reason not to send another carousel to Instagram now, or "" when it may go."""
    if not settings.instagram_carousels:
        return ("Übersprungen: Instagram-Karussells sind ausgeschaltet (INSTAGRAM_CAROUSELS=false). "
                "Facebook, Threads und Einzelbilder gehen weiter.")
    limit = max(settings.instagram_carousels_per_day, 0)
    if limit == 0:  # no cap
        return ""
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    sent = 0
    for pub in db.scalars(select(Publication).where(Publication.platform == "instagram", Publication.ok.is_(True),
                                                   Publication.created_at >= since)).all():
        d = db.get(Draft, pub.draft_id)
        if d is not None and len(draft_images(db, d)) > 1:
            sent += 1
    if sent >= limit:
        return (f"Übersprungen: auf Instagram ging in den letzten 24 Stunden schon {sent} Karussell hinaus "
                f"(Grenze {limit}, INSTAGRAM_CAROUSELS_PER_DAY).")
    return ""


def publish_draft(db: Session, draft: Draft, actor: str) -> bool:
    """Send an approved draft to its targets (each target at most once). Returns True when every target is done."""
    video_url = draft_video_url(db, draft)
    text = final_text(draft, video_url)
    images = draft_images(db, draft)
    ok_all = True
    done = {p.connection_id for p in db.scalars(select(Publication).where(
        Publication.draft_id == draft.id, Publication.ok.is_(True))).all()}
    for conn_id in [int(x) for x in draft.targets.split(",") if x]:
        if conn_id in done:
            continue
        conn = db.get(Connection, conn_id)
        if conn is None or (video_url and conn.platform in NO_VIDEO):
            continue  # a video draft is never sent to X/LinkedIn (and a missing account is skipped)
        if conn.platform == "instagram" and not video_url and len(images) > 1:
            reason = _instagram_carousel_block(db)
            if reason:  # shown in the draft's results; the draft itself still counts as done, a later send retries
                db.add(Publication(draft_id=draft.id, connection_id=conn.id, platform=conn.platform, ok=False,
                                   error=reason))
                audit(db, actor, "publish_skipped", f"#{draft.id} → instagram: {reason}")
                continue
        provider_key = {"facebook": "meta", "instagram": "meta"}.get(conn.platform, conn.platform)
        provider = provider_for(provider_key)
        started = datetime.now(timezone.utc) - timedelta(minutes=2)
        own = ""
        try:
            token = _fresh_token(db, conn, provider)
            own = limit_hashtags(linkify(text, conn.platform), conn.platform)
            if video_url:
                post_id = provider.publish_video(conn.platform, conn.external_id, token, own, video_url)
            else:
                post_id = provider.publish_media(conn.platform, conn.external_id, token, own, images)
            db.add(Publication(draft_id=draft.id, connection_id=conn.id, platform=conn.platform, ok=True,
                               external_post_id=str(post_id)))
            audit(db, actor, "published", f"#{draft.id} → {conn.platform}:{conn.display_name} ({post_id})")
        except (PublishError, OAuthError) as exc:
            if conn.platform == "instagram" and SPAM_SUBCODE in str(exc) and own:
                # Instagram says "spam block" but often has published the post: look it up before calling it failed
                found = _instagram_post_went_out(provider, conn.external_id, token, own, started)
                if found:
                    db.add(Publication(draft_id=draft.id, connection_id=conn.id, platform=conn.platform, ok=True,
                                       external_post_id=found))
                    audit(db, actor, "published", f"#{draft.id} → instagram:{conn.display_name} ({found}), "
                                                  "von Instagram mit Fehler 2207051 beantwortet, Post ist aber da")
                    continue
            ok_all = False
            db.add(Publication(draft_id=draft.id, connection_id=conn.id, platform=conn.platform, ok=False,
                               error=explain_publish_error(conn.platform, exc)[:2000]))
            audit(db, actor, "publish_failed", f"#{draft.id} → {conn.platform}: {exc}")
    draft.status = "published" if ok_all else "failed"
    db.commit()
    return ok_all


@app.post("/admin/drafts/{draft_id}/publish")
def publish(draft_id: int, request: Request, csrf: str = Form(""), targets: list[int] = Form(default=[]), targets_shown: str = Form(""),
            owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    draft = _draft(db, draft_id)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    if draft.status not in ("approved", "failed"):
        raise HTTPException(400, "Nur freigegebene Entwürfe können veröffentlicht werden.")
    take_ticked_targets(db, draft, owner.email, targets, targets_shown)
    from .schedule import clear_schedule
    clear_schedule(db, draft.id)  # publishing now replaces a planned time
    publish_draft(db, draft, owner.email)
    return RedirectResponse(f"/admin/drafts/{draft_id}", status_code=303)

# Client orders (phase 2): routes live in app/orders/routes.py
from .orders import routes as _order_routes  # noqa: E402,F401
from . import offers as _offers  # noqa: E402
_offers.mount()  # own offers (app/<key>/offer.py), unless switched off in SERVICES_OFF
from .media import routes as _media_routes  # noqa: E402,F401
from .inbox import routes as _inbox_routes  # noqa: E402,F401
from . import schedule as _schedule  # noqa: E402,F401
from . import konto as _konto  # noqa: E402,F401
from . import warteliste as _warteliste  # noqa: E402,F401
from . import redaktion as _redaktion  # noqa: E402,F401
from . import entwickler as _entwickler  # noqa: E402,F401
from . import usage_routes as _usage_routes  # noqa: E402,F401
from . import shop_demo_routes as _shop_demo_routes  # noqa: E402,F401
