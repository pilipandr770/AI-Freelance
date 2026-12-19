import hashlib
import hmac
import json
import re
import time
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import Order
from app.orders import ki_check, pricing, sitecheck, stripe_pay
from app.orders.catalog import SERVICES
from app.services import set_automation_stopped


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


@pytest.fixture(autouse=True)
def stub_runner():
    calls = []

    def runner(inputs):
        calls.append(inputs)
        return ("# Bericht\n\nAlles gut. <script>alert(1)</script>",
                {"models": ["claude-opus-5-5"], "skill": "seo-audit (Anthropic)", "input_tokens": 1000,
                 "output_tokens": 500, "web_searches": 2, "api_cost_usd": 0.034, "api_cost_eur": 0.031})
    app.state.order_runners = {"ki-sichtbarkeit": runner}
    yield calls
    del app.state.order_runners


def csrf(client, path="/auftrag?service=ki-sichtbarkeit"):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


FORM = {"service": "ki-sichtbarkeit", "url": "beispiel.de", "name": "Erika Muster", "email": "erika@beispiel.de",
        "consent_agb": "1", "consent_datenschutz": "1", "consent_ki": "1", "consent_unternehmer": "1"}


def submit(client, **extra):
    data = {**FORM, **extra, "csrf": csrf(client)}
    return client.post("/auftrag", data=data)


def last_order() -> Order:
    with SessionLocal() as db:
        return db.query(Order).order_by(Order.id.desc()).first()


# ---------------------------------------------------------------- pricing

def test_price_formula():
    svc = {"est_input_tokens": 1_000_000, "est_output_tokens": 0, "server_eur": 1.0, "review_minutes": 30}
    with setting(usd_eur=1.0, review_hourly_eur=60.0, margin_pct=10.0, vat_pct=19.0):
        q = pricing.quote(svc, settings, model="claude-opus-5-5")
    assert q.api_eur == 6.0           # $4 x 1.5
    assert q.review_eur == 30.0
    # (6 + 1 + 30) * 1.1 = 40.7 -> 41 € net
    assert (q.net_cents, q.vat_cents, q.gross_cents) == (4100, 779, 4879)
    assert pricing.eur(123456) == "1.234,56 €"


def test_catalog_quote_is_reasonable():
    q = pricing.quote(SERVICES["ki-sichtbarkeit"], settings)
    assert 1000 <= q.gross_cents <= 10000


# ---------------------------------------------------------------- site check

@pytest.mark.parametrize("url", ["http://localhost/x", "ftp://a.de", "https://user:pw@a.de", "https://a.de:8080",
                                 "http://router.local"])
def test_unsafe_urls_rejected(url):
    with pytest.raises(sitecheck.UnsafeURL):
        sitecheck.normalize_url(url)


def test_private_ip_rejected():
    with pytest.raises(sitecheck.UnsafeURL):
        sitecheck._resolve_public("127.0.0.1")


HTML = """<html lang="de"><head><title>Bäckerei Muster – Frankfurt</title>
<meta name="description" content="Frisches Brot"><meta name="viewport" content="width=device-width">
<link rel="canonical" href="https://beispiel.de/">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Bakery","address":{"@type":"PostalAddress"}}</script>
<script>var x = 1;</script></head><body><h1>Brot aus <b>Frankfurt</b></h1><h2>Öffnungszeiten</h2>
<img src="a.jpg"><img src="b.jpg" alt="Brot"><p>Wir backen seit 1950.</p></body></html>"""


def test_page_facts():
    f = sitecheck.page_facts(HTML)
    assert f["title"] == "Bäckerei Muster – Frankfurt"
    assert f["h1"] == ["Brot aus Frankfurt"] and f["h2"] == ["Öffnungszeiten"]
    assert f["structured_data_types"] == ["Bakery", "PostalAddress"]
    assert f["images"] == 2 and f["images_without_alt"] == 1
    assert "var x" not in f["text_excerpt"] and "seit 1950" in f["text_excerpt"]


def mock_site(robots="User-agent: GPTBot\nDisallow: /\n\nSitemap: https://beispiel.de/sitemap.xml\n"):
    def handler(req: httpx.Request):
        path = req.url.path
        if req.url.host == "beispiel.de" and path == "/":
            return httpx.Response(301, headers={"location": "https://www.beispiel.de/"})
        if path == "/":
            return httpx.Response(200, text=HTML, headers={"content-type": "text/html; charset=utf-8"})
        if path == "/robots.txt":
            return httpx.Response(200, text=robots)
        if path == "/sitemap.xml" and req.url.host == "beispiel.de":
            return httpx.Response(200, text="<urlset><url><loc>a</loc></url><url><loc>b</loc></url></urlset>")
        return httpx.Response(404, text="nope")
    return sitecheck.Fetcher(client=httpx.Client(transport=httpx.MockTransport(handler)), resolver=lambda h: None)


