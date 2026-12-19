"""Planned publication of approved drafts, the same for every network (Meta, Threads, X, LinkedIn).

The owner approves a draft and picks a time (Europe/Berlin). The Sweeper thread (every ~2 minutes) publishes what is
due through the same code as the "Jetzt veröffentlichen" button. Scheduling never replaces approval; a changed target
list, a rejection or the stop switch cancel or hold it. A row is claimed (deleted) before publishing, so a draft is
sent at most once; a draft that is far overdue (server was down) is not published, the owner is told instead.
"""
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import SessionLocal, get_db
from .main import _draft, app, current_owner, publish_draft, require_csrf, take_ticked_targets
from .models import Draft, DraftSchedule, Owner
from .services import audit, automation_stopped

log = logging.getLogger("felix.schedule")
BERLIN = ZoneInfo("Europe/Berlin")
MIN_LEAD = timedelta(minutes=1)
MAX_AHEAD = timedelta(days=90)
MAX_LATE = timedelta(hours=6)
PER_TICK = 3


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def berlin(dt: datetime) -> datetime:
    return _utc(dt).astimezone(BERLIN)


def schedule_of(db: Session, draft_id: int) -> DraftSchedule | None:
    return db.scalars(select(DraftSchedule).where(DraftSchedule.draft_id == draft_id)).first()


def schedules_by_draft(db: Session) -> dict[int, datetime]:
    return {r.draft_id: berlin(r.publish_at) for r in db.scalars(select(DraftSchedule)).all()}


def clear_schedule(db: Session, draft_id: int) -> None:
    """Drop the planned time (caller commits)."""
    db.execute(delete(DraftSchedule).where(DraftSchedule.draft_id == draft_id))


def parse_local(value: str, now: datetime | None = None) -> datetime:
    """'2026-12-19T18:00' (browser datetime-local, Berlin time) -> UTC datetime; ValueError when unusable."""
    now = now or datetime.now(timezone.utc)
    try:
        local = datetime.strptime(value.strip(), "%Y-%m-%dT%H:%M").replace(tzinfo=BERLIN)
    except ValueError:
        raise ValueError("Ungültiges Datum.") from None
    at = local.astimezone(timezone.utc)
    if at < now + MIN_LEAD:
        raise ValueError("Der Zeitpunkt muss in der Zukunft liegen.")
    if at > now + MAX_AHEAD:
        raise ValueError("Der Zeitpunkt liegt zu weit in der Zukunft (höchstens 90 Tage).")
    return at


@app.post("/admin/drafts/{draft_id}/schedule")
def schedule_draft(draft_id: int, request: Request, publish_at: str = Form(""), csrf: str = Form(""),
                   targets: list[int] = Form(default=[]), targets_shown: str = Form(""),
                   owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    draft = _draft(db, draft_id)
    if draft.status != "approved":
        raise HTTPException(400, "Nur freigegebene Entwürfe können geplant werden.")
    try:
        at = parse_local(publish_at)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    take_ticked_targets(db, draft, owner.email, targets, targets_shown)
    row = schedule_of(db, draft.id)
    if row is None:
        db.add(DraftSchedule(draft_id=draft.id, publish_at=at, created_by=owner.email))
    else:
        row.publish_at, row.created_by = at, owner.email
    db.commit()
    audit(db, owner.email, "draft_scheduled", f"#{draft.id} → {berlin(at):%d.%m.%Y %H:%M} (Berlin)")
    return RedirectResponse(f"/admin/drafts/{draft_id}", status_code=303)


@app.post("/admin/drafts/{draft_id}/unschedule")
def unschedule_draft(draft_id: int, request: Request, csrf: str = Form(""),
                     owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    draft = _draft(db, draft_id)
    clear_schedule(db, draft.id)
    db.commit()
    audit(db, owner.email, "draft_unscheduled", f"#{draft.id}")
    return RedirectResponse(f"/admin/drafts/{draft_id}", status_code=303)


def _tell_owner(text: str) -> None:
    try:
        from .inbox.routes import _notify
        _notify(text)
    except Exception:
        log.exception("could not notify the owner")


def publish_due() -> list[int]:
    """Publish approved drafts whose time has come. Returns the ids that were attempted."""
    attempted: list[int] = []
    with SessionLocal() as db:
        if automation_stopped(db):
            return []  # the stop switch holds everything; plans stay and run after "resume"
        now = datetime.now(timezone.utc)
        due = db.scalars(select(DraftSchedule).where(DraftSchedule.publish_at <= now)
                         .order_by(DraftSchedule.publish_at).limit(PER_TICK)).all()
        for row in due:
            draft_id, planned = row.draft_id, _utc(row.publish_at)
            db.delete(row)
            db.commit()  # claim first: never twice
            draft = db.get(Draft, draft_id)
            if draft is None or draft.status != "approved":
                continue
            if now - planned > MAX_LATE:
                audit(db, "scheduler", "schedule_missed", f"#{draft_id} (geplant {berlin(planned):%d.%m.%Y %H:%M})")
                _tell_owner(f"Geplanter Beitrag #{draft_id} wurde nicht veröffentlicht: Der Zeitpunkt "
                            f"({berlin(planned):%d.%m. %H:%M}) lag zu weit zurück. Bitte im Admin prüfen.")
                continue
            attempted.append(draft_id)
            ok = publish_draft(db, draft, "scheduler")
            _tell_owner(f"Geplanter Beitrag #{draft_id} " + ("wurde veröffentlicht." if ok else
                        "konnte nicht überall veröffentlicht werden. Bitte im Admin prüfen."))
    return attempted
