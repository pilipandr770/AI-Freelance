"""Clickable service cards on the start page ("Angebote").

One list for everything a visitor can click straight away: Felix' own offers (e.g. the horoscope) and the
products of the same operator that Felix recommends with the code FELIX (partners.py). To add a card, add an
entry to OWN or a partner to partners.PARTNERS (with "card" texts). Partner cards are always marked as
advertising, and the disclosure from partners.py is shown under the grid.
"""
from . import partners
from .config import settings

# Felix' own offers. "enabled" decides whether the card says "bald" (the page still opens and explains).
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
    {
        "key": "gesetze",
        "icon": "⚖️",
        "title": "Vorbereitung aufs Anwaltsgespräch",
        "text": "Sie beschreiben Ihre Lage, Felix findet die passenden Paragraphen im Bundesrecht (wörtlich, aktuell), "
                "erklärt sie allgemein und schreibt Ihre Fragen an die Anwältin oder den Anwalt. Keine Rechtsberatung.",
        "url": "/gesetze",
        "badge": lambda: f"{settings.gesetze_price_cents / 100:.2f} €".replace(".", ","),
        "enabled": lambda: settings.gesetze_enabled,
    },
]


def all_cards() -> list[dict]:
    cards = []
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
