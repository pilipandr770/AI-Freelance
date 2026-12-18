"""Clickable service cards on the start page ("Angebote").

One list for everything a visitor can click straight away: Felix' own offers (e.g. the horoscope) and the
products of the same operator that Felix recommends with the code FELIX (partners.py). To add a card, add an
entry to OWN or a partner to partners.PARTNERS (with "card" texts). Partner cards are always marked as
advertising, and the disclosure from partners.py is shown under the grid.
"""
from . import partners
from .config import settings
from .orders import pricing
from .orders.catalog import SERVICES

# Orderable services from orders/catalog.py, in display order: key -> (icon, short card text).
# The price comes from the catalog (pricing.quote), the card opens the order form of that service.
SERVICE_CARDS = {
    "ki-sichtbarkeit": ("🔍", "Sieht Sie ChatGPT? SEO-Check plus Prüfung, ob KI-Suchmaschinen Ihre Seite lesen und verstehen."),
    "sicherheits-check": ("🛡️", "Passive Sicherheitsprüfung Ihrer Website und E-Mail-Domain von außen, mit Note A bis F. Kein Angriff."),
    "website-waechter": ("👁️", "Monatliche Prüfung Ihrer Website über 6 Monate. Sie erfahren Veränderungen, bevor Kunden sie merken."),
    "barrierefreiheit": ("♿", "Barrierefreiheits-Check nach WCAG 2.1 (BFSG), mit Note und Korrekturen zum Kopieren."),
    "landingpage": ("🖥️", "Fertige Einseiten-Website für Ihr Unternehmen, ohne Tracking, mit Impressum und Datenschutz."),
    "dokumente": ("📄", "Aus Ihren Stichpunkten wird eine PowerPoint, ein Word-Dokument oder eine Excel-Tabelle."),
    "ki-testpanel": ("🧪", "200 KI-Personas prüfen Ihr Angebot, bevor Sie starten: Verständnis, Vertrauen, Preis, Funktionen."),
    "shop-einrichtung": ("🏪", "Felix richtet Ihren leeren SmartShop ein: Produkte, Texte, SEO, KI-Verkäufer und Blog."),
}

# Felix' own offers outside the order form. "enabled" decides whether the card says "bald" (the page still opens and explains).
OWN = [
    {
        "key": "horoskop",
        "icon": "✨",
        "title": "Horoskop",
        "text": "Persönliches Horoskop nach Lal Kitab oder Jyotish, als PDF mit Monatskalender. "
                "In Ihrer Sprache. Unterhaltung, keine Beratung.",
        "url": "/horoskop",
        "badge": lambda: f"{settings.horoskop_price_cents / 100:.2f} €".replace(".", ","),
        "enabled": lambda: settings.horoskop_enabled,
    },
]


def all_cards() -> list[dict]:
    cards = []
    for key, (icon, text) in SERVICE_CARDS.items():
        if key not in SERVICES:
            continue
        q = pricing.quote(SERVICES[key], settings)
        cards.append({"key": key, "icon": icon, "title": SERVICES[key]["title"].split(":")[0].split(" – ")[0],
                      "text": text, "url": f"/auftrag?service={key}",
                      "badge": f"{pricing.eur(q.gross_cents)} inkl. MwSt.", "soon": not settings.orders_enabled,
                      "ad": False, "external": False})
    for c in OWN:
        cards.append({"key": c["key"], "icon": c["icon"], "title": c["title"], "text": c["text"], "url": c["url"],
                      "badge": c["badge"](), "soon": not c["enabled"](), "ad": False, "external": False})
    for p in partners.active():
        card = p.get("card", {})
        cards.append({"key": p["key"], "icon": card.get("icon", "↗"), "title": card.get("title", p["name"]),
                      "text": p["what"], "url": p["url"], "badge": f"Code {p['code']}: {p['benefit']}",
                      "soon": False, "ad": True, "external": True, "name": p["name"]})
    return cards


def ads(cards: list[dict]) -> list[dict]:
    return [c for c in cards if c["ad"]]


def disclosure(cards: list[dict]) -> str:
    return partners.disclosure([{"name": c["name"]} for c in ads(cards)])
