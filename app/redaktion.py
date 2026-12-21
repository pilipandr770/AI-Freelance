"""Felix' editorial desk: he prepares up to three carousels a day himself, the owner approves them.

Topics come from persona/<name>/themen.md (the owner can edit the list), one section per kind of post and slot of the
day. On some mornings an AI news item takes the place of a topic (app/ki_news.py). In the afternoon Felix builds the posts for the next day; each becomes a normal draft with a suggested time.
Nothing is published without the owner's approval. The desk is off until the owner switches it on, pauses while too
many posts wait for review, and obeys the stop switch.
"""
import hashlib
import json
import logging
import re
import threading
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import ki_news, offers, persona
from .config import settings
from .db import SessionLocal, get_db
from .main import app, current_owner, render, require_csrf
from .models import Carousel, Draft, DraftSchedule, EditorialPost, NewsItem, Owner, Setting
from .schedule import BERLIN, _tell_owner, _utc, berlin, schedule_of
from .services import audit, automation_stopped

log = logging.getLogger("felix.redaktion")
SWITCH = "redaktion_on"
SLIDES, IMAGES = 6, 2
PREPARE_FROM = time(15, 0)        # from this time on tomorrow's posts are prepared
LEAD = timedelta(hours=2)         # the owner needs time to look: no post for a slot that is closer than this
GAP = timedelta(minutes=90)       # distance to other planned posts (e.g. videos)
MAX_ATTEMPTS = 2
STALE = timedelta(minutes=30)     # a build that was interrupted by a restart
_building = threading.Lock()


# ---------------------------------------------------------------- topic list

@dataclass(frozen=True)
class Topic:
    rubric: str
    label: str
    slot: int
    rules: str
    text: str
    tag: str = ""
    season: tuple[str, str] | None = None
    series: bool = False  # told in the order of the file
    detail: str = ""

    def in_season(self, day: date) -> bool:
        if not self.season:
            return True
        a, b = self.season
        d = f"{day:%Y-%m-%d}" if len(a) == 10 else f"{day:%m-%d}"
        return a <= d <= b if a <= b else (d >= a or d <= b)


def parse_topics(text: str) -> list[Topic]:
    out: list[Topic] = []
    head, rules, series = None, [], False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("## "):
            parts = [p.strip() for p in line[3:].split("|")]
            if len(parts) not in (3, 4) or (len(parts) == 4 and parts[3] != "serie") or not parts[2].isdigit():
                raise ValueError(f"themen.md: Überschrift nicht lesbar: {line}")
            head, rules, series = (parts[0], parts[1], int(parts[2])), [], len(parts) == 4
        elif line.startswith(">"):
            rules.append(line[1:].strip())
        elif line.startswith("- ") and head:
            body, tag, season = line[2:].strip(), "", None
            if m := re.match(r"\[([\w-]+)\]\s*", body):
                tag, body = m.group(1), body[m.end():]
            if m := re.match(r"\(((?:\d{4}-)?\d\d-\d\d)\.\.((?:\d{4}-)?\d\d-\d\d)\)\s*", body):
                season, body = (m.group(1), m.group(2)), body[m.end():]
            if body:
                out.append(Topic(*head, " ".join(rules), body[:500], tag, season, series))
        elif line.startswith("|") and out:
            out[-1] = replace(out[-1], detail=f"{out[-1].detail} {line[1:].strip()}".strip())
    return out


def topics(s=None) -> list[Topic]:
    """The persona's list without topics about services that are not installed."""
    s = s or settings
    path = Path(persona.folder(s)) / "themen.md"
    if not path.is_file():
        return []
    from .orders.catalog import load
    known = set(load(s)) | {o["key"] for o in offers.installed(s)}
    return [t for t in parse_topics(path.read_text(encoding="utf-8")) if not t.tag or t.tag in known]


def choose(db: Session, slot: int, day: date, pool: list[Topic]) -> Topic | None:
    """Seasonal topics first, then an unfinished series on every second post of its slot, then the least used;
    rubrics and services take turns. Same input, same choice."""
    never = datetime.min.replace(tzinfo=timezone.utc)
    count: dict[str, int] = {}
    last_rubric: dict[str, datetime] = {}
    last_tag: dict[str, datetime] = {}
    recent: set[str] = set()
    for p in db.scalars(select(EditorialPost).order_by(EditorialPost.id)).all():
        at = _utc(p.created_at)
        count[p.topic] = count.get(p.topic, 0) + 1
        last_rubric[p.rubric] = at
        last_tag[p.tag] = at
        if at > datetime.now(timezone.utc) - timedelta(days=300):
            recent.add(p.topic)
    fits = [t for t in pool if t.slot == slot and t.in_season(day) and not (t.season and t.text in recent)]
    here = {t.rubric for t in pool if t.slot == slot}
    latest = max((r for r in last_rubric if r in here), key=last_rubric.get, default="")

    def in_turn(t: Topic) -> int:  # 0 = the series' next part is due, 1 = ordinary, 2 = the series pauses or is over
        if not t.series:
            return 1
        return 0 if t.text not in count and latest != t.rubric else 2

    order = {t.text: i for i, t in enumerate(pool)}
    return min(fits, default=None, key=lambda t: (
        t.season is None, in_turn(t), order[t.text] if t.series else 0, count.get(t.text, 0), last_rubric.get(t.rubric, never), last_tag.get(t.tag, never),
        hashlib.sha256(t.text.encode()).hexdigest()))


