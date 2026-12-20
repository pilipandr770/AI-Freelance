from datetime import datetime, timezone

from app import redaktion
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import Carousel, Draft, Setting
from tests.test_orders import setting


def _fake_build(cid, topic, notes, slides, images, s):
    return {"caption": "Text", "slides": [{"headline": "H", "body": "", "image_prompt": "", "file": "01-abcdefabc.jpg"}],
            "cost": {"total_cost_eur": 0.1}}


def test_topic_bank_is_valid_and_complete():
    topics = redaktion.load_topics(settings)
    assert len(topics) >= 30
    ids = [t["id"] for t in topics]
    assert len(ids) == len(set(ids))
    assert {t["category"] for t in topics} >= {"dienste", "frieda", "ki_erklaert", "entwickler", "tipps"}
    for t in topics:
        assert t["title"] and t["notes"]


def test_pick_rotates_categories_and_does_not_repeat(client):
    topics = redaktion.load_topics(settings)
    with SessionLocal() as db:
        first = redaktion.pick(db, topics, 3)
        assert len({t["category"] for t in first}) == 3 and len({t["id"] for t in first}) == 3
        for t in first:
            db.add(Carousel(topic=t["title"], notes=f"[Redaktion:{t['id']}] x", status="ready"))
        db.commit()
        second = redaktion.pick(db, topics, 3)
        assert not ({t["id"] for t in first} & {t["id"] for t in second})


def test_plan_day_limits_and_guards(client):
    now = datetime.now(timezone.utc)
    with setting(redaktion_per_day=3, redaktion_max_open=12):
        with SessionLocal() as db:
            ids, why = redaktion.plan_day(db, settings, now=now)
            assert len(ids) == 3 and not why
            c = db.get(Carousel, ids[0])
            assert c.notes.startswith("[Redaktion:") and c.status == "queued"
            ids2, why2 = redaktion.plan_day(db, settings, now=now)
            assert ids2 == [] and "Tageslimit" in why2
    with setting(redaktion_per_day=9, redaktion_max_open=1):
        with SessionLocal() as db:
            db.add(Draft(text="x", created_by="agent", status="draft"))
            db.commit()
            ids, why = redaktion.plan_day(db, settings, now=now)
            assert ids == [] and "Freigabe" in why


def test_plan_day_respects_kill_switch(logged_in):
    c = logged_in
    c.post("/admin/stop", data={"csrf": c.csrf})
    with SessionLocal() as db:
        ids, why = redaktion.plan_day(db, settings, now=datetime.now(timezone.utc))
        assert ids == [] and "Stopp" in why


def test_scheduler_runs_once_per_day_after_the_hour(client):
    seen, built = [], []
    app.state.carousel_builder = _fake_build
    from app.media.routes import run_carousel
    sched = redaktion.Scheduler(SessionLocal, lambda cid: (built.append(cid), run_carousel(cid)), seen.append, settings)
    try:
        with setting(redaktion_enabled=True, redaktion_per_day=2, redaktion_hour=6, gemini_api_key=""):
            assert sched.tick(datetime(2026, 12, 24, 4, 0, tzinfo=timezone.utc)) == 0  # 05:00 Berlin
            late = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)  # 07:00 Berlin
            assert sched.tick(late) == 2 and len(built) == 2
            assert sched.tick(late) == 0 and len(built) == 2
            with SessionLocal() as db:
                assert db.get(Setting, redaktion.LAST_DAY_KEY).value == "2026-12-24"
        assert seen and "2 neue Entwürfe" in seen[-1]
    finally:
        app.state.carousel_builder = None


def test_scheduler_off_by_default(client):
    sched = redaktion.Scheduler(SessionLocal, lambda c: None, lambda t: None, settings)
    with setting(redaktion_enabled=False):
        assert sched.tick(datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)) == 0


def test_manual_run_needs_login(client):
    assert client.post("/admin/redaktion/run", data={}).status_code in (303, 401, 403)
