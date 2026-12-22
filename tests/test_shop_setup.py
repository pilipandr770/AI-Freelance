import json
from datetime import date, timedelta

import httpx
import pytest

from app.config import settings
from app.main import app
from app.orders import shop_setup
from app.security import decrypt
from app.services import set_automation_stopped
from app.db import SessionLocal
from tests.test_orders import csrf, last_order, setting

PATH = "/auftrag?service=shop-einrichtung"
TOKEN = "ssk_" + "A1b2C3d4" * 5
PRESETS = {"theme_preset": ["emerald_dark", "slate_light"], "font_preset": ["system_sans"],
           "homepage_layout": ["hero_grid"], "font_size_preset": ["medium"]}
PLAN = {
    "settings": {"site_name": "Rösterei Muster", "theme_preset": "slate_light", "accent_color": "#aa5500",
                 "logo_url": "bild:1"},
    "categories": [{"ref": "c1", "name": "Kaffee", "image": "bild:1"}],
    "products": [{"name": "Espresso 250 g", "price": 8.9, "category_ref": "c1", "short_description": "Kräftig"}],
    "homepage_blocks": [{"id": 5, "title": "Unser Kaffee", "link_type": "category", "category_ref": "c1"}],
    "blog_posts": [{"title": "Willkommen", "content": "<p>Hallo</p>", "tags": "Kaffee"}],
    "ai_settings": {"chatbot_name": "Röstberater", "chatbot_tone": "friendly",
                    "chatbot_system_prompt": "Du berätst Kunden der Rösterei auf Deutsch.",
                    "blogger_language": "de", "blogger_min_words": 600, "blogger_max_words": 1200},
    "blog_plan": [{"plan_date": (date.today() + timedelta(days=3)).isoformat(), "topic": "Filterkaffee brühen", "keywords": "Filterkaffee"}],
    "hinweise": "Preise bitte prüfen.",
}
FORM = {"service": "shop-einrichtung", "shop_url": "https://roesterei.shop.example/admin", "api_token": TOKEN,
        "firma": "Rösterei Muster", "branche": "Kaffeerösterei", "sortiment": "Espresso 250 g, 8,90 €",
        "name": "Erika Muster", "email": "erika@beispiel.de", "consent_agb": "1", "consent_datenschutz": "1",
        "consent_ki": "1", "consent_unternehmer": "1", "consent_zugriff": "1", "consent_rechte": "1"}


@pytest.fixture(autouse=True)
def shop_domain():
    with setting(smartshop_domain="shop.example"):
        yield


class FakeShop:
    """In-memory SmartShop API v1 behind httpx.MockTransport (checks the bearer token)."""

    def __init__(self, scopes=("read", "catalog:write", "content:write"), new_api=True):
        self.scopes = list(scopes)
        self.new_api = new_api
        self.calls = []
        self.next_id = 100

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "roesterei.shop.example" and request.url.scheme == "https"
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": "invalid_token"})
        path = request.url.path.removeprefix("/api/v1")
        self.calls.append((request.method, path, request.content if request.method != "GET" else b""))
        if request.method == "GET":
            data = {"/store": {"id": 1, "presets": PRESETS, "homepage_link_types": ["shop", "category", "custom"],
                               "token": {"scopes": self.scopes}},
                    "/settings": {"site_name": "SmartShop"}, "/categories": {"items": []},
                    "/products": {"items": []}, "/homepage-blocks": {"items": [{"id": 5, "title": "About"}]},
                    "/blog-posts": {"items": []}}
            if self.new_api:
                data["/ai-settings"] = {"chatbot_name": "ШІ-продавець", "readonly": {"chatbot_enabled": True}}
                data["/blog-plans"] = {"items": []}
            if path not in data:
                return httpx.Response(404, json={"error": "not_found"})
            return httpx.Response(200, json=data[path])
        self.next_id += 1
        if path == "/images":
            return httpx.Response(201, json={"path": f"/images/{self.next_id}.webp"})
        if path == "/categories":
            return httpx.Response(201, json={"id": self.next_id, "slug": "kaffee"})
        if path == "/products" and b"Fehler" in request.content:
            return httpx.Response(422, json={"error": "invalid", "message": "kaputt"})
        return httpx.Response(200 if request.method == "PATCH" else 201, json={"id": self.next_id})

    def client(self, base_url="https://roesterei.shop.example", token=TOKEN):
        return shop_setup.ShopClient(base_url, token, http=httpx.Client(transport=httpx.MockTransport(self.handler)))


