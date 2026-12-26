import json
from datetime import datetime, timezone

import pytest
from fastapi import BackgroundTasks

from app import owner_alerts
from app.db import SessionLocal
from app.models import Order
from app.orders import mailer, routes
from tests.test_orders import setting


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(owner_alerts, "telegram", lambda text: out.append(("telegram", text)))
    monkeypatch.setattr(mailer, "send", lambda to, subj, body: out.append(("mail", to, subj)) or True)
    return out


def _order(db, status="quoted"):
    o = Order(service="ki-sichtbarkeit", customer_name="K", customer_email="k@example.com", status=status, gross_cents=2800,
              token="t" * 20, inputs_json=json.dumps({"url": "https://example.org"}), created_at=datetime.now(timezone.utc))
    db.add(o)
    db.commit()
    return o


def test_paid_order_tells_owner_on_both_channels(sent):
    with SessionLocal() as db:
        o = _order(db)
        routes._mark_paid(db, o, "pi_1", "stripe")
        oid = o.id
    kinds = [s[0] for s in sent]
    assert kinds == ["telegram", "mail"]
    assert f"#{oid}" in sent[0][1] and "28,00" in sent[0][1] and "Bezahlt" in sent[0][1]


def test_failed_run_tells_owner(sent, monkeypatch):
    with SessionLocal() as db:
        o = _order(db, "paid")
        oid = o.id
    monkeypatch.setattr(routes, "_order_runners", lambda: {"ki-sichtbarkeit": lambda inputs: (_ for _ in ()).throw(RuntimeError("boom"))})
    routes.run_order(oid)
    with SessionLocal() as db:
        assert db.get(Order, oid).status == "failed"
    assert any(s[0] == "telegram" and "Fehler" in s[1] for s in sent) and any(s[0] == "mail" for s in sent)


def test_waitlist_redirects_while_orders_open(client):
    assert client.get("/warteliste").status_code == 200
    with setting(orders_enabled=True):
        r = client.get("/warteliste")
    assert r.status_code == 302 and r.headers["location"] == "/auftrag"
