import json

from app import shop_demo
from app.config import settings
from app.orders.shop_setup import ShopClient
from tests.test_orders import setting

TOKEN = "ssk_" + "A1b2C3d4" * 5


class FakeShop(ShopClient):
    """In-memory SmartShop API: GET/PATCH of settings, products, blocks, categories (no delete)."""

    def __init__(self):
        self.calls = []
        self.settings = {"site_name": "Felix", "theme_preset": "emerald_dark", "secret_key": "x"}
        self.products = [{"id": 1, "name": "Check", "price": 21, "is_active": True, "currency": "EUR", "junk": 1}]
        self.blocks = [{"id": 5, "title": "Wer ist Felix?", "is_active": True}]
        self.cats = [{"id": 1, "name": "Checks", "slug": "checks"}]

    def get(self, p):
        if p == "/settings":
            return dict(self.settings)
        if p.startswith("/products"):
            return {"items": [dict(x) for x in self.products]}
        if p == "/homepage-blocks":
            return {"items": [dict(x) for x in self.blocks]}
        if p == "/categories":
            return {"items": list(self.cats)}
        if p == "/ai-settings":
            return {"chatbot_name": "Felix", "chatbot_enabled": True}
        raise AssertionError(p)

    def patch(self, p, data):
        self.calls.append((p, data))
        if p == "/settings":
            self.settings.update(data)
        elif p.startswith("/products/"):
            next(x for x in self.products if x["id"] == int(p.rsplit("/", 1)[1])).update(data)
        elif p.startswith("/homepage-blocks/"):
            next(x for x in self.blocks if x["id"] == int(p.rsplit("/", 1)[1])).update(data)
        return {}


def test_capture_keeps_only_whitelisted_fields():
    snap = shop_demo.capture(FakeShop())
    assert snap["settings"] == {"site_name": "Felix", "theme_preset": "emerald_dark"}
    assert "junk" not in snap["products"][0]
    assert snap["ai_settings"] == {"chatbot_name": "Felix"}  # switches are not part of the snapshot


def test_reset_restores_and_hides_extras():
    with setting(felix_shop_token=TOKEN):
        shop = FakeShop()
        snap = shop_demo.capture(shop)
        shop_demo.path(settings).write_text(json.dumps(snap), encoding="utf-8")
        # the owner reshapes the shop for a client demo
        shop.settings["site_name"] = "Bäckerei Müller"
        shop.products[0]["price"] = 3
        shop.products.append({"id": 9, "name": "Brötchen", "price": 1, "is_active": True})
        shop.blocks.append({"id": 8, "title": "Brot", "is_active": True})
        shop.cats.append({"id": 4, "name": "Brot", "slug": "brot"})
        shop.calls.clear()
        res = shop_demo.reset(settings, shop)
        assert shop.settings["site_name"] == "Felix"
        assert shop.products[0]["price"] == 21
        assert shop.products[1]["is_active"] is False and shop.blocks[1]["is_active"] is False
        assert not res["failed"]
        assert any("Brötchen" in x for x in res["extra"]) and any("Kategorie" in x for x in res["extra"])
        # never touches the KI switches
        assert not any(p == "/ai-settings" and "chatbot_enabled" in d for p, d in shop.calls)


def test_reset_without_default_fails():
    shop_demo.path(settings).unlink(missing_ok=True)
    try:
        shop_demo.reset(settings, FakeShop())
    except Exception as exc:
        assert "Standard" in str(exc)
    else:
        raise AssertionError


def test_admin_page_and_reset_route(logged_in, monkeypatch):
    c = logged_in
    assert "FELIX_SHOP_TOKEN fehlt" in c.get("/admin/schaufenster").text
    assert c.post("/admin/schaufenster/felix/zuruecksetzen", data={"csrf": c.csrf}).status_code == 400
    fake = FakeShop()
    monkeypatch.setattr(shop_demo, "client", lambda s, shop="felix": fake)
    with setting(felix_shop_token=TOKEN):
        c.post("/admin/schaufenster/felix/speichern", data={"csrf": c.csrf})
        assert shop_demo.load_default(settings)["products"][0]["name"] == "Check"
        fake.settings["site_name"] = "Fremd"
        r = c.post("/admin/schaufenster/felix/zuruecksetzen", data={"csrf": c.csrf})
        assert r.status_code == 303 and fake.settings["site_name"] == "Felix"
        assert "Schritte erledigt" in c.get("/admin/schaufenster").text
        assert c.post("/admin/schaufenster/felix/zuruecksetzen", data={"csrf": "bad"}).status_code in (400, 403)


def test_demo_shop_has_its_own_default(logged_in, monkeypatch):
    c = logged_in
    fake = FakeShop()
    monkeypatch.setattr(shop_demo, "client", lambda s, shop="felix": fake)
    assert c.post("/admin/schaufenster/demo/zuruecksetzen", data={"csrf": c.csrf}).status_code == 400
    assert c.post("/admin/schaufenster/xyz/speichern", data={"csrf": c.csrf}).status_code == 404
    with setting(felix_demo_shop_token=TOKEN):
        c.post("/admin/schaufenster/demo/speichern", data={"csrf": c.csrf})
        assert shop_demo.load_default(settings, "demo") and shop_demo.path(settings, "demo") != shop_demo.path(settings)
        assert "FELIX_SHOP_TOKEN fehlt" in c.get("/admin/schaufenster").text