# ---------------------------------------------------------------- slots

def slot_times() -> list[time]:
    out = []
    for raw in settings.redaktion_slots.split(",")[:3]:
        try:
            out.append(datetime.strptime(raw.strip(), "%H:%M").time())
        except ValueError:
            log.warning("REDAKTION_SLOTS: %r ignored", raw)
    return out


def _at(day: date, t: time) -> datetime:
    return datetime.combine(day, t, BERLIN).astimezone(timezone.utc)


def _planned(db: Session) -> list[datetime]:
    return [_utc(x) for x in db.scalars(select(DraftSchedule.publish_at)).all()]


def _claimed(db: Session) -> set[datetime]:
    return {_utc(x) for x in db.scalars(select(EditorialPost.publish_at).where(
        EditorialPost.publish_at.is_not(None))).all()}


def open_slots(db: Session, now: datetime) -> list[tuple[int, datetime]]:
    """Free slots that should be prepared now: the rest of today, and tomorrow from the afternoon on."""
    today = now.astimezone(BERLIN)
    days = [today.date()] + ([today.date() + timedelta(days=1)] if today.time() >= PREPARE_FROM else [])
    planned, claimed = _planned(db), _claimed(db)
    return [(i, at) for d in days for i, t in enumerate(slot_times(), 1)
            if (at := _at(d, t)) >= now + LEAD and at not in claimed
            and not any(abs(at - p) < GAP for p in planned)]


def publish_time(db: Session, post: EditorialPost, now: datetime) -> datetime:
    """The suggested time, or the next free slot when the owner approves later than that."""
    planned = _planned(db)

    def free(at: datetime) -> bool:
        return at > now + timedelta(minutes=5) and not any(abs(at - p) < GAP for p in planned)

    if post.publish_at and free(_utc(post.publish_at)):
        return _utc(post.publish_at)
    claimed = _claimed(db)
    first = now.astimezone(BERLIN).date()
    for n in range(60):
        for t in slot_times():
            at = _at(first + timedelta(days=n), t)
            if free(at) and at not in claimed:
                return at
    raise HTTPException(409, "Kein freier Platz in den nächsten 60 Tagen.")


# ---------------------------------------------------------------- building

def is_on(db: Session) -> bool:
    row = db.get(Setting, SWITCH)
    return row is not None and row.value == "1"


def waiting(db: Session) -> list[tuple[EditorialPost, Carousel, Draft]]:
    """Finished posts the owner has not decided on yet."""
    return [tuple(r) for r in db.execute(
        select(EditorialPost, Carousel, Draft).join(Carousel, Carousel.id == EditorialPost.carousel_id)
        .join(Draft, Draft.id == Carousel.draft_id).where(Draft.status == "draft")
        .order_by(EditorialPost.publish_at, EditorialPost.id)).all()]


def _notes(db: Session, t: Topic, at: datetime) -> str:
    recent = db.scalars(select(EditorialPost.topic).order_by(EditorialPost.id.desc()).limit(12)).all()
    earlier = db.scalars(select(Carousel.caption).join(EditorialPost, EditorialPost.carousel_id == Carousel.id)
                         .where(EditorialPost.topic == t.text, Carousel.caption != "")
                         .order_by(Carousel.id.desc()).limit(1)).first()
    lines = [f"Rubrik: {t.label}. {t.rules}", *([f"Stoff zu diesem Thema: {t.detail}"] if t.detail else []),
             f"Erscheint am {berlin(at):%d.%m.%Y}.",
             "Caption höchstens 450 Zeichen ohne Hashtags (Threads erlaubt 500), am Ende 3 bis 5 Hashtags."]
    if recent:
        lines.append("Zuletzt behandelt, nicht wiederholen: " + "; ".join(recent))
    if earlier:
        lines.append("Zu diesem Thema gab es schon einen Beitrag. Wähle einen neuen Blickwinkel. Früherer Text: "
                     + earlier[:600])
    return "\n".join(lines)[:20_000]


