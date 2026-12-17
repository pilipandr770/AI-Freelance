"""Meta webhook (messages and comments to Felix's own accounts) and the admin inbox.

Imported at the end of app.main. Felix only answers: a reply always belongs to one incoming message or comment, and
goes out only when the owner presses "Senden"."""
import json
import logging
import secrets
from datetime import datetime, timezone

from fastapi import BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import inbox
from .config import settings
from .db import SessionLocal, get_db
from .main import _fresh_token, app, current_owner, provider_for, render, require_csrf
from .models import Connection, InboxItem, Owner
from .platforms.base import OAuthError, PublishError
from .services import audit, automation_stopped

log = logging.getLogger("felix.inbox")


def _writer():
    """Tests replace app.state.reply_writer with a fake (no Claude call)."""
    return getattr(app.state, "reply_writer", None) or (
        lambda item, history=None: inbox.write_reply(item, settings, history=history))


def conversation(db: Session, item: InboxItem) -> list[InboxItem]:
    """Earlier direct messages from the same person to the same account (comments are answered one by one)."""
    if item.kind != "dm":
        return []
    return db.scalars(select(InboxItem).where(
        InboxItem.kind == "dm", InboxItem.connection_id == item.connection_id, InboxItem.sender_id == item.sender_id,
        InboxItem.id < item.id).order_by(InboxItem.id.desc()).limit(10)).all()[::-1]


def draft_replies(ids: list[int]) -> None:
    with SessionLocal() as db:
        for item_id in ids:
            item = db.get(InboxItem, item_id)
            if item is None or item.status != "new" or automation_stopped(db):
                continue
            try:
                item.reply_text, item.needs_owner = _writer()(item, history=conversation(db, item))
                item.status, item.error = "drafted", ""
            except Exception as exc:  # noqa: BLE001 - keep the message, show the error in the admin
                log.warning("inbox draft #%s failed: %s", item_id, exc)
                item.error = f"Entwurf fehlgeschlagen: {exc}"[:1000]
            db.commit()


@app.get("/meta/webhook", response_class=PlainTextResponse)
def webhook_verify(request: Request):
    q = request.query_params
    token = settings.meta_webhook_verify_token
    if token and q.get("hub.mode") == "subscribe" and secrets.compare_digest(q.get("hub.verify_token", ""), token):
        return q.get("hub.challenge", "")
    raise HTTPException(403)


@app.post("/meta/webhook")
async def webhook_receive(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    if not settings.meta_webhook_verify_token:
        raise HTTPException(404)
    body = await request.body()
    if not inbox.signature_ok(body, request.headers.get("x-hub-signature-256", ""), settings.meta_app_secret):
        raise HTTPException(403)
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400)
    conns = db.scalars(select(Connection).where(Connection.platform.in_(("facebook", "instagram")))).all()
    own = {c.external_id: (c.id, c.platform) for c in conns}
    new_ids = []
    for ev in inbox.parse_events(payload, own):
        if db.scalar(select(InboxItem.id).where(InboxItem.external_id == ev["external_id"])):
            continue  # Meta retries deliveries
        item = InboxItem(**ev)
        db.add(item)
        db.flush()
        new_ids.append(item.id)
    # retention: 12 months (privacy policy, section 4a)
    cutoff = datetime.now(timezone.utc) - inbox.RETENTION
    for old in db.scalars(select(InboxItem).where(InboxItem.received_at < cutoff)).all():
        db.delete(old)
    db.commit()
    if new_ids:
        audit(db, "meta", "inbox_received", ", ".join(f"#{i}" for i in new_ids))
        background.add_task(draft_replies, new_ids)
    return {"ok": True}  # Meta expects 200 quickly; drafting runs in the background


