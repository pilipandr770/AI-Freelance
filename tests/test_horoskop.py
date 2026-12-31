import base64
import hashlib
import hmac
import json
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.horoskop import astrolog, routes as hr
from app.main import app
from app.models import HoroskopMessage, HoroskopOrder

PDF = b"%PDF-1.7 test" + b"0" * 2000
FORM = {"name": "Mira Muster", "email": "mira@example.com", "method": "lal_kitab", "birth_date": "1990-05-15",
        "birth_time": "14:30", "birth_place": "Berlin", "wish": "Wie geht es beruflich weiter?", "style": "warm",
        **{f"consent_{k}": "1" for k in hr.CONSENTS}}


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


class FakeAstrolog:
    """Stands in for the Astrolog service: records calls, answers like the real API."""

    def __init__(self, report_status="done", check_error=None):
        self.calls, self.report_status, self.check_error = [], report_status, check_error
        self.text = "# Mein Horoskop\n\nText <script>x</script>\n\n" + "Die Sterne sagen etwas Freundliches. " * 10
        self.client = httpx.Client(transport=httpx.MockTransport(self.handler))

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, request.url.path, body, request.headers.get("authorization")))
        path = request.url.path
        if path.endswith("/check"):
            if self.check_error:
                return httpx.Response(422, json={"error": self.check_error})
            return httpx.Response(200, json={"ok": True, "place": "Berlin, Deutschland", "tz": "Europe/Berlin"})
        if path.endswith("/ask"):
            return httpx.Response(200, json={"reply": "Das zeigt dein Horoskop so."})
        if request.method == "DELETE":
            return httpx.Response(200, json={"status": "deleted"})
        if request.method == "POST":
            return httpx.Response(202, json={"status": "running"})
        if self.report_status == "done":
            return httpx.Response(200, json={"status": "done", "interpretation": self.text,
                                             "calendar_end_date": "2027-01-17", "place": "Berlin",
                                             "pdf_base64": base64.b64encode(PDF).decode()})
        return httpx.Response(200, json={"status": self.report_status, "error": "kaputt"})


