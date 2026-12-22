import json
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app import redaktion as r
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import Carousel, Connection, Draft, DraftSchedule, EditorialPost, Setting
from app.platforms.threads import MAX_TEXT, _size, fit
from app.schedule import BERLIN
from app.services import set_automation_stopped
from tests.test_inbox import notes, threads_account  # noqa: F401  (fixtures)
from tests.test_orders import setting

NOW = datetime(2027, 3, 2, 15, 30, tzinfo=BERLIN).astimezone(timezone.utc)  # Tuesday afternoon


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


@pytest.fixture
def desk(monkeypatch, threads_account, notes):  # noqa: F811
    calls = []

    def builder(cid, topic, text, n, k, s):
        calls.append((topic, text, n, k))
        return {"caption": f"Text zu {topic}", "cost": {"total_cost_eur": 0.2},
                "slides": [{"headline": "a", "body": "", "file": "01-abcdefgh.jpg"}]}

    monkeypatch.setattr(r, "datetime", Clock)
    monkeypatch.setattr(r.ki_news, "candidates", lambda db, now, http: [])  # no network
    app.state.carousel_builder = builder
    with SessionLocal() as db:
        db.add(Setting(key=r.SWITCH, value="1"))
        db.commit()
    yield calls
    app.state.carousel_builder = None


def rows(model):
    with SessionLocal() as db:
        return db.query(model).order_by(model.id).all()


def test_topic_file_is_valid_and_complete():
    pool = r.topics()
    assert {t.slot for t in pool} == {1, 2, 3} and all(t.rules for t in pool)
    assert len({t.text for t in pool}) == len(pool)
    from pathlib import Path
    raw = r.parse_topics((Path(r.persona.folder(settings)) / "themen.md").read_text(encoding="utf-8"))
    assert len(raw) == len(pool)  # every [tag] is a real service
    with setting(services_off=("horoskop",)):
        assert not [t for t in r.topics() if t.tag == "horoskop"]


def test_choice_takes_turns_prefers_season_and_does_not_repeat():
    pool = [t for t in r.topics() if t.slot == 2]
    with SessionLocal() as db:
        seen = []
        for _ in pool:
            t = r.choose(db, 2, date(2027, 3, 3), pool)
            seen.append(t)
            c = Carousel(topic=t.text)
            db.add(c)
            db.flush()
            db.add(EditorialPost(rubric=t.rubric, label=t.label, topic=t.text, tag=t.tag, carousel_id=c.id))
            db.commit()
        assert len({t.text for t in seen}) == len(pool)
        assert all(a.tag != b.tag for a, b in zip(seen[:8], seen[1:9]))
        season = r.choose(db, 3, date(2026, 12, 24), r.topics())
        assert season.season and "Festtage" in season.text
        assert not r.choose(db, 3, date(2027, 3, 3), r.topics()).season


def test_builds_tomorrow_once_as_unapproved_drafts(desk, notes):  # noqa: F811
    assert r.build_due() == 4  # 18:00 today and three for tomorrow
    assert r.build_due() == 0
    assert {d.status for d in rows(Draft)} == {"draft"} and not rows(DraftSchedule)
    assert "09:00" in {f"{p.publish_at.replace(tzinfo=timezone.utc).astimezone(BERLIN):%H:%M}" for p in rows(EditorialPost)}
    assert "450 Zeichen" in desk[0][1] and desk[0][0] in desk[1][1]  # rules and earlier topics reach the writer
    assert len([n for n in notes if "Redaktion: 4" in str(n)]) == 1


def test_off_stopped_and_backlog_build_nothing(desk):
    with setting(redaktion_max_waiting=2):
        assert r.build_due() == 2
    with SessionLocal() as db:
        set_automation_stopped(db, True)
    assert r.build_due() == 0
    with SessionLocal() as db:
        set_automation_stopped(db, False)
        db.get(Setting, r.SWITCH).value = "0"
        db.commit()
    assert r.build_due() == 0


def test_keeps_distance_to_planned_videos(desk):
    with SessionLocal() as db:
        db.add(Draft(id=99, text="Video", status="approved"))
        db.flush()
        db.add(DraftSchedule(draft_id=99, publish_at=r._at(date(2027, 3, 3), time(19, 0))))
        db.commit()
        hours = [at.astimezone(BERLIN).strftime("%d %H") for _, at in r.open_slots(db, NOW)]
    assert hours == ["02 18", "03 09", "03 13"]


def test_failed_build_is_tried_twice_and_reported(desk, notes):  # noqa: F811
    def broken(*a):
        raise RuntimeError("kaputt")
    app.state.carousel_builder = broken
    assert r.build_due() == 0
    posts = rows(EditorialPost)
    assert len(posts) == 4 and {p.attempts for p in posts} == {2} and not rows(Draft)
    assert "4 konnten nicht" in str(notes)