# ---------------------------------------------------------------- pure functions

def test_normalize_shop_url():
    assert shop_setup.normalize_shop_url("roesterei.shop.example", "shop.example") == "https://roesterei.shop.example"
    assert shop_setup.normalize_shop_url("http://Roesterei.shop.example/x?y", "shop.example") == "https://roesterei.shop.example"
    for bad in ("https://evil.example", "https://shop.example", "https://a.b.shop.example", "https://x.shop.example:8443",
                "https://user@x.shop.example", "https://api.shop.example", "https://evilshop.example",
                "https://-x.shop.example"):
        with pytest.raises(shop_setup.PlanError):
            shop_setup.normalize_shop_url(bad, "shop.example")


def test_token_format():
    assert shop_setup.valid_token(TOKEN)
    for bad in ("", "ssk_short", "sk_live_" + "a" * 30, TOKEN + " x", "ssk_" + "a" * 30 + "<"):
        assert not shop_setup.valid_token(bad)


def test_validate_plan_ok_and_rules():
    plan = shop_setup.validate_plan(PLAN, n_images=1, presets=PRESETS)
    assert plan["products"][0]["category_ref"] == "c1" and plan["hinweise"]
    assert plan["ai_settings"]["chatbot_name"] == "Röstberater" and plan["blog_plan"][0]["topic"]
    # a plan reviewed a few days late is moved to today instead of failing
    late = shop_setup.validate_plan({"blog_plan": [{"topic": "X", "plan_date": "2026-01-01"}]}, 0,
                                    today=date(2026, 1, 5))
    assert late["blog_plan"][0]["plan_date"] == "2026-01-05"
    bad_cases = [
        {"settings": {"custom_head_code": "<script>"}},
        {"settings": {"theme_preset": "hacker"}},
        {"settings": {"logo_url": "bild:2"}},          # only one image uploaded
        {"settings": {"logo_url": "javascript:alert(1)"}},
        {"settings": {"accent_color": "red"}},
        {"products": [{"name": "X", "price": "9"}]},
        {"products": [{"name": "X", "price": 1, "category_ref": "nope"}]},
        {"products": [{"name": "X", "price": 1, "is_active": "yes"}]},
        {"products": [{"name": "X", "price": 1, "currency": "euro"}]},
        {"settings": {"default_currency": "euro"}},
        {"settings": {"pickup_enabled": "ja"}},
        {"settings": {"products_per_page": 500}},
        {"settings": {"b2b_auto_approve": True}},
        {"settings": {"privacy_policy_text": "x"}},
        {"automation": {"auto_publish": True}},          # publishing articles stays with the shop owner
        {"automation": {"chatbot_enabled": "yes"}},
        {"automation": {"publish_time": "25:00"}},
        {"automation": {"auto_translate_languages": "fr"}},
        {"products": [{"name": f"P{i}", "price": 1} for i in range(31)]},
        {"homepage_blocks": [{"title": "X", "link_type": "custom", "link_value": "javascript:x"}]},
        {"orders": []},
        {"ai_settings": {"chatbot_enabled": False}},     # switching the bot on/off is the owner's decision
        {"ai_settings": {"blogger_auto_generate": True}},
        {"ai_settings": {"chatbot_tone": "aggressive"}},
        {"ai_settings": {"blogger_min_words": 2000, "blogger_max_words": 900}},
        {"blog_plan": [{"topic": "X"}]},
        {"blog_plan": [{"topic": "X", "plan_date": "2001-01-01"}]},
        {"blog_plan": [{"topic": "X", "plan_date": (date.today() + timedelta(days=400)).isoformat()}]},
        {"blog_plan": [{"topic": f"T{i}", "plan_date": date.today().isoformat()} for i in range(15)]},
    ]
    for case in bad_cases:
        with pytest.raises(shop_setup.PlanError):
            shop_setup.validate_plan(case, n_images=1, presets=PRESETS)


