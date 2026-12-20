"""Felix' editorial desk: he picks the topics himself (from persona/<name>/themen.json) and prepares carousel drafts
every day. The topic bank is data, written by the owner; Claude only writes the slides for a given topic, so he
cannot wander off. Nothing is ever published without the owner's approval (the result is a normal Draft)."""
import json
import logging
import re
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from .config import Settings, settings as default_settings
from .models import Carousel, Draft, Setting
from .persona import folder
from .services import audit, automation_stopped

log = logging.getLogger("felix.redaktion")
BERLIN = ZoneInfo("Europe/Berlin")
MARK = re.compile(r"^\[Redaktion:([\w-]+)\]")
LAST_DAY_KEY = "redaktion_last_day"
SLOTS = ("08:30", "12:30", "18:30", "20:30")  # suggested publishing times in the notice


def load_topics(s: Settings | None = None) -> list[dict]:
    path = folder(s or default_settings) / "themen.json"
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        log.error("themen.json is not valid JSON")
        return []
    return [t for t in raw if isinstance(t, dict) and t.get("id") and t.get("title")]


def _last_used(db) -> dict[str, datetime]:
    out: dict[str, datetime] = {}
    for notes, created in db.execute(select(Carousel.notes, Carousel.created_at).where(Carousel.notes.like("[Redaktion:%"))):
        m = MARK.match(notes or "")
        if m and (m.group(1) not in out or created > out[m.group(1)]):
            out[m.group(1)] = created
    return out


def pick(db, topics: list[dict], n: int) -> list[dict]:
    """Rotate through the categories; inside a category take the topic that was used longest ago (never used first).
    Deterministic, no repeats before every topic of its category has had its turn."""
    if not topics or n <= 0:
        return []
    last = _last_used(db)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)

    def used(t):
        v = last.get(t["id"])
        return epoch if v is None else (v if v.tzinfo else v.replace(tzinfo=timezone.utc))

    by_cat: dict[str, list[dict]] = defaultdict(list)
    for t in topics:
        by_cat[t.get("category", "")].append(t)
    cat_last = {c: max(used(t) for t in ts) for c, ts in by_cat.items()}
    order = sorted(by_cat, key=lambda c: (cat_last[c], c))
    chosen: list[dict] = []
    taken: set[str] = set()
    i = 0
    while len(chosen) < min(n, len(topics)):
        cat = order[i % len(order)]
        i += 1
        free = [t for t in by_cat[cat] if t["id"] not in taken]
        if not free:
            if i > len(order) * 3:
                break
            continue
        t = min(free, key=lambda x: (used(x), topics.index(x)))
        taken.add(t["id"])
        chosen.append(t)
    return chosen


def _berlin_midnight_utc(now: datetime) -> datetime:
    local = now.astimezone(BERLIN).replace(hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(timezone.utc)


def plan_day(db, s: Settings | None = None, *, now: datetime | None = None, force: bool = False) -> tuple[list[int], str]:
    """Create today's queued carousels. Returns (ids, reason_if_none)."""
    s = s or default_settings
    now = now or datetime.now(timezone.utc)
    if automation_stopped(db):
        return [], "Stopp-Schalter aktiv."
    topics = load_topics(s)
    if not topics:
        return [], "Keine Themenliste (themen.json) gefunden."
    open_drafts = db.scalar(select(func.count()).select_from(Draft).where(Draft.created_by == "agent", Draft.status == "draft")) or 0
    if open_drafts >= s.redaktion_max_open:
        return [], f"{open_drafts} Entwürfe warten noch auf Ihre Freigabe (Grenze {s.redaktion_max_open})."
    since = _berlin_midnight_utc(now)
    today = db.scalar(select(func.count()).select_from(Carousel).where(
        Carousel.notes.like("[Redaktion:%"), Carousel.created_at >= since)) or 0
    todo = s.redaktion_per_day - today
    if todo <= 0:
        return [], "Das Tageslimit ist erreicht."
    ids = []
    for t in pick(db, topics, todo):
        notes = f"[Redaktion:{t['id']}] {t.get('notes', '')}".strip()
        c = Carousel(topic=t["title"][:500], notes=notes, slide_count=s.redaktion_slides,
                     image_count=s.redaktion_images if s.gemini_api_key else 0, status="queued")
        db.add(c)
        db.flush()
        ids.append(c.id)
    db.commit()
    audit(db, "redaktion", "plan_day", f"{len(ids)} Themen: " + ", ".join(str(i) for i in ids))
    return ids, ""


def run_day(session_factory, runner, notify, s: Settings | None = None, *, force: bool = False) -> int:
    """Plan and build today's carousels one after another. `runner(carousel_id)` builds one (media.routes.run_carousel)."""
    s = s or default_settings
    with session_factory() as db:
        ids, reason = plan_day(db, s, force=force)
    if not ids:
        if reason:
            log.info("redaktion: nothing to do: %s", reason)
            if force:
                notify(f"Redaktion: heute nichts erstellt. {reason}")
        return 0
    for cid in ids:
        try:
            runner(cid)
        except Exception:
            log.exception("redaktion: carousel %s failed", cid)
    with session_factory() as db:
        rows = [db.get(Carousel, cid) for cid in ids]
        ready = [c for c in rows if c and c.status == "ready" and c.draft_id]
        failed = len(rows) - len(ready)
        lines = [f"Redaktion: {len(ready)} neue Entwürfe zur Freigabe"
                 + (f" ({failed} fehlgeschlagen, siehe Admin)" if failed else "") + "."]
        for slot, c in zip(SLOTS, ready):
            lines.append(f"- {c.topic[:70]} → {s.base_url}/admin/drafts/{c.draft_id} (Vorschlag: {slot} Uhr)")
        notify("\n".join(lines))
    return len(ready)


class Scheduler:
    """Background thread in the app process (one uvicorn worker). Once a day, after REDAKTION_HOUR Berlin time."""

    def __init__(self, session_factory, runner, notify, s: Settings | None = None, every_seconds: int = 1800):
        self.session_factory, self.runner, self.notify = session_factory, runner, notify
        self.s, self.every = s or default_settings, every_seconds
        self._stop = threading.Event()

    def tick(self, now: datetime | None = None) -> int:
        s = self.s
        if not s.redaktion_enabled:
            return 0
        local = (now or datetime.now(timezone.utc)).astimezone(BERLIN)
        if local.hour < s.redaktion_hour:
            return 0
        day = local.date().isoformat()
        with self.session_factory() as db:
            row = db.get(Setting, LAST_DAY_KEY)
            if row is not None and row.value == day:
                return 0
            if row is None:
                db.add(Setting(key=LAST_DAY_KEY, value=day))
            else:
                row.value = day
            db.commit()  # claim the day first: never twice
        return run_day(self.session_factory, self.runner, self.notify, s)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("redaktion tick failed")
            self._stop.wait(self.every)

    def start(self):
        threading.Thread(target=self._loop, name="felix-redaktion", daemon=True).start()

    def stop(self):
        self._stop.set()
