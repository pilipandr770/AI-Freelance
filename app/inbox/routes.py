"""Inbox: Meta webhook (DMs + comments on Felix's own page / Instagram) and the owner's review page.

Felix answers an incoming item himself (INBOX_AUTOREPLY=true, hourly limit, kill switch). What only the owner may
decide is a handoff: Felix replies once, the item stays open in /admin/inbox ("handoff") and the owner gets a
Telegram note and may send one follow-up. Anything Felix should not answer waits for the owner.
Imported at the end of app.main."""
import json
import logging
import threading
from datetime import datetime, timedelta, timezone

import httpx

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..main import _fresh_token, app, current_owner, provider_for, render, require_csrf
from ..models import AuditLog, Connection, InboxAudio, InboxItem, Owner, Setting
from ..platforms.base import OAuthError, PublishError
from ..services import audit, automation_stopped
from . import replier, telegram, voice
from . import webhook as wh

log = logging.getLogger("felix.inbox")
router = APIRouter()

PER_SENDER_PER_HOUR = 5  # more items from one sender in an hour: stored, but no Claude call (cost / spam)
CLAUDE_PER_HOUR = 60
DM_WINDOW = timedelta(hours=24)  # Meta: standard replies only within 24 h of the person's last message
OPEN = ("review", "failed", "handoff")  # statuses from which an answer may be sent (handoff: the owner's follow-up)
STALE_MINUTES = 15


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _received(ts: datetime | None) -> datetime:
    """Meta's event time, if plausible (not in the future, not older than 7 days); otherwise now."""
    now = _now()
    if ts is None or ts > now or now - ts > timedelta(days=7):
        return now
    return ts


def _drafter():
    """Tests replace app.state.inbox_drafter with a fake (no Claude call)."""
    return getattr(app.state, "inbox_drafter", None) or replier.draft


def _shortener():
    """Tests replace app.state.inbox_shortener with a fake (no Claude call)."""
    return getattr(app.state, "inbox_shortener", None) or (lambda text, platform="": replier.shorten(text, settings, platform=platform))


def _transcriber():
    """Tests replace app.state.voice_transcriber with a fake (no OpenAI call)."""
    return getattr(app.state, "voice_transcriber", None) or (lambda url: voice.transcribe(url, settings))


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
                             ref_id=inc.ref_id, text=inc.text,
                             received_at=_received(inc.ts))
            db.add(item)
            db.commit()
            if inc.audio_url:
                db.add(InboxAudio(item_id=item.id, url=inc.audio_url))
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


def _to_review(db: Session, item: InboxItem, reason: str) -> None:
    item.status = "review"
    if reason and reason not in item.reason:
        item.reason = f"{item.reason} · {reason}".strip(" ·")
    db.commit()
    who = item.sender_name or "jemand"
    _notify(f"Felix: {'Kommentar' if item.kind == 'comment' else 'Nachricht'} auf {item.platform} von {who} "
            f"wartet auf dich.\n„{item.text[:300]}“\n{settings.base_url}/admin/inbox")


def _claude_calls_last_hour(db: Session) -> int:
    since = _now() - timedelta(hours=1)
    return db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "inbox_draft", AuditLog.created_at >= since)) or 0


