from datetime import datetime, timedelta, timezone

import pytest

from app import schedule
from app.db import SessionLocal
from app.models import AuditLog, Connection, Draft, DraftSchedule, Publication
from app.services import set_automation_stopped
from tests.test_inbox import notes, threads_account, threads_api  # noqa: F401  (fixtures)


def now():
    return datetime.now(timezone.utc)


@pytest.fixture
def approved(threads_account):
    posted = []
    threads_api(lambda n: [], posted)
    with SessionLocal() as db:
        conn = db.query(Connection).filter_by(platform="threads").one()
        d = Draft(text="Hallo aus dem Plan", targets=str(conn.id), status="approved")
        db.add(d)
        db.commit()
        return d.id


def plan(draft_id, when):
    with SessionLocal() as db:
        db.add(DraftSchedule(draft_id=draft_id, publish_at=when, created_by="t"))
        db.commit()


def draft_status(draft_id):
    with SessionLocal() as db:
        return db.get(Draft, draft_id).status


def test_parse_local_converts_berlin_to_utc_and_rejects_bad_times():
    base = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    assert schedule.parse_local("2026-12-19T18:00", base) == datetime(2026, 12, 19, 17, 0, tzinfo=timezone.utc)  # CET
    summer = datetime(2027, 6, 1, 12, 0, tzinfo=timezone.utc)
    assert schedule.parse_local("2027-06-10T18:00", summer) == datetime(2027, 6, 10, 16, 0, tzinfo=timezone.utc)  # CEST
    for bad in ("2026-12-18T12:30", "2026-12-18T12:00", "morgen", "2027-06-01T10:00"):
        with pytest.raises(ValueError):
            schedule.parse_local(bad, base)


def test_only_approved_drafts_can_be_scheduled(logged_in, threads_account):
    with SessionLocal() as db:
        d = Draft(text="x", targets="1", status="draft")
        db.add(d)
        db.commit()
        draft_id = d.id
    when = (now() + timedelta(hours=2)).astimezone(schedule.BERLIN).strftime("%Y-%m-%dT%H:%M")
    r = logged_in.post(f"/admin/drafts/{draft_id}/schedule", data={"publish_at": when, "csrf": logged_in.csrf})
    assert r.status_code == 400


def test_schedule_page_unschedule_and_audit(logged_in, approved):
    when = (now() + timedelta(hours=2)).astimezone(schedule.BERLIN).strftime("%Y-%m-%dT%H:%M")
    r = logged_in.post(f"/admin/drafts/{approved}/schedule", data={"publish_at": when, "csrf": logged_in.csrf})
    assert r.status_code == 303
    page = logged_in.get(f"/admin/drafts/{approved}").text
    assert "Geplant für" in page and when[11:] in page
    assert "geplant" in logged_in.get("/admin").text
    assert logged_in.post(f"/admin/drafts/{approved}/schedule",
                          data={"publish_at": "2020-01-01T10:00", "csrf": logged_in.csrf}).status_code == 422
    logged_in.post(f"/admin/drafts/{approved}/unschedule", data={"csrf": logged_in.csrf})
    assert "Geplant für" not in logged_in.get(f"/admin/drafts/{approved}").text
    with SessionLocal() as db:
        actions = [a.action for a in db.query(AuditLog).all()]
    assert "draft_scheduled" in actions and "draft_unscheduled" in actions


def test_due_draft_is_published_once(approved, notes):
    plan(approved, now() - timedelta(minutes=1))
    assert schedule.publish_due() == [approved]
    assert schedule.publish_due() == []  # claimed: never twice
    assert draft_status(approved) == "published"
    with SessionLocal() as db:
        pubs = db.query(Publication).all()
        assert [(p.platform, p.ok) for p in pubs] == [("threads", True)]
        assert db.query(DraftSchedule).count() == 0
    assert notes and "veröffentlicht" in notes[0]


def test_future_plan_waits(approved):
    plan(approved, now() + timedelta(hours=1))
    assert schedule.publish_due() == []
    assert draft_status(approved) == "approved"


def test_stop_switch_holds_the_plan(approved):
    plan(approved, now() - timedelta(minutes=1))
    with SessionLocal() as db:
        set_automation_stopped(db, True)
    assert schedule.publish_due() == []
    assert draft_status(approved) == "approved"
    with SessionLocal() as db:
        set_automation_stopped(db, False)
        assert db.query(DraftSchedule).count() == 1
    assert schedule.publish_due() == [approved]


def test_far_overdue_plan_is_not_published(approved, notes):
    plan(approved, now() - timedelta(hours=7))
    assert schedule.publish_due() == []
    assert draft_status(approved) == "approved"
    assert notes and "nicht veröffentlicht" in notes[0]
    with SessionLocal() as db:
        assert db.query(DraftSchedule).count() == 0
        assert db.query(Publication).count() == 0


def test_not_approved_anymore_means_not_published(approved):
    plan(approved, now() - timedelta(minutes=1))
    with SessionLocal() as db:
        db.get(Draft, approved).status = "rejected"
        db.commit()
    assert schedule.publish_due() == []
    assert draft_status(approved) == "rejected"


