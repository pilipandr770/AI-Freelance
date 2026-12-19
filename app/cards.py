"""Clickable service cards on the start page ("Angebote").

Two groups: the blogger's own offers (each business service brings its card in app/orders/services/*.py, each own
offer in app/<key>/offer.py) and the operator's products recommended with a code (partners.py, always marked as
advertising, with the disclosure under them). Switched-off services (SERVICES_OFF) have no card.
"""
from . import offers, partners
from .config import settings


def own_cards() -> list[dict]:
    from .orders import pricing
    from .orders.catalog import SERVICES
    cards = []
    for key, svc in SERVICES.items():
        card = svc.get("card")
        if not card:
            continue
        cents = pricing.quote(svc, settings).gross_cents
        cards.append({"key": key, "icon": card["icon"], "title": card["title"], "text": card["text"],
                      "url": f"/auftrag?service={key}", "badge": "ab " + pricing.eur(cents),
                      "soon": not settings.orders_enabled, "ad": False, "external": False})
    for o in offers.installed():
        cards.append({"key": o["key"], "icon": o["icon"], "title": o["title"], "text": o["card_text"],
                      "url": o["path"], "badge": pricing.eur(offers.price_cents(o)), "soon": not offers.selling(o),
                      "ad": False, "external": False})
    return cards


def partner_cards() -> list[dict]:
    cards = []
    for p in partners.active():
        card = p.get("card", {})
        cards.append({"key": p["key"], "icon": card.get("icon", "↗"), "title": card.get("title", p["name"]),
                      "text": p["what"], "url": p["url"], "badge": f"Code {p['code']}: {p['benefit']}",
                      "soon": False, "ad": True, "external": True, "name": p["name"]})
    return cards


def disclosure(cards: list[dict]) -> str:
    return partners.disclosure([{"name": c["name"]} for c in cards if c["ad"]])