def process(item_id: int) -> None:
    with SessionLocal() as db:
        # claim the item: only one worker drafts it
        claimed = db.execute(update(InboxItem).where(InboxItem.id == item_id, InboxItem.status == "new")
                             .values(status="drafting", started_at=_now())).rowcount
        db.commit()
        if not claimed:
            return
        item = db.get(InboxItem, item_id)
        hour_ago = _now() - timedelta(hours=1)
        if automation_stopped(db):
            return _to_review(db, item, "Stopp-Schalter aktiv: Felix hat nicht geantwortet.")
        from_sender = db.scalar(select(func.count()).select_from(InboxItem).where(
            InboxItem.sender_id == item.sender_id, InboxItem.received_at >= hour_ago)) or 0
        if from_sender > PER_SENDER_PER_HOUR or _claude_calls_last_hour(db) >= CLAUDE_PER_HOUR:
            return _to_review(db, item, "Viele Nachrichten in kurzer Zeit: kein Entwurf (Limit).")
        clip = db.get(InboxAudio, item.id)
        if clip is not None:  # voice message: turn it into text first (audio is never stored)
            since = _now() - timedelta(hours=1)
            if (db.scalar(select(func.count()).select_from(AuditLog).where(
                    AuditLog.action == "inbox_transcribe", AuditLog.created_at >= since)) or 0) >= settings.voice_per_hour:
                return _to_review(db, item, "Viele Sprachnachrichten in kurzer Zeit: nicht transkribiert (Limit).")
            audit(db, "agent", "inbox_transcribe", f"#{item.id}")
            url = clip.url
            db.delete(clip)  # the temporary URL is not kept, whatever happens next
            db.commit()
            try:
                heard = _transcriber()(url)
            except Exception as exc:  # VoiceError, network: the owner listens to it himself
                log.warning("inbox voice %s failed: %s", item_id, type(exc).__name__)
                item.error = str(exc)[:500] if isinstance(exc, voice.VoiceError) else "Transkription fehlgeschlagen."
                return _to_review(db, item, "Sprachnachricht konnte nicht in Text umgewandelt werden: bitte selbst anhören.")
            item.text = f"{wh.VOICE_PLACEHOLDER} (automatisch transkribiert) {heard}"[:4000]
            db.commit()
        audit(db, "agent", "inbox_draft", f"#{item.id}")  # counts every Claude call for the hourly limit
        try:
            out = _drafter()(item.platform, item.kind, item.text, settings, history=_history(db, item))
        except Exception as exc:  # report to the owner instead of crashing the worker
            log.exception("inbox draft %s failed", item_id)
            item.error = f"Entwurf fehlgeschlagen: {type(exc).__name__}: {exc}"[:1000]
            return _to_review(db, item, "")
        item.category, item.reason = out["category"], out.get("reason", "")
        item.reply_text = out.get("reply", "")
        item.cost_json = json.dumps(out.get("cost") or {"drafted": True}, ensure_ascii=False)
        db.commit()
        if item.category == "ignore":
            if replier.human_topic(item.text):
                return _to_review(db, item, "Als Spam eingestuft, betrifft aber Geld/Recht/Datenschutz.")
            item.status = "ignored"
            db.commit()
            audit(db, "agent", "inbox_ignored", f"#{item.id} {item.platform}/{item.kind}: {item.reason[:200]}")
            return
        if (item.category in ("simple", "handoff") and item.reply_text and not replier.human_topic(item.text)
                and replier.too_long(item.reply_text, item.platform)):
            # too long for an automatic DM (Instagram: 1000 bytes, Cyrillic is twice as long): shorten once
            try:
                short = _shortener()(item.reply_text, item.platform)
            except Exception as exc:
                log.warning("inbox shorten %s failed: %s", item_id, type(exc).__name__)
                short = ""
            if short:
                item.reply_text = short
                item.reason = f"{item.reason} · gekürzt".strip(" ·")
                db.commit()
        action, text, why = replier.plan(item.category, item.text, item.reply_text, settings, item.platform)
        ok = action != "review"
        if action == "handoff":
            item.reply_text = text  # also the draft the owner sees if it does not go out automatically
            db.commit()
        if ok and not settings.inbox_autoreply:
            ok, why = False, "Automatische Antworten sind aus (INBOX_AUTOREPLY)."
        if ok:
            auto_sent = db.scalar(select(func.count()).select_from(InboxItem).where(
                InboxItem.replied_by == "agent", InboxItem.started_at >= hour_ago,
                InboxItem.status.in_(("auto_sent", "sending", "unclear", "handoff")))) or 0
            if auto_sent >= settings.inbox_auto_max_per_hour:
                ok, why = False, "Stundenlimit für automatische Antworten erreicht."
        if ok and automation_stopped(db):  # the owner may have pressed stop while Felix was drafting
            ok, why = False, "Stopp-Schalter aktiv: nicht gesendet."
        if not ok:
            return _to_review(db, item, why)
        item.status = "review"  # _send claims it from an open status
        db.commit()
        result = _send(db, item, text, "agent")
        if result == "ok" and action == "handoff":
            item.status = "handoff"
            item.reason = f"{item.reason} · {why}".strip(" ·")
            db.commit()
            who = item.sender_name or "jemand"
            _notify(f"Felix hat {who} auf {item.platform} geantwortet und übergibt an dich.\n„{item.text[:300]}“\n"
                    f"Felix: „{item.reply_text[:300]}“\n{settings.base_url}/admin/inbox")
        elif result != "ok":
            _notify(f"Felix: automatische Antwort auf #{item.id} nicht gesendet ({result}). "
                    f"{settings.base_url}/admin/inbox")