@pytest.fixture
def fake():
    f = FakeAstrolog()
    app.state.astrolog_http = f.client
    sent = []
    app.state.stripe_http = httpx.Client(transport=httpx.MockTransport(
        lambda req: (sent.append(req), httpx.Response(200, json={"id": "cs_h1", "url": "https://checkout.stripe.com/c/pay/cs_h1"}))[1]))
    f.stripe = sent
    with setting(astrolog_api_url="https://astro.example", astrolog_api_token="tok", horoskop_enabled=True,
                 stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test"):
        yield f
    del app.state.astrolog_http
    del app.state.stripe_http


def csrf(client, path="/horoskop") -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def order_it(client, **extra):
    return client.post("/horoskop", data={**FORM, **extra, "csrf": csrf(client)})


def last() -> HoroskopOrder:
    with SessionLocal() as db:
        return db.query(HoroskopOrder).order_by(HoroskopOrder.id.desc()).first()


def signed(order, secret="whsec_test"):
    event = {"type": "checkout.session.completed", "data": {"object": {
        "id": order.stripe_session_id, "payment_status": "paid", "amount_total": order.gross_cents,
        "payment_intent": "pi_1", "metadata": {"horoskop_id": str(order.id)}}}}
    body, ts = json.dumps(event).encode(), int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return body, f"t={ts},v1={sig}"


def pay(client, order):
    body, sig = signed(order)
    return client.post("/stripe/webhook", content=body, headers={"stripe-signature": sig})


# ---------------------------------------------------------------- public form

def test_closed_for_public_until_enabled(client, fake):
    with setting(horoskop_enabled=False):
        assert "startet in Kürze" in client.get("/horoskop").text
        token = csrf(client, "/admin/login")  # any page with a form sets the session token
        assert client.post("/horoskop", data={**FORM, "csrf": token}).status_code == 403


def test_order_creates_checkout_with_fixed_price(client, fake):
    r = order_it(client)
    assert r.status_code == 303 and r.headers["location"].startswith("https://checkout.stripe.com/")
    order = last()
    assert order.status == "new" and order.gross_cents == 999 and order.net_cents + order.vat_cents == 999
    assert order.vat_cents == 160 and order.consent_text_version == hr.CONSENT_VERSION
    form = dict(x.split("=", 1) for x in fake.stripe[0].content.decode().split("&"))
    assert form["line_items%5B0%5D%5Bprice_data%5D%5Bunit_amount%5D"] == "999"
    assert "metadata%5Bhoroskop_id%5D" in form and "metadata%5Border_id%5D" not in form
    # Name and e-mail never go to Astrolog, only the birth data and the wish
    method, path, body, auth = fake.calls[0]
    assert path.endswith("/api/felix/check") and auth == "Bearer tok"
    assert set(body) == {"birth_date", "birth_time", "birth_place"}


def test_all_consents_required(client, fake):
    data = {k: v for k, v in FORM.items() if k != "consent_widerruf"}
    r = client.post("/horoskop", data={**data, "csrf": csrf(client)})
    assert "Pflicht-Häkchen" in r.text and last() is None


def test_bad_place_is_shown_before_payment(client):
    f = FakeAstrolog(check_error="Den Geburtsort habe ich nicht gefunden. Bitte Stadt und Land angeben.")
    app.state.astrolog_http = f.client
    try:
        with setting(astrolog_api_url="https://astro.example", astrolog_api_token="tok", horoskop_enabled=True,
                     stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test"):
            r = order_it(client)
    finally:
        del app.state.astrolog_http
    assert "nicht gefunden" in r.text and last() is None


def test_astrolog_down_blocks_order_politely(client):
    app.state.astrolog_http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(502, text="bad")))
    try:
        with setting(astrolog_api_url="https://astro.example", astrolog_api_token="tok", horoskop_enabled=True,
                     stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test"):
            r = order_it(client)
    finally:
        del app.state.astrolog_http
    assert r.status_code == 503 and "nicht erreichbar" in r.text and last() is None


@pytest.mark.parametrize("field,value", [("method", "tarot"), ("birth_time", "99:99"), ("email", "keine-mail")])
def test_invalid_fields(client, fake, field, value):
    r = order_it(client, **{field: value})
    assert last() is None and r.status_code == 200


def test_astrolog_url_must_be_https():
    class S:
        astrolog_api_url, astrolog_api_token = "http://astro.example", "tok"
    assert not astrolog.configured(S())


# ---------------------------------------------------------------- payment, generation, review, delivery

def test_paid_order_runs_review_then_delivery(client, fake, logged_in):
    order_it(client)
    order = last()
    assert pay(client, order).json() == {"ok": True}
    after = last()
    # TestClient runs background tasks: Astrolog was called, text and PDF are stored, owner review is next
    assert after.status == "review" and after.has_pdf and after.interpretation_md.startswith("# Mein Horoskop")
    assert hr.pdf_path(after.id).read_bytes() == PDF
    assert any(c[0] == "POST" and c[1].endswith("/reports") for c in fake.calls)
    page = client.get(f"/horoskop/{after.token}").text
    assert "wird jetzt von einem Menschen angesehen" in page and "Mein Horoskop" not in page
    assert client.get(f"/horoskop/{after.token}/horoskop.pdf").status_code == 404
    # owner looks and delivers
    detail = logged_in.get(f"/admin/horoskop/{after.id}")
    assert detail.status_code == 200 and "&lt;script&gt;" in detail.text and "<script>x" not in detail.text
    assert logged_in.get(f"/admin/horoskop/{after.id}/horoskop.pdf").content == PDF
    logged_in.post(f"/admin/horoskop/{after.id}/deliver", data={"csrf": logged_in.csrf})
    assert last().status == "delivered"
    page = client.get(f"/horoskop/{after.token}").text
    assert "Mein Horoskop" in page and "<script>x" not in page and "KI" in page
    pdf = client.get(f"/horoskop/{after.token}/horoskop.pdf")
    assert pdf.content == PDF and pdf.headers["content-type"] == "application/pdf"


def test_auto_deliver_setting(client, fake):
    with setting(horoskop_auto_deliver=True):
        order_it(client)
        pay(client, last())
    assert last().status == "delivered"


def test_webhook_checks_amount_and_session(client, fake):
    order_it(client)
    order = last()
    body, sig = signed(order)
    forged = json.loads(body)
    forged["data"]["object"]["amount_total"] = 100
    data = json.dumps(forged).encode()
    ts = int(time.time())
    sig2 = hmac.new(b"whsec_test", f"{ts}.".encode() + data, hashlib.sha256).hexdigest()
    client.post("/stripe/webhook", content=data, headers={"stripe-signature": f"t={ts},v1={sig2}"})
    assert last().status == "new"
    assert client.post("/stripe/webhook", content=body, headers={"stripe-signature": "t=1,v1=bad"}).status_code == 400


def test_failed_astrolog_marks_failed_and_can_restart(client, fake, logged_in, monkeypatch):
    monkeypatch.setattr(hr, "POLL_SECONDS", 0)
    fake.report_status = "failed"
    order_it(client)
    pay(client, last())
    assert last().status == "failed" and "kaputt" in last().error
    page = client.get(f"/horoskop/{last().token}").text
    assert "Verzögerung" in page
    fake.report_status = "done"
    logged_in.post(f"/admin/horoskop/{last().id}/rerun", data={"csrf": logged_in.csrf})
    assert last().status == "review"


def test_kill_switch_holds_generation(client, fake):
    from app.services import set_automation_stopped
    order_it(client)
    with SessionLocal() as db:
        set_automation_stopped(db, True)
    pay(client, last())
    assert last().status == "paid" and not any(c[0] == "POST" and c[1].endswith("/reports") for c in fake.calls)


def test_owner_can_test_without_stripe(logged_in, fake):
    with setting(horoskop_enabled=False):
        logged_in.post("/horoskop", data={**FORM, "csrf": csrf(logged_in)})
        order = last()
        logged_in.post(f"/admin/horoskop/{order.id}/mark-paid", data={"csrf": logged_in.csrf})
    assert last().status == "review"


# ---------------------------------------------------------------- questions to Felix

def deliver(client, fake):
    with setting(horoskop_auto_deliver=True):
        order_it(client)
        pay(client, last())
    return last()


def test_customer_questions_are_answered_and_limited(client, fake, monkeypatch):
    order = deliver(client, fake)
    tok = csrf(client, f"/horoskop/{order.token}")
    r = client.post(f"/horoskop/{order.token}/frage", data={"csrf": tok, "text": "Und die Liebe?"})
    assert r.status_code == 303
    with SessionLocal() as db:
        msgs = db.query(HoroskopMessage).order_by(HoroskopMessage.id).all()
    assert [m.role for m in msgs] == ["customer", "felix"] and msgs[1].text.startswith("Das zeigt")
    page = client.get(f"/horoskop/{order.token}").text
    assert "Felix (KI)" in page and "Noch 14 Fragen" in page
    monkeypatch.setattr(hr, "MAX_QUESTIONS", 1)
    client.post(f"/horoskop/{order.token}/frage", data={"csrf": tok, "text": "Noch eine?"})
    with SessionLocal() as db:
        assert db.query(HoroskopMessage).count() == 2


def test_questions_only_after_delivery_and_with_csrf(client, fake):
    order_it(client)
    order = last()
    tok = csrf(client, f"/horoskop/{order.token}")
    client.post(f"/horoskop/{order.token}/frage", data={"csrf": tok, "text": "Hallo?"})
    with SessionLocal() as db:
        assert db.query(HoroskopMessage).count() == 0
    assert client.post(f"/horoskop/{order.token}/frage", data={"csrf": "x", "text": "Hallo?"}).status_code == 400


def test_unknown_token_is_404(client, fake):
    assert client.get("/horoskop/gibtsnicht").status_code == 404


# ---------------------------------------------------------------- erasure

def test_erase_after_retention_and_on_request(client, fake, logged_in):
    order = deliver(logged_in, fake)
    logged_in.post(f"/horoskop/{order.token}/frage", data={"csrf": csrf(logged_in, f"/horoskop/{order.token}"), "text": "Hallo?"})
    logged_in.post(f"/admin/horoskop/{order.id}/erase", data={"csrf": logged_in.csrf})
    after = last()
    assert after.erased_at and after.customer_email == "" and after.inputs_json == "{}" and not after.has_pdf
    assert after.gross_cents == 999 and not hr.pdf_path(order.id).exists()
    assert any(c[0] == "DELETE" for c in fake.calls)
    with SessionLocal() as db:
        assert db.query(HoroskopMessage).count() == 0


def test_purge_old_only_touches_finished_old_orders(client, fake):
    order = deliver(client, fake)
    assert hr.purge_old() == 0
    with SessionLocal() as db:
        db.get(HoroskopOrder, order.id).created_at = datetime.now(timezone.utc) - timedelta(days=400)
        db.commit()
    assert hr.purge_old() == 1 and last().erased_at


def test_stale_running_order_becomes_failed(client, fake):
    order_it(client)
    with SessionLocal() as db:
        o = db.get(HoroskopOrder, last().id)
        o.status, o.paid_at = "running", datetime.now(timezone.utc) - timedelta(minutes=40)
        db.commit()
    assert hr.recover_stale() == 1 and last().status == "failed"


# ---------------------------------------------------------------- pages

def test_legal_and_listing_pages(client, fake):
    terms = client.get("/horoskop/bedingungen").text
    assert "Widerrufsbelehrung" in terms and "§ 356" in terms and "9,99 €" in terms
    assert "Horoskop (Privatpersonen)" in client.get("/datenschutz").text
    assert "/horoskop" in client.get("/auftrag").text


def test_language_choice_goes_to_astrolog_and_auto_sends_none(client, fake):
    order_it(client, language="uk", wish="Hello")
    assert json.loads(last().inputs_json)["language"] == "uk"
    pay(client, last())
    start = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/reports")][-1][2]
    assert start["language"] == "uk" and start["language_sample"] == "Hello"
    fake.calls.clear()
    order_it(client, language="auto")
    pay(client, last())
    start = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/reports")][-1][2]
    assert "language" not in start


def test_unknown_language_falls_back_to_auto(client, fake):
    order_it(client, language="xx<script>")
    assert json.loads(last().inputs_json)["language"] == "auto"


def test_purchase_marker_only_for_paid_orders(client, fake):
    """The Meta Purchase event is fired by consent.js only if this marker is present (and only after consent)."""
    order_it(client)
    order = last()
    assert 'id="fb-purchase"' not in client.get(f"/horoskop/{order.token}?bezahlt=1").text  # not paid yet
    pay(client, order)
    after = last()
    page = client.get(f"/horoskop/{after.token}?bezahlt=1").text
    assert 'id="fb-purchase"' in page and 'data-value="9.99"' in page
    assert 'id="fb-purchase"' not in client.get(f"/horoskop/{after.token}").text
    assert "fbq(" not in page  # still nothing inline: the script file sends the event after consent


def test_auto_deliver_never_sends_empty_or_short_result(client, fake, monkeypatch):
    fake.text = "# Mein Horoskop"
    sent = []
    monkeypatch.setattr(hr, "_notify", lambda to, subject, body: sent.append((to, subject, body)))
    with setting(horoskop_auto_deliver=True):
        order_it(client)
        pay(client, last())
    order = last()
    assert order.status == "failed" and "zu kurz" in order.error
    assert not any("fertig" in subj for _, subj, _ in sent)  # the customer got no "your horoscope is ready" mail
    # the owner is told which order failed, without any personal data
    owner = [m for m in sent if "Fehler" in m[1]]
    assert owner and "Berlin" not in owner[0][2] and order.customer_email not in owner[0][2]
    assert order.customer_name not in owner[0][1] + owner[0][2]


def test_promises_follow_the_delivery_mode(client, fake):
    manual = client.get("/horoskop").text
    assert "sieht jedes Horoskop vor der Lieferung an" in manual
    with setting(horoskop_auto_deliver=True):
        auto = client.get("/horoskop").text
        assert "sieht jedes Horoskop vor der Lieferung an" not in auto and "automatisch geliefert" in auto
        assert "automatisch geliefert" in client.get("/horoskop/bedingungen").text
        assert "Ausnahme" in client.get("/").text
        assert "ohne Ansicht durch einen Menschen" in client.get("/auftrag").text
        assert "Ausnahme" in client.get("/nutzungsbedingungen").text


def test_admin_hides_personal_content_when_delivery_is_automatic(client, fake, logged_in):
    with setting(horoskop_auto_deliver=True):
        order_it(client, wish="Geheimer Wunsch 4711")
        pay(client, last())
        o = last()
        assert o.status == "delivered"
        page = logged_in.get(f"/admin/horoskop/{o.id}").text
        assert "Geheimer Wunsch 4711" not in page and "Die Sterne sagen" not in page and "trotzdem anzeigen" in page
        shown = logged_in.get(f"/admin/horoskop/{o.id}?zeige=1").text
        assert "Geheimer Wunsch 4711" in shown and "Die Sterne sagen" in shown
