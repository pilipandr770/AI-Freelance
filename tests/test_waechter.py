import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import Watch, WatchReport
from app.orders import waechter
from tests.test_orders import csrf, last_order, setting
from tests.test_seccheck import DNS, TLS, fake_site

PATH = "/auftrag?service=website-waechter"


def test_snapshot_is_compact_and_passive():
    f, requested = fake_site()
    snap = waechter.snapshot("https://www.beispiel.de", f, TLS, DNS)
    assert snap["reachable"] and snap["tls_days_left"] == 76
    assert snap["security"]["grade"] in "ABCDEF" and "hsts" in snap["security"]["checks"]
    assert snap["a11y"]["grade"] in "ABCDEF"
    assert "text_excerpt" not in json.dumps(snap)  # no page content is stored
    paths = {re.sub(r"^https?://[^/]+", "", u) or "/" for u in requested}
    assert paths <= {"/", "/robots.txt", "/llms.txt", "/sitemap.xml", "/.well-known/security.txt"}


def base_snap(**kw):
    s = {"at": "2027-01-01T00:00", "url": "https://x.de", "final_url": "https://x.de/", "reachable": True,
         "http_status": 200, "load_seconds": 0.5, "tls_days_left": 80,
         "seo": {"title": "Alt", "meta_description": "d", "h1_count": 1, "lang": "de", "noindex": False,
                 "bots_blocked": [], "sitemap": True, "llms_txt": False, "word_count": 300},
         "security": {"grade": "B", "pct": 82, "checks": {"hsts": ["pass", "HSTS"], "csp": ["fail", "CSP"]}},
         "a11y": {"grade": "C", "pct": 70, "checks": {"alt": ["warn", "Alternativtexte"]}}, "errors": []}
    s.update(kw)
    return s


def test_compare_finds_alerts_and_changes():
    prev = base_snap()
    cur = base_snap(tls_days_left=10, load_seconds=4.0,
                    seo={**prev["seo"], "title": "Neu", "bots_blocked": ["GPTBot"], "noindex": True},
                    security={"grade": "D", "pct": 55, "checks": {"hsts": ["fail", "HSTS"], "csp": ["pass", "CSP"]}})
    alerts, worse, better = waechter.compare(prev, cur)
    text = " ".join(alerts)
    assert "10 Tagen" in text and "noindex" in text and "GPTBot" in text and "HSTS" in text
    assert any("Seitentitel" in w for w in worse) and any("langsamer" in w for w in worse)
    assert any("CSP" in b for b in better)
    md, n = waechter.monthly_report(prev, base_snap(), 2, 6)
    assert n == 0 and "Keine Veränderungen" in md
    down = waechter.compare(prev, {"reachable": False, "http_status": 503})[0]
    assert "nicht erreichbar" in down[0]


def test_run_due_claims_once_and_ends(tmp_path):
    from app.models import Order
    with SessionLocal() as db:
        o = Order(token="t", service="website-waechter", customer_name="A", customer_email="a@b.de",
                  inputs_json=json.dumps({"url": "https://x.de"}), files_json=json.dumps({"_watch": base_snap()}))
        db.add(o)
        db.commit()
        start = datetime(2027, 1, 1, tzinfo=timezone.utc)
        w = waechter.start_watch(db, o, now=start)
        assert waechter.start_watch(db, o) is None  # idempotent
        w.checks_total = 3
        db.commit()
    seen = []
    snap_fn = lambda url: base_snap(tls_days_left=20)  # noqa: E731
    notify = lambda order, number, alerts: seen.append((number, alerts))  # noqa: E731
    assert waechter.run_due(SessionLocal, start + timedelta(days=10), snap_fn, notify) == 0
    assert waechter.run_due(SessionLocal, start + timedelta(days=31), snap_fn, notify) == 1
    assert waechter.run_due(SessionLocal, start + timedelta(days=31), snap_fn, notify) == 0  # claimed, not twice
    assert waechter.run_due(SessionLocal, start + timedelta(days=62), snap_fn, notify) == 1
    assert waechter.run_due(SessionLocal, start + timedelta(days=400), snap_fn, notify) == 0  # finished
    assert seen == [(2, 1), (3, 1)]
    with SessionLocal() as db:
        w = db.scalar(select(Watch))
        assert not w.active and w.checks_done == 3
        reps = db.scalars(select(WatchReport).order_by(WatchReport.number)).all()
        assert [r.status for r in reps] == ["review", "review"] and "Abschluss" in reps[-1].report_md
    assert waechter.run_due(SessionLocal, start + timedelta(days=90), snap_fn, notify, stopped=lambda db: True) == 0


FORM = {"service": "website-waechter", "name": "Max", "email": "max@muster.de", "url": "https://www.beispiel.de",
        "consent_agb": "1", "consent_datenschutz": "1", "consent_ki": "1", "consent_unternehmer": "1", "consent_rechte": "1"}


@pytest.fixture
def watch_runner():
    app.state.order_runners = {"website-waechter": lambda inputs: (
        waechter.baseline_report(base_snap()), {"models": [], "api_cost_usd": 0.0, "api_cost_eur": 0.0},
        {"_watch": base_snap()})}
    yield
    del app.state.order_runners


def test_watch_flow(logged_in, watch_runner):
    c = logged_in
    assert "consent_rechte" in c.get(PATH).text
    r = c.post("/auftrag", data={**FORM, "csrf": csrf(c, PATH)})
    assert r.status_code == 303
    order = last_order()
    status_page = r.headers["location"]
    tok = c.csrf
    c.post(f"/admin/orders/{order.id}/quote", data={"csrf": tok})
    c.post(f"/admin/orders/{order.id}/mark-paid", data={"csrf": tok})
    assert "Ausgangslage" in last_order().result_md
    c.post(f"/admin/orders/{order.id}/deliver", data={"csrf": tok})
    with SessionLocal() as db:
        w = db.scalar(select(Watch))
        assert w.active and w.checks_done == 1 and w.url == "https://www.beispiel.de"
        w.next_run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert "1 von 6" in c.get(status_page).text

    waechter.run_due(SessionLocal, snapshot_fn=lambda url: base_snap(tls_days_left=5))
    admin = c.get(f"/admin/orders/{order.id}").text
    assert "Prüfung 2" in admin and "zur Freigabe" in admin
    assert "Prüfung 2 vom" not in c.get(status_page).text  # nothing reaches the client before review
    with SessionLocal() as db:
        rep_id = db.scalar(select(WatchReport)).id
    c.post(f"/admin/orders/{order.id}/waechter/{rep_id}", data={"csrf": tok, "action": "send",
                                                               "report_md": "# Geprüft\n\nZertifikat läuft ab."})
    page = c.get(status_page).text
    assert "Prüfung 2 vom" in page and "Zertifikat läuft ab" in page and "bitte ansehen" in page
    assert c.post(f"/admin/orders/{order.id}/waechter/{rep_id}",
                  data={"csrf": tok, "action": "send"}).status_code == 400


def test_scheduler_off_in_tests():
    assert settings.watch_scheduler in (True, False)
    with setting(watch_scheduler=False):
        from app.orders.routes import _start_watch_scheduler
        _start_watch_scheduler()  # does nothing when switched off