def _run(db: Session, post: EditorialPost) -> bool:
    from .media.routes import run_carousel
    post.attempts += 1
    post.started_at = datetime.now(timezone.utc)
    db.commit()
    run_carousel(post.carousel_id)
    db.expire_all()
    c = db.get(Carousel, post.carousel_id)
    return c is not None and c.status == "ready"


def build_due() -> int:
    """Build every post that is due, one after the other. Returns how many are ready for review."""
    made = failed = 0
    with SessionLocal() as db:
        while is_on(db) and not automation_stopped(db):
            now = datetime.now(timezone.utc)
            retry = db.scalars(select(EditorialPost).join(Carousel, Carousel.id == EditorialPost.carousel_id).where(
                Carousel.status != "ready", EditorialPost.attempts < MAX_ATTEMPTS,
                EditorialPost.publish_at > now).order_by(EditorialPost.id)).first()
            if retry is not None:  # we hold the lock, so an unfinished build was interrupted or has failed
                c = db.get(Carousel, retry.carousel_id)
                if c.status == "running":
                    c.status = "failed"
                    db.commit()
                post = retry
            else:
                slots = open_slots(db, now)
                if not slots or len(waiting(db)) >= settings.redaktion_max_waiting:
                    break
                number, at = slots[0]
                day = at.astimezone(BERLIN).date()
                t = choose(db, number, day, topics())
                news = None if t and t.season else ki_news.find(db, number, now)
                if news:
                    t = Topic(ki_news.RUBRIC, ki_news.LABEL, number, ki_news.sources()[1], news.title,
                              detail=ki_news.detail(news))
                if t is None:
                    log.warning("no topic for slot %s", number)
                    break
                c = Carousel(topic=t.text, notes=_notes(db, t, at), slide_count=SLIDES, image_count=IMAGES)
                db.add(c)
                db.flush()
                post = EditorialPost(publish_at=at, rubric=t.rubric, label=t.label, topic=t.text, tag=t.tag,
                                     carousel_id=c.id)
                db.add(post)
                try:
                    db.flush()
                    if news:
                        db.add(NewsItem(url=news.url, source=news.source, published_at=news.published, post_id=post.id))
                    db.commit()
                except IntegrityError:  # slot taken by someone else in the meantime
                    db.rollback()
                    break
                audit(db, "agent", "redaktion_topic", f"{berlin(at):%d.%m. %H:%M} {t.label}: {t.text}")
            if _run(db, post):
                made += 1
            elif post.attempts >= MAX_ATTEMPTS:
                failed += 1
        total = len(waiting(db))
    if made or failed:
        text = f"Redaktion: {made} neue Karussells, {total} warten auf deine Freigabe."
        if failed:
            text += f" {failed} konnten nicht erstellt werden."
        _tell_owner(f"{text}\n{settings.base_url}/admin/redaktion")
    return made


def _work() -> None:
    if not _building.acquire(blocking=False):
        return
    try:
        build_due()
    except Exception:
        log.exception("editorial build failed")
    finally:
        _building.release()


def tick() -> None:
    """Called by the sweeper. Building takes minutes, so it runs beside the inbox and the planner."""
    if _building.locked():
        return
    with SessionLocal() as db:
        if not is_on(db) or automation_stopped(db):
            return
    threading.Thread(target=_work, name="felix-redaktion", daemon=True).start()


# ---------------------------------------------------------------- owner pages

def _month_cost(db: Session) -> tuple[int, float]:
    start = datetime.now(BERLIN).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = db.scalars(select(Carousel.cost_json).join(EditorialPost, EditorialPost.carousel_id == Carousel.id)
                      .where(Carousel.status == "ready", Carousel.created_at >= start.astimezone(timezone.utc))).all()
    return len(rows), sum(float(json.loads(r or "{}").get("total_cost_eur") or 0) for r in rows)