def _history(db: Session, item: InboxItem) -> list[tuple[str, str]]:
    """Earlier DMs with the same person (and Felix's answers), so Felix can keep a conversation going."""
    if item.kind != "dm":
        return []
    rows = db.scalars(select(InboxItem).where(
        InboxItem.kind == "dm", InboxItem.platform == item.platform, InboxItem.account_id == item.account_id,
        InboxItem.sender_id == item.sender_id, InboxItem.id < item.id).order_by(InboxItem.id.desc()).limit(5)).all()
    out: list[tuple[str, str]] = []
    for r in reversed(rows):
        out.append(("person", r.text))
        if r.status in ("sent", "auto_sent", "handoff") and r.reply_text:
            out.append(("felix", replier.strip_notes(r.reply_text)))
    return out


def _window_open(db: Session, item: InboxItem) -> bool:
    """Meta: standard replies within 24 h of the person's LAST message in this conversation."""
    latest = db.scalar(select(func.max(InboxItem.received_at)).where(
        InboxItem.kind == "dm", InboxItem.platform == item.platform, InboxItem.account_id == item.account_id,
        InboxItem.sender_id == item.sender_id)) or item.received_at
    return _now() - _aware(latest) <= DM_WINDOW


def _send(db: Session, item: InboxItem, text: str, actor: str) -> str:
    """Send the one answer to this item. Returns "ok" or an error text (also stored on the item).

    The item is claimed atomically (status → sending) before the Graph call, so it can never be answered twice;
    the final status is saved together with the reply id. A network error leaves it "unclear" (maybe delivered):
    it is never retried automatically."""
    final = replier.with_note(text or "", by_owner=actor != "agent")
    prior = item.reply_text if item.status == "handoff" else ""  # Felix's earlier reply, kept for the record
    error = ""
    if not (text or "").strip():
        error = "Antwort ist leer."
    elif not replier.fits(item.kind, final, item.platform):
        error = ("Antwort zu lang: Direktnachrichten höchstens 1000 Byte inkl. KI-Hinweis."
                 if item.kind == "dm" else "Antwort zu lang.")
    elif item.kind == "dm" and not _window_open(db, item):
        error = "24-Stunden-Fenster von Meta ist abgelaufen: bitte direkt in der App antworten."
    elif automation_stopped(db):
        error = "Stopp-Schalter aktiv."
    conn = db.scalar(select(Connection).where(Connection.platform == item.platform,
                                              Connection.external_id == item.account_id))
    if not error and conn is None:
        error = "Konto ist nicht (mehr) verbunden."
    if error:
        if item.status in OPEN:
            item.status, item.error, item.reply_text = "failed", error, text or item.reply_text
            db.commit()
        return error
    claimed = db.execute(update(InboxItem).where(InboxItem.id == item.id, InboxItem.status.in_(OPEN))
                         .values(status="sending", replied_by=actor, started_at=_now())).rowcount
    db.commit()
    if not claimed:
        return "Auf diese Nachricht wurde schon geantwortet."
    db.refresh(item)
    target = item.sender_id if item.kind == "dm" else item.external_id.rsplit(":", 1)[-1]
    try:
        provider = provider_for("threads" if item.platform == "threads" else "meta")
        token = _fresh_token(db, conn, provider)
        extra = {"account_id": conn.external_id} if item.platform == "threads" else {}
        reply_id = provider.send_reply(item.platform, item.kind, token, target, final, **extra)
    except (PublishError, OAuthError) as exc:
        item.status, item.error, item.reply_text = "failed", str(exc)[:1000], text
        db.commit()
        audit(db, actor, "inbox_reply_failed", f"#{item.id}: {exc}")
        return str(exc)
    except httpx.HTTPError as exc:
        item.status, item.reply_text = "unclear", final
        item.error = (f"Netzwerkfehler ({type(exc).__name__}): vielleicht zugestellt. Bitte in der App prüfen, "
                      "nicht erneut senden.")
        db.commit()
        audit(db, actor, "inbox_reply_unclear", f"#{item.id}: {type(exc).__name__}")
        return item.error
    item.status = "auto_sent" if actor == "agent" else "sent"
    item.reply_id, item.reply_text, item.replied_at, item.error = str(reply_id), final, _now(), ""
    if prior:
        item.reason = f"{item.reason} · Felix hatte zuerst geantwortet: „{prior[:400]}“".strip(" ·")
    db.commit()
    audit(db, actor, "inbox_replied", f"#{item.id} {item.platform}/{item.kind} → {item.sender_name or item.sender_id}")
    return "ok"


