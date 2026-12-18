import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.gesetze import laws, report, routes as gr
from app.main import app
from app.models import GesetzeOrder
from tests.test_horoskop import setting

SITUATION = "Ich bin vor zwei Monaten aus meiner Wohnung ausgezogen und der Vermieter zahlt die Kaution nicht zurück."
FORM = {"name": "Mira Muster", "email": "mira@example.com", "situation": SITUATION,
        **{f"consent_{k}": "1" for k in gr.CONSENTS}}
HITS = [
    {"score": 0.76, "slug": "bgb", "law_abbreviation": "BGB", "law_title": "Bürgerliches Gesetzbuch", "enbez": "§ 551",
     "titel": "Begrenzung und Anlage von Mietsicherheiten", "text": "(1) Hat der Mieter dem Vermieter für die Erfüllung …",
     "source_url": "https://www.gesetze-im-internet.de/bgb/__551.html", "stand": ["Neugefasst durch Bek. v. 2.1.2002"]},
    {"score": 0.70, "slug": "bgb", "law_abbreviation": "BGB", "law_title": "Bürgerliches Gesetzbuch", "enbez": "§ 546a",
     "titel": "Entschädigung des Vermieters bei verspäteter Rückgabe", "text": "(1) Gibt der Mieter die Mietsache …",
     "source_url": "https://www.gesetze-im-internet.de/bgb/__546a.html", "stand": []},
    {"score": 0.40, "slug": "stvo", "law_abbreviation": "StVO", "law_title": "Straßenverkehrs-Ordnung", "enbez": "§ 1",
     "titel": "Grundregeln", "text": "(1) Die Teilnahme am Straßenverkehr <script>x</script>", "source_url": "", "stand": []},
]


class FakeLaws:
    def __init__(self, status=200):
        self.queries, self.status = [], status
        self.client = httpx.Client(transport=httpx.MockTransport(self.handler))

    def handler(self, request):
        self.queries.append(request.url.params.get("q"))
        if self.status != 200:
            return httpx.Response(self.status, json={"detail": "down"})
        return httpx.Response(200, json=HITS)


def fake_claude(calls):
    def write_report(system, prompt, s, **kw):
        calls.append(prompt)
        assert "keine rechtsberatung" in system.lower()
        if "queries" in prompt:
            return json.dumps({"language": "Deutsch", "area": "Mietrecht Kaution",
                               "queries": ["Rückzahlung Mietkaution", "Mietsicherheit Vermieter"]}), {}
        return "Hier das JSON:\n" + json.dumps({
            "intro": "Es geht allgemein um die Mietkaution.",
            "sections": [{"n": 1, "relevant": True, "plain": "Regelt Höhe und Anlage der Kaution."},
                         {"n": 2, "relevant": True, "plain": "Regelt die verspätete Rückgabe."},
                         {"n": 3, "relevant": False, "plain": ""}],
            "glossary": [{"term": "Mietsicherheit", "meaning": "Die Kaution."}],
            "documents": ["Mietvertrag", "Übergabeprotokoll"],
            "questions": ["Welche Frist gilt für die Abrechnung?"],
            "note": "Fristen können laufen."}), {}
    return write_report


@pytest.fixture
def fake(monkeypatch):
    f = FakeLaws()
    f.claude_calls = []
    app.state.laws_http = f.client
    monkeypatch.setattr(report, "write_report", fake_claude(f.claude_calls))
    app.state.stripe_http = httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"id": "cs_g1", "url": "https://checkout.stripe.com/c/pay/cs_g1"})))
    with setting(laws_api_url="http://laws-api:8000", gesetze_enabled=True, stripe_secret_key="rk_test",
                 stripe_webhook_secret="whsec_test"):
        yield f
    del app.state.laws_http
    del app.state.stripe_http


def csrf(client, path="/gesetze") -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def order_it(client, **extra):
    return client.post("/gesetze", data={**FORM, **extra, "csrf": csrf(client)})


def last() -> GesetzeOrder:
    with SessionLocal() as db:
        return db.query(GesetzeOrder).order_by(GesetzeOrder.id.desc()).first()


