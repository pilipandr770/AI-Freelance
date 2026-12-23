"""Vorschau "So sähe Ihr Shop in SmartShop aus": the client's public shop is read from outside and shown in the DEMO shop.

Only the owner starts it (admin page "Schaufenster"), after confirming that the shop owner agreed or the shop is his own.
The demo shop is first set back to its saved default, then its products are overwritten with the client's first
products (name, price, texts, photo), its name and tagline with the client's. The demo's own products are reused as
slots (the SmartShop API cannot delete), so repeated previews do not pile up hidden products. "Zurücksetzen" brings the
default back. Nothing is written to the client's shop; orders and customer data are never read.
"""
import logging
import re

import httpx

from . import shop_demo
from .config import Settings
from .orders import shop_import, uploads
from .orders.shop_setup import ShopClient, ShopError
from .orders.sitecheck import Fetcher, UnsafeURL

log = logging.getLogger("felix.shop_preview")
MAX_PREVIEW = 12
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


# Not shown in the public-facing demo (age-restricted or regulated goods), whatever the client's shop sells.
BLOCKED = ("tabak", "tobacco", "shisha", "hookah", "wasserpfeife", "zigarette", "zigarre", "cigar", "vape", "liquid",
           "nikotin", "nicotine", "snus", "rauchen", "cannabis", "cbd", "hanf", "alkohol", "wein", "whisky", "vodka",
           "schusswaffe", "pistole", "erotik", "sex")


def drop_blocked(source: dict) -> int:
    def bad(p):
        text = f"{p.get('name', '')} {p.get('category', '')} {p.get('short', '')}".lower()
        return any(k in text for k in BLOCKED)
    keep = [p for p in source["products"] if not bad(p)]
    dropped = len(source["products"]) - len(keep)
    source["products"] = keep
    return dropped


def _site_name(title: str, host: str) -> str:
    name = re.split(r"\s[|–—-]\s", title or "")[0].strip()
    return (name or host)[:120]


def _upload(f: Fetcher, shop: ShopClient, p: dict) -> str | None:
    for url in p.get("images", [])[:1]:
        try:
            r = f.get_bytes(url, uploads.MAX_BYTES)
            if r["status"] != 200 or r["truncated"]:
                continue
            name, data, _ = uploads.process(r["body"], p["name"][:40] or "bild", 1)
            return shop.upload(name, data)["path"]
        except (httpx.HTTPError, UnsafeURL, uploads.UploadError, ShopError) as exc:
            log.info("preview image skipped: %s", exc)
    return None


def build(s: Settings, url: str, shop: ShopClient | None = None, fetcher: Fetcher | None = None) -> dict:
    """Returns {"shop", "products", "notes"}. Raises ShopError / ShopImportError / UnsafeURL with a readable message."""
    if shop_demo.load_default(s, "demo") is None:
        raise ShopError("Zuerst den Demo-Shop einrichten und „Als Standard speichern“, sonst gibt es nichts zum Zurücksetzen.")
    f = fetcher or Fetcher()
    source = shop_import.collect(url.strip(), f)
    notes = list(source.get("notes", [])) + shop_import.prepare_products(source)
    blocked = drop_blocked(source)
    if blocked:
        notes.append(f"{blocked} Produkte (z. B. Tabak, Alkohol, Cannabis) werden in der Vorschau nie gezeigt.")
    if not source["products"]:
        raise ShopError("Es bleibt kein Produkt übrig, das in der Vorschau gezeigt werden darf.")
    shop = shop or shop_demo.client(s, "demo")
    shop_demo.reset(s, shop, "demo")  # clean start, whatever the last preview left

    # Photos first: a product without a photo would keep the old photo of its slot.
    ready: list[tuple[dict, str]] = []
    for p in source["products"]:
        if len(ready) >= MAX_PREVIEW:
            break
        path = _upload(f, shop, p)
        if path:
            ready.append((p, path))
    if not ready:
        raise ShopError("Aus dem Shop konnten keine Produkte mit Foto gelesen werden.")
    skipped = len(source["products"]) - len(ready)
    if skipped > 0:
        notes.append(f"{skipped} Produkte ohne lesbares Foto oder über dem Limit von {MAX_PREVIEW} nicht gezeigt.")

    home = source.get("home", {})
    host = source["origin"].split("//", 1)[-1]
    currency = next((p["currency"] for p, _ in ready if CURRENCY_RE.match(p.get("currency") or "")), "")
    texts = {"site_name": _site_name(home.get("title", ""), host), "site_tagline": (home.get("description") or "")[:255],
             "hero_subtitle": (home.get("description") or "")[:255],
             "meta_title": _site_name(home.get("title", ""), host)[:100],
             "meta_description": (home.get("description") or "")[:200]}
    if currency:
        texts["default_currency"] = currency
    body = {k: v for k, v in texts.items() if v}
    body["about_title"] = "Vorschau"
    body["about_text"] = ("Das ist eine Vorschau: Produkte und Texte stammen von " + host + " und wurden nur zur "
                          "Ansicht in SmartShop übernommen. Es ist kein echter Shop.")
    shop.patch("/settings", body)

    now = shop.get("/products?per_page=100").get("items", [])
    for blk in shop.get("/homepage-blocks").get("items", []):
        if blk.get("is_active", True):
            shop.patch(f"/homepage-blocks/{blk['id']}", {"is_active": False})
    shown = 0
    for i, (p, path) in enumerate(ready):
        data = {"name": p["name"][:200], "price": p["price"], "short_description": p.get("short") or None,
                "long_description": p.get("long") or None, "image_url": path, "stock": 999,
                "sku": None, "meta_title": None, "meta_description": None, "name_en": None}
        if currency:
            data["currency"] = p.get("currency") if CURRENCY_RE.match(p.get("currency") or "") else currency
        slot = now[i] if i < len(now) else None
        if p.get("old_price"):
            data["old_price"] = p["old_price"]
        elif slot and slot.get("old_price"):
            data["old_price"] = None
        try:
            if slot:
                shop.patch(f"/products/{slot['id']}", {**data, "is_active": True})
            else:
                created = shop.post("/products", {k: v for k, v in data.items() if v is not None})
                shop.patch(f"/products/{created['id']}", {"is_active": True})
            shown += 1
        except ShopError as exc:
            notes.append(f"„{p['name']}“ nicht gezeigt: {exc}")
    for slot in now[len(ready):]:
        if slot.get("is_active"):
            shop.patch(f"/products/{slot['id']}", {"is_active": False})
    return {"shop": host, "products": shown, "notes": notes}