THREADS_MAX_AGE = timedelta(hours=24)  # older replies are not answered any more (e.g. after downtime)


THREADS_STATUS_KEY = "threads_poll_status"


def _set_threads_status(db: Session, text: str) -> None:
    """Remember the outcome of the last Threads poll so the owner can see it in the inbox."""
    stamp = _now().strftime("%d.%m.%Y %H:%M UTC")
    row = db.get(Setting, THREADS_STATUS_KEY)
    value = f"{stamp}: {text}"[:500]
    if row:
        row.value = value
    else:
        db.add(Setting(key=THREADS_STATUS_KEY, value=value))
    db.commit()


def poll_threads() -> list[int]:
    """Threads has no reply webhook here: read the replies under Felix's recent posts and store new ones."""
    new_ids: list[int] = []
    with SessionLocal() as db:
        if automation_stopped(db):
            return []
        conns = db.scalars(select(Connection).where(Connection.platform == "threads")).all()
        if not conns:
            _set_threads_status(db, "Kein Threads-Konto verbunden.")
        for conn in conns:
            if "threads_read_replies" not in (conn.scopes or ""):
                # connected before replies were possible: reconnect Threads first
                _set_threads_status(db, "Berechtigung threads_read_replies fehlt – bitte Threads neu verbinden.")
                continue
            try:
                provider = provider_for("threads")
                replies = provider.recent_replies(conn.external_id, _fresh_token(db, conn, provider))
            except (PublishError, OAuthError, httpx.HTTPError) as exc:
                log.warning("threads poll failed: %s", exc)
                _set_threads_status(db, f"Fehler beim Abfragen: {exc}")
                continue
            before = len(new_ids)
            for r in replies:
                ext = f"threads:reply:{r['id']}"
                ts = r["ts"]
                if ts is None or _now() - ts > THREADS_MAX_AGE:
                    continue
                if db.scalar(select(InboxItem.id).where(InboxItem.external_id == ext)):
                    continue
                item = InboxItem(platform="threads", kind="comment", account_id=conn.external_id, external_id=ext,
                                 sender_id=r["username"], sender_name="@" + r["username"] if r["username"] else "",
                                 ref_id=r["post_id"], text=r["text"][:4000], received_at=_received(ts))
                db.add(item)
                db.commit()
                new_ids.append(item.id)
            _set_threads_status(db, f"{len(replies)} Antworten unter den letzten Beiträgen gelesen, "
                                    f"{len(new_ids) - before} neu.")
    return new_ids


FB_COMMENT_MAX_AGE = timedelta(hours=24)


def poll_facebook_comments() -> list[int]:
    """Comments under the Page's posts are read here as well: Meta does not always deliver the feed webhook.
    The external id is the same as the webhook's, so a comment is stored only once, whichever path is first."""
    new_ids: list[int] = []
    with SessionLocal() as db:
        if automation_stopped(db):
            return []
        for conn in db.scalars(select(Connection).where(Connection.platform == "facebook")).all():
            try:
                provider = provider_for("meta")
                comments = provider.recent_page_comments(conn.external_id, _fresh_token(db, conn, provider))
            except (PublishError, OAuthError, httpx.HTTPError) as exc:
                log.warning("facebook comment poll failed: %s", exc)
                continue
            for c in comments:
                ext = f"facebook:comment:{c['id']}"
                if c["ts"] is None or _now() - c["ts"] > FB_COMMENT_MAX_AGE:
                    continue
                if db.scalar(select(InboxItem.id).where(InboxItem.external_id == ext)):
                    continue
                item = InboxItem(platform="facebook", kind="comment", account_id=conn.external_id, external_id=ext,
                                 sender_id=c["sender_id"], sender_name=c["sender_name"], ref_id=c["post_id"],
                                 text=c["text"][:4000], received_at=_received(c["ts"]))
                db.add(item)
                try:
                    db.commit()
                except IntegrityError:  # the webhook stored it in the meantime
                    db.rollback()
                    continue
                new_ids.append(item.id)
    return new_ids


