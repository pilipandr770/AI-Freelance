"""Felix' own showcase shop (SmartShop): save its look as the default and reset to it with one click.

Why: the shop shows Felix' services and is the example for clients ("so sieht Ihr Shop aus"). The owner may reshape it
for a demo (client's products, colours, texts) and then wants the original back without redoing it by hand.

What a reset can do through the SmartShop API v1 (which cannot delete anything):
- settings, texts, colours, images, KI texts: set back to the saved values;
- products and homepage blocks that were saved: patched back by id (price, texts, image, on/off);
- products and homepage blocks that were added later: switched OFF (hidden), listed so the owner can delete them in
  the admin;
- categories added later cannot be changed or removed through the API: they are only listed.
The KI switches (chat, blogger, automation) and customer data are never read or written here.
"""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .orders.shop_setup import (AI_CHOICES, AI_INTS, AI_TEXT, SETTINGS_EXTRA, SETTINGS_IMAGES, SETTINGS_TEXT,
                                SETTINGS_URLS, ShopClient, ShopError, valid_token)

log = logging.getLogger("felix.shop_demo")

SETTING_KEYS = set(SETTINGS_TEXT) | SETTINGS_IMAGES | SETTINGS_EXTRA | SETTINGS_URLS
PRODUCT_KEYS = ("name", "name_en", "price", "old_price", "currency", "category_id", "is_active", "image_url", "sku",
                "stock", "short_description", "long_description", "meta_title", "meta_description")
BLOCK_KEYS = ("title", "subtitle", "link_type", "link_value", "image_url", "sort_order", "is_active")
AI_KEYS = set(AI_TEXT) | set(AI_CHOICES) | set(AI_INTS)


# key -> (title, URL setting, token setting, env name of the token, file of the saved default)
SHOPS = {
    "felix": ("Felix-Shop", "felix_shop_url", "felix_shop_token", "FELIX_SHOP_TOKEN", "felix_shop_default.json"),
    "demo": ("Demo-Shop für Kunden", "felix_demo_shop_url", "felix_demo_shop_token", "FELIX_DEMO_SHOP_TOKEN",
             "felix_demo_shop_default.json"),
}


def _spec(shop: str) -> tuple:
    if shop not in SHOPS:
        raise ShopError("Unbekannter Shop.")
    return SHOPS[shop]


def title(shop: str) -> str:
    return _spec(shop)[0]


def url(s: Settings, shop: str) -> str:
    return getattr(s, _spec(shop)[1])


def env_name(shop: str) -> str:
    return _spec(shop)[3]


def configured(s: Settings, shop: str = "felix") -> bool:
    return bool(url(s, shop) and valid_token(getattr(s, _spec(shop)[2])))


def path(s: Settings, shop: str = "felix") -> Path:
    return Path(s.data_dir) / _spec(shop)[4]


def client(s: Settings, shop: str = "felix") -> ShopClient:
    if not configured(s, shop):
        raise ShopError(f"{env_name(shop)} fehlt oder hat ein ungültiges Format.")
    return ShopClient(url(s, shop), getattr(s, _spec(shop)[2]).strip())


def _pick(d: dict, keys) -> dict:
    return {k: d[k] for k in keys if k in d}


def capture(shop: ShopClient) -> dict:
    """Read the shop's present look (no customers, orders, payments, switches)."""
    ai = None
    try:
        ai = shop.get("/ai-settings")
    except ShopError as exc:
        if "404" not in str(exc):
            raise
    return {
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": _pick(shop.get("/settings"), SETTING_KEYS),
        "categories": [_pick(c, ("id", "name", "slug")) for c in shop.get("/categories").get("items", [])],
        "products": [{"id": p["id"], **_pick(p, PRODUCT_KEYS)}
                     for p in shop.get("/products?per_page=100").get("items", [])],
        "homepage_blocks": [{"id": b["id"], **_pick(b, BLOCK_KEYS)}
                            for b in shop.get("/homepage-blocks").get("items", [])],
        "ai_settings": None if ai is None else _pick(ai, AI_KEYS),
    }


def save_default(s: Settings, shop: str = "felix") -> dict:
    snap = capture(client(s, shop))
    if not snap["products"] and shop != "demo":
        # the Demo shop's clean default may be empty: previews fill it and a reset hides them again
        raise ShopError("Der Shop hat keine Produkte: so ein Zustand wird nicht als Standard gespeichert.")
    f = path(s, shop)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)
    return snap


def load_default(s: Settings, shop: str = "felix") -> dict | None:
    try:
        return json.loads(path(s, shop).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def reset(s: Settings, shop: ShopClient | None = None, key: str = "felix") -> dict:
    """Bring the shop back to the saved default. Returns {done, failed, extra} (lists of text lines)."""
    snap = load_default(s, key)
    if snap is None:
        raise ShopError("Es ist noch kein Standard gespeichert.")
    shop = shop or client(s, key)
    done: list[str] = []
    failed: list[str] = []
    extra: list[str] = []

    def step(label: str, fn):
        try:
            fn()
            done.append(label)
        except Exception as exc:
            failed.append(f"{label}: {exc}")

    step("Einstellungen", lambda: shop.patch("/settings", _clean(snap["settings"])))
    if snap.get("ai_settings"):
        step("KI-Texte", lambda: shop.patch("/ai-settings", _clean(snap["ai_settings"])))

    now_products = shop.get("/products?per_page=100").get("items", [])
    saved_ids = {p["id"] for p in snap["products"]}
    for p in snap["products"]:
        step(f"Produkt „{p.get('name')}“", lambda p=p: shop.patch(f"/products/{p['id']}", _clean({k: v for k, v in p.items() if k != "id"})))
    for p in now_products:
        if p["id"] not in saved_ids:
            if p.get("is_active"):
                step(f"Fremdes Produkt „{p.get('name')}“ ausgeblendet", lambda p=p: shop.patch(f"/products/{p['id']}", {"is_active": False}))
            extra.append(f"Produkt „{p.get('name')}“ (#{p['id']}) im Admin löschen")

    now_blocks = shop.get("/homepage-blocks").get("items", [])
    saved_blocks = {b["id"] for b in snap["homepage_blocks"]}
    for b in snap["homepage_blocks"]:
        step(f"Kachel „{b.get('title')}“", lambda b=b: shop.patch(f"/homepage-blocks/{b['id']}", _clean({k: v for k, v in b.items() if k != "id"})))
    for b in now_blocks:
        if b["id"] not in saved_blocks:
            if b.get("is_active", True):
                step(f"Fremde Kachel „{b.get('title')}“ ausgeblendet", lambda b=b: shop.patch(f"/homepage-blocks/{b['id']}", {"is_active": False}))
            extra.append(f"Kachel „{b.get('title')}“ (#{b['id']}) im Admin löschen")

    saved_cats = {c["id"] for c in snap["categories"]}
    for c in shop.get("/categories").get("items", []):
        if c["id"] not in saved_cats:
            extra.append(f"Kategorie „{c.get('name')}“ im Admin löschen (per API nicht möglich)")
    return {"done": done, "failed": failed, "extra": extra}