def test_collect_follows_redirect_and_reads_robots():
    facts = sitecheck.collect("https://beispiel.de", mock_site())
    assert facts["final_url"] == "https://www.beispiel.de/"
    assert facts["robots_txt"]["bots"]["GPTBot"] is False
    assert facts["robots_txt"]["bots"]["ClaudeBot"] is True
    assert facts["llms_txt"]["present"] is False
    assert facts["sitemap"]["url"] == "https://beispiel.de/sitemap.xml"


def test_redirect_to_internal_address_blocked():
    def handler(req):
        return httpx.Response(302, headers={"location": "http://localhost/admin"})
    f = sitecheck.Fetcher(client=httpx.Client(transport=httpx.MockTransport(handler)), resolver=lambda h: None)
    with pytest.raises(sitecheck.UnsafeURL):
        f.get("https://beispiel.de/")


# ---------------------------------------------------------------- Claude call

def test_ki_check_run_continues_paused_turn_and_reports_cost():
    usage = SimpleNamespace(input_tokens=50_000, output_tokens=10_000, cache_read_input_tokens=0,
                            cache_creation_input_tokens=0, server_tool_use=SimpleNamespace(web_search_requests=2))
    paused = SimpleNamespace(stop_reason="pause_turn", model="claude-opus-5-5", usage=usage, content=[])
    done = SimpleNamespace(stop_reason="end_turn", model="claude-opus-5-5", usage=usage,
                           content=[SimpleNamespace(type="text", text="# Bericht")])
    responses = [paused, done]
    seen = []

    @contextmanager
    def stream(**kw):
        seen.append(kw)
        yield SimpleNamespace(get_final_message=lambda: responses.pop(0))
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    report, info = ki_check.run({"url": "https://beispiel.de"}, settings, client=client, fetcher=mock_site())
    assert report == "# Bericht"
    assert len(seen) == 2 and seen[0]["model"] == settings.claude_model
    assert "<website_daten>" in seen[0]["messages"][0]["content"]
    assert "seo-audit" in seen[0]["system"]
    assert info["input_tokens"] == 100_000 and info["web_searches"] == 4
    # 100k x $4 + 20k x $20 per MTok + 4 searches x $0.01
    assert info["api_cost_usd"] == pytest.approx(0.4 + 0.4 + 0.04)


# ---------------------------------------------------------------- public flow

def test_orders_closed_for_public(client):
    assert "noch keine Aufträge" in client.get("/auftrag").text
    data = {**FORM, "csrf": csrf(client, "/admin/login")}
    assert client.post("/auftrag", data=data).status_code == 403
    assert "Aufträge bald möglich" in client.get("/").text


def test_consents_required(client):
    with setting(orders_enabled=True):
        r = submit(client, consent_agb="")
    assert "Pflicht-Häkchen" in r.text and last_order() is None


def test_internal_url_rejected_in_form(client):
    with setting(orders_enabled=True):
        r = submit(client, url="http://localhost/admin")
    assert "nicht erlaubt" in r.text and last_order() is None


def test_full_order_flow(logged_in, stub_runner):
    c = logged_in
    r = submit(c, wettbewerber="konkurrenz.de\nandere.de\ndritte.de")
    assert r.status_code == 303
    order = last_order()
    assert order.status == "quoted" and order.gross_cents > 0  # fixed price: payable at once
    assert json.loads(order.inputs_json)["wettbewerber"] == ["https://konkurrenz.de", "https://andere.de"]
    status_page = r.headers["location"]
    assert "Preis" in c.get(status_page).text

    tok = c.csrf
    c.post(f"/admin/orders/{order.id}/quote", data={"csrf": tok, "net_eur": "40", "note": "Gern!"})
    order = last_order()
    assert order.status == "quoted" and (order.net_cents, order.vat_cents, order.gross_cents) == (4000, 760, 4760)
    page = c.get(status_page).text
    assert "47,60 €" in page and "Gern!" in page

    c.post(f"/admin/orders/{order.id}/mark-paid", data={"csrf": tok})
    order = last_order()
    assert order.status == "review" and stub_runner[0]["url"] == "https://beispiel.de"
    assert "geprüft" in c.get(status_page).text and "Alles gut" not in c.get(status_page).text

    c.post(f"/admin/orders/{order.id}/result", data={"csrf": tok, "result_md": "# Bericht\n\nKorrigiert. <script>x</script>",
                                                     "review_minutes": "15"})
    c.post(f"/admin/orders/{order.id}/deliver", data={"csrf": tok})
    page = c.get(status_page).text
    assert last_order().status == "delivered"
    assert "Korrigiert." in page and "<script>x" not in page and "&lt;script&gt;" in page
    assert "claude-opus-5-5" in page and "15 Minuten" in page and "seo-audit" in page