def sweep() -> None:
    """Periodic: delete old items and recover items a restart left behind (never re-sends anything)."""
    try:
        for item_id in poll_threads():
            process(item_id)
    except Exception:
        log.exception("threads poll failed")
    try:
        for item_id in poll_facebook_comments():
            process(item_id)
    except Exception:
        log.exception("facebook comment poll failed")
    try:
        from ..schedule import publish_due
        publish_due()
    except Exception:
        log.exception("scheduled publishing failed")
    try:
        from .. import monitor
        monitor.tick()
    except Exception:
        log.exception("monitor failed")
    try:
        from .. import redaktion
        redaktion.tick()
    except Exception:
        log.exception("editorial desk failed")
    try:
        from .. import offers
        offers.housekeeping()  # own offers: restart stuck runs, erase old data
        from .. import konto
        konto.purge_old()
        from .. import warteliste
        warteliste.purge_old()
        from .. import entwickler
        entwickler.purge_old()
    except Exception:
        log.exception("offer housekeeping failed")
    with SessionLocal() as db:
        _cleanup(db)
        stale = _now() - timedelta(minutes=STALE_MINUTES)
        for item in db.scalars(select(InboxItem).where(InboxItem.status == "drafting",
                                                       InboxItem.started_at < stale)).all():
            item.status = "new"  # drafting was interrupted: draft again
        for item in db.scalars(select(InboxItem).where(InboxItem.status == "sending",
                                                       InboxItem.started_at < stale)).all():
            item.status = "unclear"
            item.error = "Senden wurde unterbrochen: vielleicht zugestellt. Bitte in der App prüfen."
        db.commit()
        pending = db.scalars(select(InboxItem.id).where(
            InboxItem.status == "new", InboxItem.received_at < _now() - timedelta(minutes=2))).all()
    for item_id in pending:
        process(item_id)


class Sweeper:
    def __init__(self, every_seconds: int = 300):
        self.every = every_seconds
        self._stop = threading.Event()

    def _loop(self):
        while not self._stop.wait(self.every):
            try:
                sweep()
            except Exception:
                log.exception("inbox sweep failed")

    def start(self):
        threading.Thread(target=self._loop, name="felix-inbox", daemon=True).start()


# ---------------------------------------------------------------- owner pages

def _item(db: Session, item_id: int) -> InboxItem:
    item = db.get(InboxItem, item_id)
    if item is None:
        raise HTTPException(404)
    return item


@router.get("/admin/inbox", response_class=HTMLResponse)
def inbox_page(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    waiting = db.scalars(select(InboxItem).where(
        InboxItem.status.in_(("new", "drafting", "sending", "review", "failed", "unclear", "handoff")))
                         .order_by(InboxItem.received_at.desc())).all()
    done = db.scalars(select(InboxItem).where(InboxItem.status.in_(("auto_sent", "sent", "ignored")))
                      .order_by(InboxItem.received_at.desc()).limit(50)).all()
    pages = db.scalars(select(Connection).where(Connection.platform == "facebook")).all()
    threads_row = db.get(Setting, THREADS_STATUS_KEY)
    return render(request, "admin/inbox.html", waiting=waiting, done=done, pages=pages,
                  threads_status=threads_row.value if threads_row else "",
                  flash=request.session.pop("flash", ""), webhook_url=f"{settings.base_url}/meta/webhook")


@router.post("/admin/inbox/{item_id}/send")
def inbox_send(item_id: int, request: Request, reply: str = Form(""), csrf: str = Form(""),
               owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    item = _item(db, item_id)
    result = _send(db, item, reply[:4000], owner.email)
    request.session["flash"] = f"Antwort auf #{item.id} gesendet." if result == "ok" else f"#{item.id}: {result}"
    return RedirectResponse("/admin/inbox", status_code=303)


@router.post("/admin/inbox/{item_id}/ignore")
def inbox_ignore(item_id: int, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
                 db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    item = _item(db, item_id)
    if item.status == "handoff":
        item.status = "auto_sent"  # Felix's reply went out; the owner closes the handoff
        db.commit()
        audit(db, owner.email, "inbox_handoff_done", f"#{item.id}")
    elif item.status in OPEN + ("new", "unclear"):
        item.status = "ignored"
        db.commit()
        audit(db, owner.email, "inbox_ignored", f"#{item.id}")
    return RedirectResponse("/admin/inbox", status_code=303)


@router.post("/admin/inbox/{item_id}/redraft")
def inbox_redraft(item_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                  owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    item = _item(db, item_id)
    if item.status in ("review", "failed", "new"):
        item.status, item.error = "new", ""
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


def _start_sweeper() -> None:
    if settings.watch_scheduler:
        Sweeper(every_seconds=120).start()  # also polls Threads replies


app.router.on_startup.append(_start_sweeper)