def test_target_change_reject_and_publish_now_clear_the_plan(logged_in, approved):
    def planned():
        with SessionLocal() as db:
            return db.query(DraftSchedule).count()
    with SessionLocal() as db:
        conn_id = db.query(Connection).filter_by(platform="threads").one().id
    plan(approved, now() + timedelta(hours=1))
    logged_in.post(f"/admin/drafts/{approved}/targets", data={"targets": [conn_id], "csrf": logged_in.csrf})
    assert planned() == 0 and draft_status(approved) == "draft"
    logged_in.post(f"/admin/drafts/{approved}/approve", data={"csrf": logged_in.csrf})
    plan(approved, now() + timedelta(hours=1))
    logged_in.post(f"/admin/drafts/{approved}/publish", data={"csrf": logged_in.csrf})
    assert planned() == 0 and draft_status(approved) == "published"


def test_reject_clears_plan(logged_in, approved):
    plan(approved, now() + timedelta(hours=1))
    logged_in.post(f"/admin/drafts/{approved}/reject", data={"csrf": logged_in.csrf})
    with SessionLocal() as db:
        assert db.query(DraftSchedule).count() == 0


def test_sweep_runs_the_schedule(approved, notes):
    from app.inbox import routes as inbox_routes
    plan(approved, now() - timedelta(minutes=1))
    inbox_routes.sweep()
    assert draft_status(approved) == "published"


@pytest.fixture
def two_more(approved):
    """Facebook and LinkedIn next to the Threads account; returns their ids."""
    from app import security
    with SessionLocal() as db:
        rows = [Connection(platform=p, external_id=p, display_name=p, access_token_enc=security.encrypt("t"))
                for p in ("facebook", "linkedin")]
        db.add_all(rows)
        db.commit()
        return [r.id for r in rows]


def test_publish_uses_ticked_accounts_without_saving_first(logged_in, approved, two_more, monkeypatch):
    from app import main
    seen = []
    monkeypatch.setattr(main, "publish_draft", lambda db, draft, actor: seen.append(draft.targets) or True)
    with SessionLocal() as db:
        threads_id = int(db.get(Draft, approved).targets)
    r = logged_in.post(f"/admin/drafts/{approved}/publish", data={
        "csrf": logged_in.csrf, "targets_shown": "1", "targets": [threads_id, two_more[0], 999]})
    assert r.status_code == 303 and seen == [f"{threads_id},{two_more[0]}"]  # unknown account ignored
    with SessionLocal() as db:
        assert "draft_targets" in [a.action for a in db.query(AuditLog).all()]


def test_publish_with_nothing_ticked_is_refused(logged_in, approved):
    plan(approved, now() + timedelta(hours=2))
    r = logged_in.post(f"/admin/drafts/{approved}/publish", data={"csrf": logged_in.csrf, "targets_shown": "1"})
    assert r.status_code == 400 and draft_status(approved) == "approved"
    with SessionLocal() as db:
        assert db.query(Publication).count() == 0 and db.query(DraftSchedule).count() == 1


def test_schedule_and_approve_use_ticked_accounts(logged_in, approved, two_more):
    when = (now() + timedelta(hours=2)).astimezone(schedule.BERLIN).strftime("%Y-%m-%dT%H:%M")
    logged_in.post(f"/admin/drafts/{approved}/schedule", data={
        "csrf": logged_in.csrf, "publish_at": when, "targets_shown": "1", "targets": [two_more[0]]})
    with SessionLocal() as db:
        d = db.get(Draft, approved)
        assert d.targets == str(two_more[0]) and d.status == "approved" and db.query(DraftSchedule).count() == 1
        d.status = "draft"
        db.commit()
    logged_in.post(f"/admin/drafts/{approved}/approve", data={
        "csrf": logged_in.csrf, "targets_shown": "1", "targets": two_more})
    with SessionLocal() as db:
        d = db.get(Draft, approved)
        assert d.status == "approved" and d.targets == ",".join(map(str, two_more))


def test_draft_page_buttons_belong_to_the_targets_form(logged_in, approved):
    page = logged_in.get(f"/admin/drafts/{approved}").text
    assert 'id="targets-form"' in page and 'name="targets_shown"' in page
    for action in ("publish", "schedule"):
        assert f'form="targets-form" formaction="/admin/drafts/{approved}/{action}"' in page
    form = page[page.index('id="targets-form"'):]
    first = form[form.index("<button"):form.index(">", form.index("<button"))]
    assert "/schedule" in first  # Enter in the date field plans; it must not save targets (resets the approval)


def test_linkify_adds_https_and_instagram_points_to_bio():
    from app.platforms.base import linkify
    t = "Jetzt ausprobieren: astro.andrii-it.de. Mail: info@andrii-it.de, schon https://x.de/a ok, shop.andrii-it.de/signup?promo=FELIX."
    out = linkify(t, "facebook")
    assert "https://astro.andrii-it.de." in out
    assert "info@andrii-it.de" in out and "https://andrii" not in out
    assert "https://https://" not in out and "https://x.de/a" in out
    assert "https://shop.andrii-it.de/signup?promo=FELIX." in out
    ig = linkify(t, "instagram")
    assert "https://" not in ig and ig.endswith("🔗 Link in der Bio")
    assert linkify("kein Link, z. B. so", "x") == "kein Link, z. B. so"
