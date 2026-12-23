import hashlib
import hmac
import io
import json
import re
import time
from contextlib import contextmanager

import httpx
import pytest
from PIL import Image

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import Connection, Draft, SponsorOrder
from app.sponsor import routes as sp

FORM = {"mode": "own", "name": "Tina Test", "email": "tina@example.com", "company": "Bäckerei Korn", "quantity": "1",
        "net_facebook": "1", "net_threads": "1", "brief": "Frische Brötchen ab 6 Uhr, jeden Tag. Kommen Sie vorbei!",
        "link": "https://korn.example/", **{f"consent_{k}": "1" for k in sp.CONSENTS}}


@contextmanager
def setting(**values):
    old = {k: getattr(settings, k) for k in values}
    for k, v in values.items():
        object.__setattr__(settings, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            object.__setattr__(settings, k, v)


@pytest.fixture
def stripe():
    sent = []
    app.state.stripe_http = httpx.Client(transport=httpx.MockTransport(
        lambda req: (sent.append(req), httpx.Response(200, json={"id": "cs_s1", "url": "https://checkout.stripe.com/c/pay/cs_s1"}))[1]))
    with setting(sponsor_enabled=True, stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test"):
        yield sent
    del app.state.stripe_http


def csrf(client, path="/werbung") -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def order_it(client, files=None, **extra):
    return client.post("/werbung", data={**FORM, **extra, "csrf": csrf(client)}, files=files or [])


def last() -> SponsorOrder:
    with SessionLocal() as db:
        return db.query(SponsorOrder).order_by(SponsorOrder.id.desc()).first()


def png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, "PNG")
    return out.getvalue()


def pay(client, order):
    event = {"type": "checkout.session.completed", "data": {"object": {
        "id": order.stripe_session_id, "payment_status": "paid", "amount_total": order.gross_cents,
        "payment_intent": "pi_1", "metadata": {"sponsor_id": str(order.id)}}}}
    body, ts = json.dumps(event).encode(), int(time.time())
    sig = hmac.new(b"whsec_test", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return client.post("/stripe/webhook", content=body, headers={"stripe-signature": f"t={ts},v1={sig}"})


def test_closed_for_public_until_enabled(client):
    with setting(sponsor_enabled=False):
        assert "genug Reichweite" in client.get("/werbung").text
        assert client.post("/werbung", data={**FORM, "csrf": csrf(client, "/admin/login")}).status_code == 403


def test_prices_and_packs(client):
    with setting(sponsor_price_own_cents=1900, sponsor_price_felix_cents=2900):
        assert sp.total_cents("own", 1) == 1900
        assert sp.total_cents("own", 3) == 5130  # 3 x 19 € -10 %
        assert sp.total_cents("felix", 5) == 12325  # 5 x 29 € -15 %
    with setting(sponsor_price_own_cents=500):  # the price is a setting, not a constant
        assert sp.total_cents("own", 1) == 500


def test_order_creates_checkout(client, stripe):
    r = order_it(client)
    assert r.status_code == 303 and r.headers["location"].startswith("https://checkout.stripe.com/")
    o = last()
    assert o.status == "new" and o.gross_cents == 1900 and o.final_text == FORM["brief"]
    body = stripe[0].content.decode()
    assert "metadata%5Bsponsor_id%5D" in body and "unit_amount%5D=1900" in body.replace("%5B", "[").replace("%5D", "]") or "1900" in body


def test_x_needs_a_short_text(client, stripe):
    r = order_it(client, net_x="1", brief="x" * 260)
    assert "zu lang" in r.text and last() is None
    r = order_it(client, net_x="1", brief="Kurz und gut, probieren Sie es aus!")
    assert r.status_code == 303


def test_consents_instagram_image_and_https(client, stripe):
    assert "Pflicht-Häkchen" in client.post("/werbung", data={**{k: v for k, v in FORM.items() if k != "consent_rechte"},
                                                             "csrf": csrf(client)}).text
    assert "braucht mindestens ein Bild" in order_it(client, net_instagram="1").text
    assert "https://" in order_it(client, link="http://nope.example").text
    assert last() is None


def test_payment_moves_own_text_to_review_and_notifies(client, stripe):
    order_it(client, files=[("images", ("a.png", png(), "image/png"))])
    assert pay(client, last()).status_code == 200
    o = last()
    assert o.status == "review" and json.loads(o.images_json)[0]["name"].endswith(".webp")
    assert "Anzeige · Gesponsert von Bäckerei Korn" in sp.compose(o).splitlines()[0]
    assert sp.compose(o).endswith("https://korn.example/")
    pay(client, o)  # second webhook does nothing
    assert last().status == "review"


def test_wrong_amount_is_ignored(client, stripe):
    order_it(client)
    o = last()
    o.gross_cents = 1
    event = {"type": "checkout.session.completed", "data": {"object": {
        "id": o.stripe_session_id, "payment_status": "paid", "amount_total": 999999, "metadata": {"sponsor_id": str(o.id)}}}}
    body, ts = json.dumps(event).encode(), int(time.time())
    sig = hmac.new(b"whsec_test", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    client.post("/stripe/webhook", content=body, headers={"stripe-signature": f"t={ts},v1={sig}"})
    assert last().status == "new"


class FakeClaude:
    def __init__(self, text):
        self.text = text

    def __getattr__(self, name):
        raise AttributeError(name)


def test_felix_writes_text(client, stripe, monkeypatch):
    calls = []

    def fake_write(system, prompt, s, **kw):
        calls.append((system, prompt, kw))
        return "Frisch gebacken, jeden Morgen. #Brötchen", {"api_cost_eur": 0.01}

    monkeypatch.setattr(sp.claude_run, "write_report", fake_write)
    order_it(client, mode="felix")
    assert last().gross_cents == 2900 and last().final_text == ""
    pay(client, last())  # BackgroundTasks run after the response in TestClient
    o = last()
    assert o.status == "review" and o.final_text.startswith("Frisch gebacken")
    assert "Höchstlänge" in calls[0][1] and calls[0][2]["task"] == "sponsor"
    assert "Anzeige" in calls[0][0]  # the model is told not to write the label itself


def test_failed_text_goes_to_owner(client, stripe, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("api down")

    monkeypatch.setattr(sp.claude_run, "write_report", boom)
    order_it(client, mode="felix")
    pay(client, last())
    assert last().status == "failed" and "api down" in last().error


def test_approve_creates_labelled_drafts_and_exposes_images(client, stripe, logged_in):
    with SessionLocal() as db:
        db.add_all([Connection(platform=p, external_id=p, access_token_enc="x") for p in ("facebook", "threads", "x")])
        db.commit()
    order_it(client, files=[("images", ("a.png", png(), "image/png"))], quantity="3", net_x="1")
    pay(client, last())
    o = last()
    name = json.loads(o.images_json)[0]["name"]
    assert client.get(f"/werbung/bild/{o.token}/{name}").status_code == 404  # not public before approval
    admin = logged_in
    assert admin.get(f"/admin/sponsor/{o.id}/bild/{name}").status_code == 200
    r = admin.post(f"/admin/sponsor/{o.id}/approve", data={"csrf": admin.csrf})
    assert r.status_code == 303
    o = last()
    assert o.status == "approved"
    ids = [int(i) for i in o.draft_ids.split(",")]
    assert len(ids) == 3
    with SessionLocal() as db:
        d = db.get(Draft, ids[0])
        assert d.status == "approved" and d.text.startswith("Anzeige · Gesponsert von Bäckerei Korn\n\n")
        assert d.image_url == f"{settings.base_url}/werbung/bild/{o.token}/{name}"
        conns = {c.id: c.platform for c in db.query(Connection)}
        # Meta and LinkedIn need the platform's paid-partnership label, which Felix cannot set: only X is automatic
        assert {conns[int(i)] for i in d.targets.split(",")} == {"x"}
    assert client.get(f"/werbung/bild/{o.token}/{name}").status_code == 200
    assert client.get(f"/werbung/bild/{o.token}/../x.webp").status_code in (404, 422)


def test_reject_keeps_drafts_away_and_mentions_refund(client, stripe, logged_in):
    order_it(client)
    pay(client, last())
    o = last()
    admin = logged_in
    admin.post(f"/admin/sponsor/{o.id}/reject", data={"csrf": admin.csrf, "note": "Heilversprechen"})
    o = last()
    assert o.status == "rejected" and o.draft_ids == ""
    assert "Stripe" in admin.get(f"/admin/sponsor/{o.id}").text
    assert admin.post(f"/admin/sponsor/{o.id}/approve", data={"csrf": admin.csrf}).status_code == 400
    with SessionLocal() as db:
        assert db.query(Draft).count() == 0


def test_approve_needs_text_without_error(client, stripe, logged_in):
    order_it(client)
    pay(client, last())
    o = last()
    admin = logged_in
    r = admin.post(f"/admin/sponsor/{o.id}/text", data={"csrf": admin.csrf, "text": "z" * 600})
    assert last().error  # too long for Threads (500) with label
    assert admin.post(f"/admin/sponsor/{o.id}/approve", data={"csrf": admin.csrf}).status_code == 400


def test_manual_only_networks_create_no_drafts(client, stripe, logged_in):
    order_it(client)  # facebook + threads only
    pay(client, last())
    o = last()
    assert "Von Hand" in logged_in.get(f"/admin/sponsor/{o.id}").text
    r = logged_in.post(f"/admin/sponsor/{o.id}/approve", data={"csrf": logged_in.csrf})
    assert r.headers["location"] == f"/admin/sponsor/{o.id}"
    assert last().status == "approved" and last().draft_ids == ""
    with SessionLocal() as db:
        assert db.query(Draft).count() == 0