def test_validate_plan_updates_and_automation():
    plan = shop_setup.validate_plan({
        "settings": {"default_currency": "EUR", "pickup_enabled": True, "min_order_amount": 15,
                     "products_per_page": 12, "pickup_address": "Hauptstr. 1"},
        "products": [{"id": 7, "is_active": True, "currency": "EUR", "image": "bild:1"}],
        "automation": {"chatbot_enabled": True, "blogger_auto_generate": True, "publish_time": "09:30",
                       "auto_translate_languages": "en,de"}}, n_images=1)
    assert plan["products"][0]["id"] == 7 and plan["products"][0]["price"] is None
    assert plan["automation"]["publish_time"] == "09:30"
    with pytest.raises(shop_setup.PlanError):  # a new product still needs name and price
        shop_setup.validate_plan({"products": [{"is_active": True}]}, 0)


def test_apply_updates_products_and_sets_switches(monkeypatch):
    fake = FakeShop(scopes=["read", "catalog:write", "content:write", "automation:write"])
    plan = shop_setup.validate_plan({
        "settings": {"default_currency": "EUR"},
        "products": [{"id": 7, "is_active": True, "currency": "EUR"}, {"name": "Neu", "price": 3, "is_active": True}],
        "automation": {"blogger_enabled": True, "blogger_auto_generate": True}}, 0)
    log = shop_setup.apply(plan, {"_order_id": 1}, fake.client())
    assert not log.failed, log.failed
    calls = {(m, p): json.loads(b) for m, p, b in fake.calls if m != "GET"}
    assert calls[("PATCH", "/settings")] == {"default_currency": "EUR"}
    assert calls[("PATCH", "/products/7")] == {"currency": "EUR", "is_active": True}
    assert calls[("POST", "/products")]["is_active"] is True
    assert calls[("PATCH", "/ai-settings")] == {"blogger_enabled": True, "blogger_auto_generate": True}
    assert "freigeschaltet" in " ".join(log.done)


def test_run_drops_automation_without_scope(monkeypatch):
    draft = {**PLAN, "automation": {"chatbot_enabled": True}}
    monkeypatch.setattr(shop_setup, "write_report",
                        lambda *a, **kw: ("```json\n" + json.dumps(draft) + "\n```", {"api_cost_eur": 0.1}))
    inputs = {"_order_id": 1, "shop_url": "x", "bilder": [{"name": "a", "width": 1, "height": 1}]}
    _, _, extra = shop_setup.run(inputs, settings, TOKEN, shop=FakeShop().client())
    assert extra["_plan"]["automation"] == {}
    _, _, extra = shop_setup.run(inputs, settings, TOKEN,
                                 shop=FakeShop(scopes=["read", "catalog:write", "content:write",
                                                       "automation:write"]).client())
    assert extra["_plan"]["automation"] == {"chatbot_enabled": True}


def test_extract_json():
    assert shop_setup.extract_json('Hier:\n```json\n{"a": 1}\n```')["a"] == 1
    with pytest.raises(RuntimeError):
        shop_setup.extract_json("kein plan")