@app.get("/admin/redaktion", response_class=HTMLResponse)
def redaktion_page(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    from .media.carousel import urls
    pool = topics()
    used = set(db.scalars(select(EditorialPost.topic)).all())
    rubrics: dict[str, dict] = {}
    for t in pool:
        r = rubrics.setdefault(t.rubric, {"label": t.label, "slot": t.slot, "all": 0, "left": 0})
        r["all"] += 1
        r["left"] += t.text not in used
    news = {n.post_id: n for n in db.scalars(select(NewsItem)).all()}
    posts = [{"post": p, "news": news.get(p.id), "draft": d, "images": urls(c), "at": berlin(p.publish_at) if p.publish_at else None,
              "late": not p.publish_at or _utc(p.publish_at) <= datetime.now(timezone.utc)}
             for p, c, d in waiting(db)]
    problems = db.execute(select(EditorialPost, Carousel).join(Carousel, Carousel.id == EditorialPost.carousel_id)
                          .where(Carousel.status != "ready").order_by(EditorialPost.id.desc()).limit(5)).all()
    planned = db.execute(select(EditorialPost, Draft, DraftSchedule)
                         .join(Carousel, Carousel.id == EditorialPost.carousel_id)
                         .join(Draft, Draft.id == Carousel.draft_id)
                         .join(DraftSchedule, DraftSchedule.draft_id == Draft.id)
                         .order_by(DraftSchedule.publish_at)).all()
    n, eur = _month_cost(db)
    return render(request, "admin/redaktion.html", on=is_on(db), stopped=automation_stopped(db), posts=posts,
                  problems=problems, planned=[(p, d, berlin(x.publish_at)) for p, d, x in planned],
                  rubrics=list(rubrics.values()), slots=[f"{t:%H:%M}" for t in slot_times()],
                  building=_building.locked(), cost_count=n, cost_eur=eur, max_waiting=settings.redaktion_max_waiting,
                  flash=request.session.pop("flash", ""))


@app.post("/admin/redaktion/switch")
def redaktion_switch(request: Request, on: str = Form(""), csrf: str = Form(""),
                     owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    row = db.get(Setting, SWITCH)
    if row is None:
        row = Setting(key=SWITCH, value="0")
        db.add(row)
    row.value = "1" if on == "1" else "0"
    db.commit()
    audit(db, owner.email, "redaktion_on" if on == "1" else "redaktion_off")
    return RedirectResponse("/admin/redaktion", status_code=303)


def _post(db: Session, post_id: int) -> tuple[EditorialPost, Draft]:
    post = db.get(EditorialPost, post_id)
    c = db.get(Carousel, post.carousel_id) if post else None
    draft = db.get(Draft, c.draft_id) if c and c.draft_id else None
    if draft is None:
        raise HTTPException(404)
    if draft.status != "draft":
        raise HTTPException(400, "Über diesen Beitrag ist schon entschieden.")
    return post, draft


def _approve(db: Session, post: EditorialPost, draft: Draft, owner: Owner) -> datetime:
    if not draft.targets:
        raise HTTPException(400, "Bitte zuerst im Entwurf Zielkonten wählen.")
    at = publish_time(db, post, datetime.now(timezone.utc))
    draft.status, draft.approved_at = "approved", datetime.now(timezone.utc)
    row = schedule_of(db, draft.id)
    if row is None:
        db.add(DraftSchedule(draft_id=draft.id, publish_at=at, created_by=owner.email))
    else:
        row.publish_at = at
    db.commit()
    audit(db, owner.email, "draft_approved", f"#{draft.id} (Redaktion) → {berlin(at):%d.%m.%Y %H:%M} (Berlin)")
    return at


@app.post("/admin/redaktion/{post_id}/approve")
def redaktion_approve(post_id: int, request: Request, text: str = Form(""), csrf: str = Form(""),
                      owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    post, draft = _post(db, post_id)
    if text.strip():
        draft.text = text.replace("\r\n", "\n").strip()[:2200]
    at = _approve(db, post, draft, owner)
    request.session["flash"] = f"Freigegeben. Erscheint am {berlin(at):%d.%m. um %H:%M}."
    return RedirectResponse("/admin/redaktion", status_code=303)


@app.post("/admin/redaktion/approve-all")
def redaktion_approve_all(request: Request, shown: str = Form(""), csrf: str = Form(""),
                          owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    """Approves exactly the posts that were on the page, not one that was finished in the meantime."""
    require_csrf(request, csrf)
    ids = {int(x) for x in shown.split(",") if x.isdigit()}
    n = 0
    for post, _, draft in waiting(db):
        if post.id in ids and draft.targets:
            _approve(db, post, draft, owner)
            n += 1
    request.session["flash"] = f"{n} Beiträge freigegeben und geplant."
    return RedirectResponse("/admin/redaktion", status_code=303)


@app.post("/admin/redaktion/{post_id}/reject")
def redaktion_reject(post_id: int, request: Request, replace: str = Form(""), csrf: str = Form(""),
                     owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    post, draft = _post(db, post_id)
    draft.status = "rejected"
    if replace:  # frees the slot; the topic still counts as used, so another one is chosen
        post.publish_at = None
    db.commit()
    audit(db, owner.email, "draft_rejected", f"#{draft.id} (Redaktion{', neues Thema' if replace else ''})")
    request.session["flash"] = ("Abgelehnt. Felix nimmt ein anderes Thema, wenn bis zum Termin noch 2 Stunden Zeit sind."
                                if replace else "Abgelehnt.")
    return RedirectResponse("/admin/redaktion", status_code=303)
