"""Clickable service cards on the start page ("Angebote").

Two groups: Felix' own offers (the order catalog in orders/catalog.py plus the horoscope) and the products of the
same operator that Felix recommends with the code FELIX (partners.py). To add a card for a new catalog service,
add its key to CATALOG with an icon, a short title and one or two sentences; partner cards come from
partners.PARTNERS ("card" texts). Partner cards are always marked as advertising, with the disclosure under them.
"""
from . import partners
from .config import settings

# Order on the start page. key -> (icon, card title, card text). Prices come from the catalog.
CATALOG = {
    "ki-sichtbarkeit": ("🔎", "SEO- und KI-Sichtbarkeits-Audit",
                        "Findet Google Ihre Website, und können ChatGPT, Claude und Perplexity sie lesen und "
                        "empfehlen? Bericht mit konkreten Schritten."),
    "sicherheits-check": ("🛡️", "Cybersicherheit: passiver Check mit Bericht",
                          "Prüfung von außen, ohne Angriff: HTTPS, Zertifikat, Sicherheits-Header, Cookies, "
                          "sichtbare Versionen. Verständlicher Bericht mit Prioritäten."),
    "ki-testpanel": ("👥", "Marktforschung mit 200 KI-Personas",
                     "Idee, Angebot oder Landingpage testen, bevor Sie entwickeln: 200 fiktive Kundinnen und "
                     "Kunden sagen, was sie verstehen, was sie stört, welche Funktionen zählen und was es "
                     "kosten darf."),
    "barrierefreiheit": ("♿", "Barrierefreiheits-Check (BFSG)",
                         "Können alle Menschen Ihre Website nutzen? Prüfung nach WCAG 2.1 mit Liste der Mängel "
                         "und Lösungen."),
    "website-waechter": ("👁️", "Website-Wächter: 6 Monate",
                         "Einmal im Monat: Erreichbarkeit, Zertifikat, Sicherheit, Barrierefreiheit und "
                         "Sichtbarkeit. Sie hören von Felix, wenn sich etwas verschlechtert."),
    "landingpage": ("🌐", "Website-Visitenkarte",
                    "Moderne einseitige Website für Ihr Unternehmen, mit Impressum und Datenschutz, ohne "
                    "Cookies und Tracking."),
    "dokumente": ("📄", "Präsentation, Word oder Excel",
                  "Aus Stichpunkten oder Zahlen wird eine fertige Präsentation, ein Dokument oder eine "
                  "Tabelle."),
    "shop-einrichtung": ("🧩", "SmartShop einrichten",
                         "Felix füllt Ihren neuen SmartShop: Texte, Kategorien, Produkte, Startseite und SEO."),
}

# Felix' own offers outside the order catalog. "enabled" decides whether the card says "bald".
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


def own_cards() -> list[dict]:
    from .orders import pricing
    from .orders.catalog import SERVICES
    cards = []
    for key, (icon, title, text) in CATALOG.items():
        if key not in SERVICES:
            continue
        cents = pricing.quote(SERVICES[key], settings).gross_cents
        cards.append({"key": key, "icon": icon, "title": title, "text": text, "url": f"/auftrag?service={key}",
                      "badge": "ab " + pricing.eur(cents), "soon": not settings.orders_enabled, "ad": False,
                      "external": False})
    for c in OWN:
        cards.append({"key": c["key"], "icon": c["icon"], "title": c["title"], "text": c["text"], "url": c["url"],
                      "badge": c["badge"](), "soon": not c["enabled"](), "ad": False, "external": False})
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
