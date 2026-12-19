"""Clickable service cards on the start page ("Angebote").

Two groups: Felix' own offers (the order catalog in orders/catalog.py plus the horoscope) and the products of the
same operator that Felix recommends with the code FELIX (partners.py). To add a card for a new catalog service,
give its catalog entry a "card"; offers outside the catalog bring their card in app/<name>/offer.py; partner cards come from
partners.PARTNERS ("card" texts). Partner cards are always marked as advertising, with the disclosure under them.
"""
from . import partners
from .config import settings

# Display order on the start page; services that are not listed here follow in catalog order.
ORDER = ["ki-sichtbarkeit", "sicherheits-check", "ki-testpanel", "barrierefreiheit", "website-waechter", "landingpage",
         "dokumente", "shop-einrichtung"]


def own_cards() -> list[dict]:
    from . import offers
    from .orders import pricing
    from .orders.catalog import SERVICES
    keys = [k for k in ORDER if k in SERVICES] + [k for k in SERVICES if k not in ORDER]
    cards = []
    for key in keys:
        svc = SERVICES[key]
        if "card" not in svc:
            continue
        icon, title, text = svc["card"]
        cents = pricing.quote(svc, settings).gross_cents
        cards.append({"key": key, "icon": icon, "title": title, "text": text, "url": f"/auftrag?service={key}",
                      "badge": "ab " + pricing.eur(cents), "soon": not settings.orders_enabled, "ad": False,
                      "external": False})
    for o in offers.active():
        icon, title, text = o["card"]
        cards.append({"key": o["key"], "icon": icon, "title": title, "text": text, "url": o["path"],
                      "badge": f"{getattr(settings, o['price']) / 100:.2f} €".replace(".", ","),
                      "soon": not getattr(settings, o["enabled"]), "ad": False, "external": False})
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
