"""Inbox: Meta webhook (DMs + comments on Felix's own page / Instagram) and the owner's review page.

Felix only answers an incoming item, once. Simple questions may be answered automatically (INBOX_AUTOREPLY=true,
hourly limit, kill switch); everything else waits in /admin/inbox and the owner gets a Telegram note.
Imported at the end of app.main."""
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..main import _fresh_token, app, current_owner, provider_for, render, require_csrf
from ..models import Connection, InboxItem, Owner
from ..platforms.base import OAuthError, PublishError
from ..services import audit, automation_stopped
from . import replier, telegram
from . import webhook as wh

log = logging.getLogger("felix.inbox")
router = APIRouter()

PER_SENDER_PER_HOUR = 5  # more items from one sender in an hour: stored, but no Claude call (cost / spam)
CLAUDE_PER_HOUR = 60
DM_WINDOW = timedelta(hours=24)  # Meta: standard replies only within 24 h of the person's last message
OPEN = ("new", "review", "failed")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _drafter():
    """Tests replace app.state.inbox_drafter with a fake (no Claude call)."""
    return getattr(app.state, "inbox_drafter", None) or replier.draft


def _notify(text: str) -> None:
    fn = getattr(app.state, "owner_notifier", None)
    (fn or (lambda t: telegram.notify_owner(t, settings)))(text)


# ---------------------------------------------------------------- webhook

@router.get("/meta/webhook", response_class=PlainTextResponse)
def webhook_verify(request: Request):
    q = request.query_params
    token = settings.meta_webhook_verify_token
    if q.get("hub.mode") == "subscribe" and token and q.get("hub.verify_token") == token:
        return q.get("hub.challenge", "")
    raise HTTPException(403)


@router.post("/meta/webhook")
async def webhook_receive(request: Request, background: BackgroundTasks):
    body = await request.body()
    if not wh.signature_ok(body, request.headers.get("x-hub-signature-256", ""), settings.meta_app_secret):
        raise HTTPException(403)
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400)
    new_ids: list[int] = []
    with SessionLocal() as db:
        own = {(c.platform, c.external_id) for c in db.scalars(
            select(Connection).where(Connection.platform.in_(("facebook", "instagram")))).all()}
        for inc in wh.parse(payload, own):
            if db.scalar(select(InboxItem.id).where(InboxItem.external_id == inc.external_id)):
                continue  # Meta retries deliveries
            item = InboxItem(platform=inc.platform, kind=inc.kind, account_id=inc.account_id,
                             external_id=inc.external_id, sender_id=inc.sender_id, sender_name=inc.sender_name,
                             ref_id=inc.ref_id, text=inc.text)
            db.add(item)
            db.commit()
            new_ids.append(item.id)
    for i in new_ids:
        background.add_task(process, i)
    return {"ok": True}


# ---------------------------------------------------------------- processing

def _cleanup(db: Session) -> None:
    cutoff = _now() - timedelta(days=max(1, settings.inbox_retention_days))
    db.execute(delete(InboxItem).where(InboxItem.received_at < cutoff))
    db.commit()


def process(item_id: int) -> None:
    with SessionLocal() as db:
        _cleanup(db)
        item = db.get(InboxItem, item_id)
        if item is None or item.status != "new":
            return
        hour_ago = _now() - timedelta(hours=1)
        if automation_stopped(db):
            item.status, item.reason = "review", "Stopp-Schalter aktiv: Felix hat nicht geantwortet."
            db.commit()
            return
        from_sender = db.scalar(select(func.count()).select_from(InboxItem).where(
            InboxItem.sender_id == item.sender_id, InboxItem.received_at >= hour_ago)) or 0
        drafted = db.scalar(select(func.count()).select_from(InboxItem).where(
            InboxItem.received_at >= hour_ago, InboxItem.cost_json != "{}")) or 0
        if from_sender > PER_SENDER_PER_HOUR or drafted >= CLAUDE_PER_HOUR:
            item.status, item.reason = "review", "Viele Nachrichten in kurzer Zeit: kein Entwurf (Limit)."
            db.commit()
            return
        item.status = "drafting"
        db.commit()
        try:
            out = _drafter()(item.platform, item.kind, item.text, settings)
        except Exception as exc:  # report to the owner instead of crashing the worker
            log.exception("inbox draft %s failed", item_id)
            item.status, item.error = "review", f"Entwurf fehlgeschlagen: {type(exc).__name__}: {exc}"[:1000]
            db.commit()
            _notify(f"Felix: neue Nachricht ({item.platform}), Entwurf fehlgeschlagen. {settings.base_url}/admin/inbox")
            return
        item.category, item.reason = out["category"], out.get("reason", "")
        item.reply_text = out.get("reply", "")
        item.cost_json = json.dumps(out.get("cost") or {"drafted": True}, ensure_ascii=False)
        if item.category == "ignore":
            item.status = "ignored"
            db.commit()
            audit(db, "agent", "inbox_ignored", f"#{item.id} {item.platform}/{item.kind}: {item.reason[:200]}")
            return
        ok, why = replier.may_autosend(item.category, item.text, item.reply_text, settings)
        auto_sent = db.scalar(select(func.count()).select_from(InboxItem).where(
            InboxItem.status == "auto_sent", InboxItem.replied_at >= hour_ago)) or 0
        if ok and not settings.inbox_autoreply:
            ok, why = False, "Automatische Antworten sind aus (INBOX_AUTOREPLY)."
        if ok and auto_sent >= settings.inbox_auto_max_per_hour:
            ok, why = False, "Stundenlimit für automatische Antworten erreicht."
        if ok:
            try:
                _send(db, item, item.reply_text, "agent")
                item.status = "auto_sent"
                db.commit()
                return
            except (PublishError, OAuthError) as exc:
                why = f"Automatisch senden fehlgeschlagen: {exc}"
        item.status = "review"
        if why and why not in item.reason:
            item.reason = f"{item.reason} · {why}".strip(" ·")
        db.commit()
        who = item.sender_name or "jemand"
        _notify(f"Felix: {'Kommentar' if item.kind == 'comment' else 'Nachricht'} auf {item.platform} von {who} "
                f"wartet auf dich.\n„{item.text[:300]}“\n{settings.base_url}/admin/inbox")