def test_owner_approves_edits_rejects(desk, logged_in):
    r.build_due()
    first, second, third, fourth = rows(EditorialPost)
    c = logged_in
    page = c.get("/admin/redaktion").text
    assert first.topic in page and "Warten auf deine Freigabe (4)" in page
    assert c.post(f"/admin/redaktion/{first.id}/approve", data={"text": "Neu"}).status_code == 400  # no CSRF token
    assert rows(Draft)[0].status == "draft"

    c.post(f"/admin/redaktion/{first.id}/approve", data={"text": "Mein Text", "csrf": c.csrf})
    d = rows(Draft)[0]
    plan = rows(DraftSchedule)
    assert d.status == "approved" and d.text == "Mein Text" and len(plan) == 1
    assert plan[0].publish_at == first.publish_at
    assert c.post(f"/admin/redaktion/{first.id}/approve", data={"csrf": c.csrf}).status_code == 400

    c.post(f"/admin/redaktion/{second.id}/reject", data={"replace": "1", "csrf": c.csrf})
    assert r.build_due() == 1  # the same slot, another topic
    new = rows(EditorialPost)[-1]
    assert new.publish_at == second.publish_at and new.topic != second.topic

    c.post("/admin/redaktion/approve-all", data={"shown": f"{third.id},{fourth.id}", "csrf": c.csrf})
    assert len(rows(DraftSchedule)) == 3
    with SessionLocal() as db:
        assert [p.id for p, _, _ in r.waiting(db)] == [new.id]


def test_late_approval_moves_to_the_next_free_slot(desk, logged_in, monkeypatch):
    r.build_due()
    first = rows(EditorialPost)[0]
    later = NOW + timedelta(days=1, hours=8)  # next day 23:30, all its slots are over

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return later.astimezone(tz)
    monkeypatch.setattr(r, "datetime", Later)
    logged_in.post(f"/admin/redaktion/{first.id}/approve", data={"csrf": logged_in.csrf})
    at = rows(DraftSchedule)[0].publish_at.replace(tzinfo=timezone.utc).astimezone(BERLIN)
    assert f"{at:%d.%m. %H:%M}" == "04.03. 09:00"


def test_switch_in_admin(logged_in):
    logged_in.post("/admin/redaktion/switch", data={"on": "1", "csrf": logged_in.csrf})
    with SessionLocal() as db:
        assert r.is_on(db)
    logged_in.post("/admin/redaktion/switch", data={"on": "0", "csrf": logged_in.csrf})
    with SessionLocal() as db:
        assert not r.is_on(db)


def test_threads_text_fits_and_keeps_the_label():
    label = "🤖 KI-generiert"
    assert fit("kurz") == "kurz"
    out = fit("Das ist ein Satz über KI. " * 40 + "\n\n" + label)
    assert _size(out) <= MAX_TEXT and out.endswith(label)
    assert _size(fit("😀" * 400)) <= MAX_TEXT


def test_series_runs_in_order_on_every_second_post():
    pool = r.topics()
    parts = [t.text for t in pool if t.series]
    assert len(parts) == 23 and parts[0].startswith("Teil 0") and parts[22].startswith("Teil 22")
    assert all("Original, Sprüche 31" in t.detail for t in pool if t.series and not t.text.startswith("Teil 0"))
    seen = []
    with SessionLocal() as db:
        for i in range(48):
            t = r.choose(db, 3, date(2027, 3, 3), pool)
            seen.append(t)
            c = Carousel(topic=t.text)
            db.add(c)
            db.flush()
            db.add(EditorialPost(rubric=t.rubric, label=t.label, topic=t.text, tag=t.tag, carousel_id=c.id,
                                 created_at=NOW + timedelta(minutes=i)))
            db.commit()
        assert [t.text for t in seen if t.series] == parts  # in order, each part once
        assert not any(a.series and b.series for a, b in zip(seen, seen[1:]))
        assert "Honigtopf" in r._notes(db, next(t for t in pool if t.text.startswith("Teil 18 ")), NOW)


def test_one_time_topic_only_in_its_year():
    php = next(t for t in r.topics() if "PHP 8.2" in t.text)
    assert php.in_season(date(2026, 12, 22)) and not php.in_season(date(2027, 12, 22))


def test_smartshop_topics_are_marked_as_advertising():
    """The SmartShop rubric tells the writer to start with "Werbung" and to name the code and the connection to the owner."""
    pool = [t for t in r.topics() if t.rubric == "smartshop"]
    assert len(pool) >= 6
    assert all("Werbung" in t.rules and "FELIX" in t.rules and "Provision" in t.rules for t in pool)