def pay(client, order, amount=None):
    event = {"type": "checkout.session.completed", "data": {"object": {
        "id": order.stripe_session_id, "payment_status": "paid", "amount_total": amount or order.gross_cents,
        "payment_intent": "pi_g", "metadata": {"gesetze_id": str(order.id)}}}}
    body, ts = json.dumps(event).encode(), int(time.time())
    sig = hmac.new(b"whsec_test", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return client.post("/stripe/webhook", content=body, headers={"stripe-signature": f"t={ts},v1={sig}"})


def test_closed_for_public_until_enabled(client, fake):
    with setting(gesetze_enabled=False):
        page = client.get("/gesetze").text
        assert "startet in Kürze" in page and 'name="situation"' not in page
        token = re.search(r'name="csrf" value="([^"]+)"', page)
        assert client.post("/gesetze", data={**FORM, "csrf": token.group(1) if token else ""}).status_code in (403, 400)


def test_order_goes_to_checkout_with_price(client, fake):
    r = order_it(client)
    assert r.status_code == 303 and r.headers["location"].startswith("https://checkout.stripe.com/")
    o = last()
    assert o.gross_cents == settings.gesetze_price_cents and o.status == "new" and o.situation == SITUATION
    assert "keine_beratung" in o.consents


@pytest.mark.parametrize("extra", [{"situation": "zu kurz"}, {"email": "kein-mail"}, {"consent_keine_beratung": ""}])
def test_invalid_input_is_refused(client, fake, extra):
    before = last()
    r = order_it(client, **extra)
    assert r.status_code == 200 and 'role="alert"' in r.text
    assert (last().id if last() else None) == (before.id if before else None)


def test_needs_laws_service(client, fake):
    with setting(laws_api_url=""):
        assert order_it(client).status_code == 503


def test_paid_order_review_then_delivery(client, fake, logged_in):
    order_it(client)
    o = last()
    assert pay(client, o).json() == {"ok": True}
    o = last()
    assert o.status == "review"
    # only Felix' short generic phrases went to the laws service, never the customer's text
    assert fake.queries == ["Rückzahlung Mietkaution", "Mietsicherheit Vermieter"]
    rep = json.loads(o.report_json)
    assert [s["enbez"] for s in rep["sections"]] == ["§ 551", "§ 546a"]  # StVO marked irrelevant
    assert rep["sections"][0]["text"] == HITS[0]["text"]  # verbatim
    assert rep["sections"][0]["stand"].startswith("Neugefasst")
    page = client.get(f"/gesetze/{o.token}").text
    assert "von einem Menschen angesehen" in page and "§ 551" not in page
    detail = logged_in.get(f"/admin/gesetze/{o.id}").text
    assert "§ 551" in detail and "Mietrecht Kaution" in detail and "RDG" in detail
    logged_in.post(f"/admin/gesetze/{o.id}/deliver", data={"csrf": logged_in.csrf})
    assert last().status == "delivered"
    page = client.get(f"/gesetze/{o.token}").text
    assert "§ 551" in page and "Keine Rechtsberatung" in page and "gesetze-im-internet.de/bgb/__551.html" in page
    assert "Übergabeprotokoll" in page and "StVO" not in page


def test_webhook_checks_amount(client, fake):
    order_it(client)
    o = last()
    pay(client, o, amount=1)
    assert last().status == "new"


def test_laws_down_marks_failed_and_owner_can_rerun(client, fake, logged_in):
    order_it(client)
    o = last()
    fake.status = 500
    pay(client, o)
    o = last()
    assert o.status == "failed" and "HTTP 500" in o.error
    fake.status = 200
    logged_in.post(f"/admin/gesetze/{o.id}/rerun", data={"csrf": logged_in.csrf})
    assert last().status == "review"


def test_owner_can_test_without_stripe(logged_in, fake):
    with setting(gesetze_enabled=False):
        order_it(logged_in)
        o = last()
        logged_in.post(f"/admin/gesetze/{o.id}/mark-paid", data={"csrf": logged_in.csrf})
        assert last().status == "review"


def test_erase_and_retention(client, fake, logged_in):
    order_it(client)
    o = last()
    logged_in.post(f"/admin/gesetze/{o.id}/reject", data={"csrf": logged_in.csrf, "note": "x"})
    with SessionLocal() as db:
        db.get(GesetzeOrder, o.id).created_at = datetime.now(timezone.utc) - timedelta(days=400)
        db.commit()
    assert gr.purge_old() >= 1
    o = last()
    assert o.erased_at and o.situation == "" and o.customer_email == "" and o.gross_cents > 0


def test_collect_dedupes_and_keeps_text():
    s = type("S", (), {"laws_api_url": "http://x"})()
    f = FakeLaws()
    hits = laws.collect(s, ["a", "b"], client=f.client)
    assert len(hits) == 3 and hits[0]["enbez"] == "§ 551" and hits[2]["text"] == HITS[2]["text"]


def test_pages_card_and_privacy(client, fake):
    terms = client.get("/gesetze/bedingungen").text
    assert "Keine Rechtsdienstleistung" in terms and "§ 356" in terms and "14,99 €" in terms and "oroskop" not in terms
    assert "Anwaltsgespräch (Privatpersonen)" in client.get("/datenschutz").text
    assert 'href="/gesetze"' in client.get("/").text