def test_kill_switch_blocks_execution(logged_in, stub_runner):
    submit(logged_in)
    order = last_order()
    logged_in.post(f"/admin/orders/{order.id}/quote", data={"csrf": logged_in.csrf})
    with SessionLocal() as db:
        set_automation_stopped(db, True)
    logged_in.post(f"/admin/orders/{order.id}/mark-paid", data={"csrf": logged_in.csrf})
    assert last_order().status == "paid" and stub_runner == []
    r = logged_in.post(f"/admin/orders/{order.id}/run", data={"csrf": logged_in.csrf})
    assert r.status_code == 423


def test_failed_run_can_be_retried(logged_in):
    def boom(inputs):
        raise RuntimeError("API down")
    app.state.order_runners = {"ki-sichtbarkeit": boom}
    submit(logged_in)
    order = last_order()
    logged_in.post(f"/admin/orders/{order.id}/quote", data={"csrf": logged_in.csrf})
    logged_in.post(f"/admin/orders/{order.id}/mark-paid", data={"csrf": logged_in.csrf})
    assert last_order().status == "failed" and "API down" in last_order().error
    app.state.order_runners = {"ki-sichtbarkeit": lambda i: ("ok", {"models": []})}
    logged_in.post(f"/admin/orders/{order.id}/run", data={"csrf": logged_in.csrf})
    assert last_order().status == "review"


def test_admin_order_pages_need_login(client):
    assert client.get("/admin/orders").status_code == 303


# ---------------------------------------------------------------- Stripe

def signed(payload: dict, secret: str, ts: int | None = None):
    body = json.dumps(payload).encode()
    ts = ts or int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return body, f"t={ts},v1={sig}"


def quoted_order(client):
    submit(client)
    order = last_order()
    client.post(f"/admin/orders/{order.id}/quote", data={"csrf": client.csrf})
    return last_order()


def test_stripe_checkout_and_webhook(logged_in, stub_runner):
    sent = []

    def handler(req: httpx.Request):
        sent.append(req)
        return httpx.Response(200, json={"id": "cs_test_1", "url": "https://checkout.stripe.com/c/pay/cs_test_1"})
    app.state.stripe_http = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        with setting(stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test"):
            order = quoted_order(logged_in)
            page = logged_in.get(f"/auftrag/{order.token}").text
            tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
            r = logged_in.post(f"/auftrag/{order.token}/bezahlen", data={"csrf": tok})
            assert r.headers["location"].startswith("https://checkout.stripe.com/")
            form = dict(x.split("=", 1) for x in sent[0].content.decode().split("&"))
            assert form["line_items%5B0%5D%5Bprice_data%5D%5Bunit_amount%5D"] == str(order.gross_cents)

            event = {"type": "checkout.session.completed", "data": {"object": {
                "id": "cs_test_1", "payment_status": "paid", "amount_total": order.gross_cents,
                "payment_intent": "pi_1", "metadata": {"order_id": str(order.id)}}}}
            body, sig = signed(event, "wrong")
            assert logged_in.post("/stripe/webhook", content=body, headers={"stripe-signature": sig}).status_code == 400
            body, sig = signed(event, "whsec_test")
            assert logged_in.post("/stripe/webhook", content=body, headers={"stripe-signature": sig}).status_code == 200
            o = last_order()
            assert o.status == "review" and o.payment_ref == "pi_1" and len(stub_runner) == 1
    finally:
        del app.state.stripe_http


def test_webhook_amount_mismatch_ignored(logged_in, stub_runner):
    with setting(stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test"):
        order = quoted_order(logged_in)
        with SessionLocal() as db:
            db.get(Order, order.id).stripe_session_id = "cs_x"
            db.commit()
        event = {"type": "checkout.session.completed", "data": {"object": {
            "id": "cs_x", "payment_status": "paid", "amount_total": 100, "metadata": {"order_id": str(order.id)}}}}
        body, sig = signed(event, "whsec_test")
        logged_in.post("/stripe/webhook", content=body, headers={"stripe-signature": sig})
    assert last_order().status == "quoted" and stub_runner == []


def test_old_webhook_signature_rejected():
    body, sig = signed({"type": "x"}, "s", ts=int(time.time()) - 3600)
    with pytest.raises(stripe_pay.StripeError):
        stripe_pay.verify_webhook(body, sig, "s")


def test_agb_page(client):
    r = client.get("/agb")
    assert r.status_code == 200 and "§ 14 BGB" in r.text