def test_run_reads_shop_and_builds_plan(monkeypatch):
    fake = FakeShop()
    seen = {}

    def fake_write(system, prompt, settings_, **kw):
        seen["prompt"] = prompt[-1]["text"]
        return "```json\n" + json.dumps(PLAN) + "\n```", {"models": ["claude-opus-5-5"], "api_cost_eur": 0.1}
    monkeypatch.setattr(shop_setup, "write_report", fake_write)
    inputs = {"_order_id": 1, "shop_url": "https://roesterei.shop.example", "firma": "Rösterei", "bilder":
              [{"name": "01-logo.webp", "width": 10, "height": 10}]}
    md, usage, extra = shop_setup.run(inputs, settings, TOKEN, shop=fake.client())
    assert "Plan für Ihren Shop" in md and extra["_plan"]["categories"][0]["name"] == "Kaffee"
    assert extra["_presets"] == PRESETS
    assert TOKEN not in seen["prompt"] and "<shop_zustand>" in seen["prompt"]
    assert "<handbuch>" in seen["prompt"] and "KI-Verkäufer" in seen["prompt"]
    assert extra["_plan"]["blog_plan"] and extra["_plan"]["ai_settings"]
    assert all(m == "GET" for m, _, _ in fake.calls)  # step 1 never writes


def test_run_on_older_platform_drops_ai_sections(monkeypatch):
    fake = FakeShop(new_api=False)
    monkeypatch.setattr(shop_setup, "write_report",
                        lambda *a, **kw: ("```json\n" + json.dumps(PLAN) + "\n```", {"api_cost_eur": 0.1}))
    _, _, extra = shop_setup.run({"_order_id": 1, "shop_url": "x", "bilder": [{"name": "a", "width": 1,
                                  "height": 1}]}, settings, TOKEN, shop=fake.client())
    assert extra["_plan"]["ai_settings"] == {} and extra["_plan"]["blog_plan"] == []


def test_run_requires_write_scopes(monkeypatch):
    fake = FakeShop(scopes=["read"])
    with pytest.raises(shop_setup.ShopError):
        shop_setup.run({"_order_id": 1, "shop_url": "x"}, settings, TOKEN, shop=fake.client())


# ---------------------------------------------------------------- order flow

def test_submit_stores_token_encrypted(logged_in):
    r = logged_in.post("/auftrag", data={**FORM, "csrf": csrf(logged_in, PATH)})
    assert r.status_code == 303
    order = last_order()
    inputs = json.loads(order.inputs_json)
    assert inputs["shop_url"] == "https://roesterei.shop.example"
    assert "api_token" not in inputs and TOKEN not in order.inputs_json
    assert order.secret_enc and TOKEN not in order.secret_enc and decrypt(order.secret_enc) == TOKEN
    page = logged_in.get(f"/admin/orders/{order.id}").text
    assert TOKEN not in page


@pytest.mark.parametrize("field,value", [("shop_url", "https://evil.example"), ("api_token", "sk_live_123")])
def test_submit_rejects_bad_shop_or_token(logged_in, field, value):
    r = logged_in.post("/auftrag", data={**FORM, field: value, "csrf": csrf(logged_in, PATH)})
    assert r.status_code == 200 and 'class="error"' in r.text
    assert last_order() is None


def _paid_order_with_plan(client):
    seen = {}

    def runner(inputs):
        seen["secret"] = inputs.get("_secret")
        return "## Plan", {"models": ["claude-opus-5-5"], "api_cost_eur": 0.1}, {
            "_plan": shop_setup.validate_plan(PLAN, 1, PRESETS), "_presets": PRESETS}
    app.state.order_runners = {"shop-einrichtung": runner}
    client.post("/auftrag", data={**FORM, "csrf": csrf(client, PATH)})
    order = last_order()
    with SessionLocal() as db:  # pretend one image was uploaded
        o = db.get(type(order), order.id)
        o.inputs_json = json.dumps({**json.loads(o.inputs_json), "bilder": [{"name": "01-logo.webp", "width": 1, "height": 1}]})
        db.commit()
    client.post(f"/admin/orders/{order.id}/quote", data={"csrf": client.csrf})
    client.post(f"/admin/orders/{order.id}/mark-paid", data={"csrf": client.csrf})
    return last_order(), seen


