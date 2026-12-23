import json

import pytest

from app import shop_demo, shop_preview
from app.config import settings
from app.orders.shop_setup import ShopError
from tests.test_orders import setting
from tests.test_shop_demo import TOKEN, FakeShop
from tests.test_shop_import import OldShop


class PreviewShop(FakeShop):
    def __init__(self):
        super().__init__()
        self.products[0].update({"old_price": 30, "image_url": "/img/felix.webp"})
        self.uploads, self.created = 0, []

    def upload(self, name, raw):
        self.uploads += 1
        return {"path": f"/uploads/{self.uploads}.webp"}

    def post(self, p, data):
        assert p == "/products"
        self.created.append(data)
        self.products.append({"id": 100 + len(self.created), **data, "is_active": False})
        return {"id": 100 + len(self.created)}


def _saved_demo(shop):
    shop_demo.path(settings, "demo").write_text(json.dumps(shop_demo.capture(shop)), encoding="utf-8")


def test_preview_fills_demo_from_client_shop_and_reuses_slots():
    with setting(felix_demo_shop_token=TOKEN):
        shop = PreviewShop()
        _saved_demo(shop)
        res = shop_preview.build(settings, "https://alt.example/", shop, OldShop().fetcher())
        assert res["products"] == 1  # the second Woo product has no photo: not shown
        slot = shop.products[0]  # the demo's own product is reused, nothing piles up
        assert slot["name"] == "Espresso 250 g" and slot["price"] == 8.9 and slot["image_url"] == "/uploads/1.webp"
        assert slot["is_active"] is True and not shop.created
        assert shop.settings["site_name"] == "Alter Shop" and shop.settings["default_currency"] == "EUR"
        assert shop.blocks[0]["is_active"] is False
        # reset brings the default back
        shop_demo.reset(settings, shop, "demo")
        assert shop.products[0]["name"] == "Check" and shop.products[0]["price"] == 21
        assert shop.settings["site_name"] == "Felix"


def test_preview_needs_a_saved_default():
    shop_demo.path(settings, "demo").unlink(missing_ok=True)
    with pytest.raises(ShopError):
        shop_preview.build(settings, "https://alt.example/", PreviewShop(), OldShop().fetcher())


def test_preview_route_requires_rights_confirmation(logged_in, monkeypatch):
    c = logged_in
    calls = []
    monkeypatch.setattr(shop_preview, "build", lambda s, url: calls.append(url) or {"shop": "x", "products": 1, "notes": []})
    with setting(felix_demo_shop_token=TOKEN):
        c.post("/admin/schaufenster/vorschau", data={"shop_url": "https://alt.example/", "csrf": c.csrf})
        assert calls == []
        c.post("/admin/schaufenster/vorschau", data={"shop_url": "https://alt.example/", "rights": "1", "csrf": c.csrf})
        assert calls == ["https://alt.example/"]


def test_age_restricted_products_are_never_shown():
    src = {"products": [{"name": "Shisha Tabak Apfel", "category": "", "short": ""},
                        {"name": "Tasse", "category": "Geschirr", "short": "Keramik"},
                        {"name": "Aroma", "category": "Zubehör", "short": "für Wasserpfeifen"}]}
    assert shop_preview.drop_blocked(src) == 2
    assert [p["name"] for p in src["products"]] == ["Tasse"]
