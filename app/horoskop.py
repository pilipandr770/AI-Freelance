"""Horoscope chat on the Felix website.

The visitor chats with the astrolog service (the owner's own Lal-Kitab/Jyotish
bot on the same server) through this site: the browser only talks to Felix,
Felix forwards to the astrolog's closed web API with a shared key. The astrolog
answers in the visitor's language, takes the birth data, sends a Stripe link
(same Stripe account, promotion codes allowed) and delivers the PDF here.

The visitor is identified by a random id in a long-lived, http-only cookie;
the id never appears in a URL. Nothing of the conversation is stored by Felix.
"""
import logging
import secrets
import time
from collections import defaultdict, deque

import httpx
from fastapi import Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import security
from .config import settings
from .main import app, render

log = logging.getLogger(__name__)

TERMS_VERSION = "2026-12-18"
COOKIE = "felix_horoskop"
COOKIE_DAYS = 60
MAX_TEXT = 1000
MAX_PER_HOUR = 40
_sent: dict[str, deque] = defaultdict(deque)


def enabled() -> bool:
    return bool(settings.astrolog_api_url and settings.astrolog_api_key)


def _api(method: str, path: str, **kw) -> httpx.Response:
    return httpx.request(method, settings.astrolog_api_url + path, timeout=20,
                         headers={"X-Web-Key": settings.astrolog_api_key}, **kw)


def _visitor(request: Request) -> str | None:
    vid = request.cookies.get(COOKIE, "")
    return vid if 20 <= len(vid) <= 64 and vid.replace("-", "").replace("_", "").isalnum() else None


def _check(request: Request, csrf: str) -> str:
    if not enabled():
        raise HTTPException(404)
    if not security.csrf_ok(request.session.get("csrf"), csrf):
        raise HTTPException(400, "Seite bitte neu laden.")
    vid = _visitor(request)
    if vid is None:
        raise HTTPException(400, "Bitte zuerst den Hinweisen zustimmen.")
    return vid


def _rate_ok(vid: str) -> bool:
    now = time.monotonic()
    q = _sent[vid]
    while q and now - q[0] > 3600:
        q.popleft()
    if len(q) >= MAX_PER_HOUR:
        return False
    q.append(now)
    return True


@app.get("/horoskop")
def horoskop_page(request: Request):
    return render(request, "public/horoskop.html", enabled=enabled(), started=_visitor(request) is not None,
                  price=settings.horoskop_price, paid=request.query_params.get("bezahlt") == "1",
                  cancelled=request.query_params.get("abgebrochen") == "1")


@app.get("/horoskop/bedingungen")
def horoskop_terms(request: Request):
    return render(request, "public/horoskop_bedingungen.html", price=settings.horoskop_price, version=TERMS_VERSION)


@app.post("/horoskop/start")
async def horoskop_start(request: Request, x_csrf: str = Header("")):
    if not enabled():
        raise HTTPException(404)
    if not security.csrf_ok(request.session.get("csrf"), x_csrf):
        raise HTTPException(400, "Seite bitte neu laden.")
    body = await request.json()
    if body.get("zustimmung") is not True or body.get("widerruf") is not True:
        raise HTTPException(400, "Bitte beiden Hinweisen zustimmen.")
    log.info("horoskop consent: terms %s", TERMS_VERSION)  # no personal data: the visitor id is not logged
    resp = JSONResponse({"ok": True})
    if _visitor(request) is None:
        resp.set_cookie(COOKIE, secrets.token_urlsafe(24), max_age=COOKIE_DAYS * 86400, httponly=True,
                        secure=settings.cookie_secure, samesite="lax", path="/horoskop")
    return resp


@app.post("/horoskop/nachricht")
async def horoskop_message(request: Request, x_csrf: str = Header("")):
    vid = _check(request, x_csrf)
    body = await request.json()
    text = str(body.get("text") or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise HTTPException(400, f"Bitte 1 bis {MAX_TEXT} Zeichen.")
    if not _rate_ok(vid):
        raise HTTPException(429, "Zu viele Nachrichten. Bitte später weiterschreiben.")
    try:
        r = _api("POST", "/api/web/message", json={"session": vid, "text": text})
        r.raise_for_status()
    except httpx.HTTPError:
        log.exception("astrolog: sending a message failed")
        raise HTTPException(502, "Der Astrologie-Dienst ist gerade nicht erreichbar. Bitte gleich noch einmal.")
    return {"ok": True}


@app.get("/horoskop/nachrichten")
def horoskop_messages(request: Request, after: int = 0):
    if not enabled():
        raise HTTPException(404)
    vid = _visitor(request)
    if vid is None:
        return {"messages": [], "busy": False}
    try:
        r = _api("GET", "/api/web/messages", params={"session": vid, "after": max(after, 0)})
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError):
        log.exception("astrolog: polling failed")
        raise HTTPException(502, "Der Astrologie-Dienst ist gerade nicht erreichbar.")
    msgs = [{"id": int(m["id"]), "kind": m.get("kind") if m.get("kind") in ("text", "document") else "text",
             "text": str(m.get("text") or "")} for m in data.get("messages", [])]
    return {"messages": msgs, "busy": bool(data.get("busy"))}


@app.get("/horoskop/datei/{msg_id}")
def horoskop_file(msg_id: int, request: Request):
    if not enabled():
        raise HTTPException(404)
    vid = _visitor(request)
    if vid is None:
        raise HTTPException(404)
    try:
        r = _api("GET", f"/api/web/file/{msg_id}", params={"session": vid})
    except httpx.HTTPError:
        log.exception("astrolog: file download failed")
        raise HTTPException(502)
    if r.status_code != 200 or not r.content.startswith(b"%PDF"):
        raise HTTPException(404)
    return Response(r.content, media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="Horoskop.pdf"', "Cache-Control": "private, no-store"})