def test_plan_review_apply_deliver(logged_in, tmp_path, monkeypatch):
    fake = FakeShop()
    app.state.shop_client_factory = lambda url, token: fake.client(url, token)
    monkeypatch.setattr(shop_setup.uploads, "read", lambda order_id, name: b"webp-bytes")
    try:
        order, seen = _paid_order_with_plan(logged_in)
        assert seen["secret"] == TOKEN
        assert order.status == "review" and order.plan_json and order.applied_at is None
        assert TOKEN not in order.plan_json and TOKEN not in order.result_md
        page = logged_in.get(f"/admin/orders/{order.id}").text
        assert "Plan im Shop anwenden" in page and "Geprüft → an Kunden liefern" not in page

        # cannot deliver before applying
        assert logged_in.post(f"/admin/orders/{order.id}/deliver", data={"csrf": logged_in.csrf}).status_code == 400

        # owner edit with a forbidden field is refused, a valid edit is saved
        bad = {**PLAN, "settings": {"custom_head_code": "<script>"}}
        logged_in.post(f"/admin/orders/{order.id}/plan", data={"csrf": logged_in.csrf, "plan_json": json.dumps(bad)})
        assert "custom_head_code" not in last_order().plan_json
        edited = {**PLAN, "products": PLAN["products"] + [{"name": "Fehler-Produkt", "price": 1}]}
        logged_in.post(f"/admin/orders/{order.id}/plan", data={"csrf": logged_in.csrf, "plan_json": json.dumps(edited)})
        assert "Fehler-Produkt" in last_order().plan_json

        # kill switch blocks applying
        with SessionLocal() as db:
            set_automation_stopped(db, True)
        assert logged_in.post(f"/admin/orders/{order.id}/apply", data={"csrf": logged_in.csrf}).status_code == 423
        with SessionLocal() as db:
            set_automation_stopped(db, False)

        r = logged_in.post(f"/admin/orders/{order.id}/apply", data={"csrf": logged_in.csrf})
        assert r.status_code == 303
        order = last_order()
        assert order.applied_at is not None
        methods = [(m, p) for m, p, _ in fake.calls if m != "GET"]
        assert ("POST", "/images") in methods and ("PATCH", "/settings") in methods
        assert ("PATCH", "/homepage-blocks/5") in methods and ("POST", "/blog-posts") in methods
        assert ("PATCH", "/ai-settings") in methods and ("POST", "/blog-plans") in methods
        ai_body = next(json.loads(b) for m, p, b in fake.calls if p == "/ai-settings" and m == "PATCH")
        assert ai_body["blogger_language"] == "de" and "chatbot_enabled" not in ai_body
        settings_body = next(json.loads(b) for m, p, b in fake.calls if p == "/settings" and m == "PATCH")
        assert settings_body["logo_url"].startswith("/images/")
        block_body = next(json.loads(b) for m, p, b in fake.calls if p == "/homepage-blocks/5")
        assert block_body["link_value"] == "kaffee"
        assert "Espresso 250 g" in order.result_md and "Fehler-Produkt" in order.result_md
        assert "Token in Ihrem Shop widerrufen" in order.result_md
        assert "kaputt" in order.error

        # applying twice is impossible
        n = len(fake.calls)
        assert logged_in.post(f"/admin/orders/{order.id}/apply", data={"csrf": logged_in.csrf}).status_code == 400
        assert len(fake.calls) == n

        assert logged_in.post(f"/admin/orders/{order.id}/deliver", data={"csrf": logged_in.csrf}).status_code == 303
        order = last_order()
        assert order.status == "delivered" and order.secret_enc == ""
        client_page = logged_in.get(f"/auftrag/{order.token}").text
        assert "Im Shop umgesetzt" in client_page and "plan_json" not in client_page
    finally:
        del app.state.shop_client_factory
        del app.state.order_runners


def test_reject_deletes_token(logged_in):
    logged_in.post("/auftrag", data={**FORM, "csrf": csrf(logged_in, PATH)})
    order = last_order()
    logged_in.post(f"/admin/orders/{order.id}/reject", data={"csrf": logged_in.csrf})
    assert last_order().secret_enc == ""
