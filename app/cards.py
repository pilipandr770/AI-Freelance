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
    if any(o["key"] == "horoskop" for o in offers.installed()):
        cards.append(ASTROLOG_CARD)
    return cards


# Sister site of the same operator: the report is ordered and paid there, so the card leads out to it.
ASTROLOG_CARD = {"key": "astrolog", "icon": "🔮", "title": "Tarot und Numerologie (Astrolog)",
                 "text": "Zehn Karten nach Waites Buch von 1911, Zahlen aus Name und Geburtsdatum nach Cheiro, dazu "
                         "Jyotish und Lal Kitab. Der Anfang ist kostenlos. Unterhaltung, keine Beratung.",
                 "url": "https://astro.andrii-it.de/de/", "badge": "ab 3 €", "soon": False, "ad": False,
                 "external": True}


def partner_cards() -> list[dict]:
    cards = []
    for p in partners.active():
        card = p.get("card", {})
        cards.append({"key": p["key"], "icon": card.get("icon", "↗"), "title": card.get("title", p["name"]),
                      "text": p["what"], "url": p["url"], "badge": f"Code {p['code']}: {p['benefit']}",
                      "soon": False, "ad": True, "external": True, "name": p["name"]})
    return cards


FEATURED = ("horoskop", "kichatpro", "entwickler", "sponsor")  # the four main offers, in this order


def developer_card() -> dict:
    return {"key": "entwickler", "icon": "🏗️", "title": "Projekt für den Entwickler beschreiben",
            "text": "Website, KI-Funktion oder Automatisierung: Felix hilft Ihnen, Ihr Vorhaben in einem kurzen Gespräch "
                    "zu beschreiben. Der Mensch hinter Felix meldet sich mit einem Angebot.",
            "url": "/entwickler", "badge": "Preis nach Gespräch", "soon": False, "ad": False, "external": False}


def featured_and_more() -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """(featured, more own offers, featured ads, more ads). Featured ads sit in the featured grid and keep their label."""
    own = {c["key"]: c for c in own_cards()}
    ads = {c["key"]: c for c in partner_cards()}
    pool = {**own, **ads, "entwickler": developer_card()}
    featured = [pool[k] for k in FEATURED if k in pool]
    more_own = [c for k, c in own.items() if k not in FEATURED]
    more_ads = [c for k, c in ads.items() if k not in FEATURED]
    return featured, more_own, [c for c in featured if c["ad"]], more_ads


def disclosure(cards: list[dict]) -> str:
    return partners.disclosure([{"name": c["name"]} for c in cards if c["ad"]])