def _send(db: Session, item: InboxItem, text: str, actor: str) -> None:
    """Send the one answer to this item. Raises PublishError/OAuthError."""
    if item.status not in OPEN and item.status != "drafting":
        raise PublishError("Auf diese Nachricht wurde schon geantwortet.")
    text = (text or "").strip()
    if not text:
        raise PublishError("Antwort ist leer.")
    if item.kind == "dm" and _now() - _aware(item.received_at) > DM_WINDOW:
        raise PublishError("24-Stunden-Fenster von Meta ist abgelaufen: bitte direkt in der App antworten.")
    conn = db.scalar(select(Connection).where(Connection.platform == item.platform,
                                              Connection.external_id == item.account_id))
    if conn is None:
        raise PublishError("Konto ist nicht (mehr) verbunden.")
    provider = provider_for("meta")
    token = _fresh_token(db, conn, provider)
    target = item.sender_id if item.kind == "dm" else item.external_id.rsplit(":", 1)[-1]
    final = replier.with_note(text)
    item.reply_id = provider.send_reply(item.platform, item.kind, token, target, final)
    item.reply_text, item.replied_at, item.error = final, _now(), ""
    db.commit()
    audit(db, actor, "inbox_replied", f"#{item.id} {item.platform}/{item.kind} → {item.sender_name or item.sender_id}")


# ---------------------------------------------------------------- owner pages

def _item(db: Session, item_id: int) -> InboxItem:
    item = db.get(InboxItem, item_id)
    if item is None:
        raise HTTPException(404)
    return item


@router.get("/admin/inbox", response_class=HTMLResponse)
def inbox_page(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    waiting = db.scalars(select(InboxItem).where(InboxItem.status.in_(("new", "drafting", "review", "failed")))
                         .order_by(InboxItem.received_at.desc())).all()
    done = db.scalars(select(InboxItem).where(InboxItem.status.in_(("auto_sent", "sent", "ignored")))
                      .order_by(InboxItem.received_at.desc()).limit(50)).all()
    pages = db.scalars(select(Connection).where(Connection.platform == "facebook")).all()
    return render(request, "admin/inbox.html", waiting=waiting, done=done, pages=pages,
                  flash=request.session.pop("flash", ""), webhook_url=f"{settings.base_url}/meta/webhook")


@router.post("/admin/inbox/{item_id}/send")
def inbox_send(item_id: int, request: Request, reply: str = Form(""), csrf: str = Form(""),
               owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    item = _item(db, item_id)
    if item.status not in OPEN:
        request.session["flash"] = f"#{item.id}: bereits erledigt ({item.status})."
        return RedirectResponse("/admin/inbox", status_code=303)
    try:
        _send(db, item, reply[:replier.MAX_REPLY * 2], owner.email)
        item.status = "sent"
        db.commit()
        request.session["flash"] = f"Antwort auf #{item.id} gesendet."
    except (PublishError, OAuthError) as exc:
        item.status, item.error = "failed", str(exc)[:1000]
        item.reply_text = reply
        db.commit()
        audit(db, owner.email, "inbox_reply_failed", f"#{item.id}: {exc}")
        request.session["flash"] = f"Fehler: {exc}"
    return RedirectResponse("/admin/inbox", status_code=303)


@router.post("/admin/inbox/{item_id}/ignore")
def inbox_ignore(item_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                 db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    item = _item(db, item_id)
    if item.status in OPEN:
        item.status = "ignored"
        db.commit()
        audit(db, owner.email, "inbox_ignored", f"#{item.id}")
    return RedirectResponse("/admin/inbox", status_code=303)


@router.post("/admin/inbox/{item_id}/redraft")
def inbox_redraft(item_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                  owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    item = _item(db, item_id)
    if item.status in ("review", "failed"):
        item.status, item.error, item.cost_json = "new", "", "{}"
        db.commit()
        background.add_task(process, item.id)
    return RedirectResponse("/admin/inbox", status_code=303)


@router.post("/admin/inbox/subscribe")
def inbox_subscribe(request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                    db: Session = Depends(get_db)):
    """Subscribe each connected Facebook page (with its Instagram account) to message/comment webhooks."""
    require_csrf(request, csrf)
    provider = provider_for("meta")
    results = []
    for conn in db.scalars(select(Connection).where(Connection.platform == "facebook")).all():
        try:
            provider.subscribe_page(conn.external_id, _fresh_token(db, conn, provider))
            results.append(f"{conn.display_name}: ok")
        except (PublishError, OAuthError) as exc:
            results.append(f"{conn.display_name}: {exc}")
    audit(db, owner.email, "inbox_subscribe", "; ".join(results) or "keine Seite")
    request.session["flash"] = "; ".join(results) or "Keine Facebook-Seite verbunden."
    return RedirectResponse("/admin/inbox", status_code=303)


app.include_router(router)