@app.get("/admin/inbox", response_class=HTMLResponse)
def inbox_page(request: Request, show: str = "open", owner: Owner = Depends(current_owner),
               db: Session = Depends(get_db)):
    q = select(InboxItem).order_by(InboxItem.received_at.desc()).limit(100)
    if show == "open":
        q = q.where(InboxItem.status.in_(("new", "drafted", "failed")))
    items = db.scalars(q).all()
    pages = db.scalars(select(Connection).where(Connection.platform == "facebook")).all()
    return render(request, "admin/inbox.html", items=items, pages=pages, show=show,
                  webhook_url=f"{settings.base_url}/meta/webhook",
                  webhook_on=bool(settings.meta_webhook_verify_token), stopped=automation_stopped(db),
                  window_open={i.id: inbox.dm_window_open(i.received_at) for i in items if i.kind == "dm"},
                  flash=request.session.pop("flash", ""))


def _item(db: Session, item_id: int) -> InboxItem:
    item = db.get(InboxItem, item_id)
    if item is None:
        raise HTTPException(404)
    return item


@app.post("/admin/inbox/{item_id}/send")
def inbox_send(item_id: int, request: Request, reply_text: str = Form(...), csrf: str = Form(""),
               owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    item = _item(db, item_id)
    if item.status in ("sent", "rejected"):
        raise HTTPException(400, "Bereits erledigt.")
    text = reply_text.strip()[:inbox.MAX_REPLY]
    if not text:
        raise HTTPException(400, "Antwort ist leer.")
    item.reply_text = text
    conn = db.get(Connection, item.connection_id)
    try:
        if conn is None:
            raise PublishError("Konto ist nicht mehr verbunden.")
        if item.kind == "dm" and not inbox.dm_window_open(item.received_at):
            raise PublishError("Meta erlaubt Antworten auf Direktnachrichten nur innerhalb von 24 Stunden.")
        provider = provider_for("meta")
        token = _fresh_token(db, conn, provider)
        if item.kind == "dm":
            ref = provider.reply_message(token, item.sender_id, text)
        else:
            ref = provider.reply_comment(item.platform, item.external_id, token, text)
        item.status, item.error, item.reply_external_id = "sent", "", ref
        item.sent_at = datetime.now(timezone.utc)
        request.session["flash"] = "Antwort gesendet."
    except (PublishError, OAuthError) as exc:
        item.status, item.error = "failed", str(exc)[:1000]
        if "permission" in str(exc).lower() or "(#10)" in str(exc) or "(#200)" in str(exc):
            item.error += " (Meta neu verbinden: Rechte für Nachrichten/Kommentare fehlen)"
        request.session["flash"] = f"Fehler: {item.error}"
    db.commit()
    audit(db, owner.email, "inbox_reply_" + item.status, f"#{item.id} {item.platform} {item.kind}: {text[:200]}")
    return RedirectResponse("/admin/inbox", status_code=303)


@app.post("/admin/inbox/{item_id}/reject")
def inbox_reject(item_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                 db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    item = _item(db, item_id)
    if item.status != "sent":
        item.status = "rejected"
        db.commit()
        audit(db, owner.email, "inbox_rejected", f"#{item.id}")
    return RedirectResponse("/admin/inbox", status_code=303)


@app.post("/admin/inbox/{item_id}/redraft")
def inbox_redraft(item_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                  owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    item = _item(db, item_id)
    if item.status != "sent":
        item.status, item.error = "new", ""
        db.commit()
        background.add_task(draft_replies, [item.id])
        request.session["flash"] = "Felix schreibt neu. Seite gleich neu laden."
    return RedirectResponse("/admin/inbox", status_code=303)


@app.post("/admin/inbox/subscribe/{conn_id}")
def inbox_subscribe(conn_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                    db: Session = Depends(get_db)):
    """Subscribe the app to the Page's webhooks (Messenger + Instagram messages and comments)."""
    require_csrf(request, csrf)
    conn = db.get(Connection, conn_id)
    if conn is None or conn.platform != "facebook":
        raise HTTPException(404)
    try:
        provider = provider_for("meta")
        provider.subscribe_page(conn.external_id, _fresh_token(db, conn, provider))
        request.session["flash"] = f"Webhooks für {conn.display_name} abonniert."
        audit(db, owner.email, "inbox_subscribed", conn.display_name)
    except (PublishError, OAuthError) as exc:
        request.session["flash"] = f"Fehler: {exc}"
    return RedirectResponse("/admin/inbox", status_code=303)
