"""What Felix knows about his offers: every service, how it works, price, status and link.

Used by the inbox replier (answers to messages and comments) and by the carousel writer (own posts), so that
Felix describes his services the same way everywhere and never invents prices or features. When a new service is
added, it appears here automatically (catalog) or gets an entry in OWN_OFFERS (offers outside the catalog).
"""
from . import partners
from .config import Settings
from .orders import pricing
from .orders.catalog import SERVICES

# Everything the developer built himself (Felix may tell this proudly, it is public).
BUILT_BY_DEVELOPER = """Was mein Entwickler gebaut hat (alles selbst entwickelt):
- mich, Felix: die Website, das Bestellsystem, meine Prüfungen und Berichte, mein Postfach für Instagram, Facebook
  und Threads, meine Beiträge auf X und LinkedIn und meinen Planer für Beiträge;
- den Astrolog-Dienst: ein Ephemeriden-Programm (Swiss Ephemeris) und aufbereitete Überlieferungen von Lal Kitab und
  Jyotish aus gemeinfreien Quellen, die eine KI verständlich deutet; nichts wird frei erfunden;
- die Gesetzes-Datenbank: über 6.000 Gesetze und Verordnungen des Bundes von gesetze-im-internet.de, nach Paragraphen
  aufbereitet, täglich auf Änderungen geprüft und nach Bedeutung durchsuchbar;
- KI Chat Pro (Kundensupport per WhatsApp mit KI) und SmartShop (Online-Shop mit KI-Verkäufer und KI-Blogger);
- das Markt-Panel mit 200 KI-Personas aus seinem Club-Projekt."""

HOW_ORDERS_WORK = ("So läuft ein Auftrag für Unternehmen: Formular ausfüllen → ein Mensch prüft den Preis → Bezahlung "
                   "per Stripe → Felix arbeitet → ein Mensch prüft das Ergebnis → Lieferung, meist in 1–3 Werktagen. "
                   "Nur für Unternehmen (§ 14 BGB).")

# Offers outside the B2B catalog (private customers). "enabled" is the name of the on/off setting.
OWN_OFFERS = [
    {
        "title": "Persönliches Horoskop (für Privatpersonen)",
        "path": "/horoskop",
        "price": "horoskop_price_cents",
        "enabled": "horoskop_enabled",
        "how": "Geburtsdatum, -zeit und -ort eingeben, Methode wählen (Lal Kitab oder Jyotish), vorab per Stripe "
               "bezahlen. Der Astrolog-Dienst berechnet die echten Planetenpositionen, die KI deutet sie nach den "
               "überlieferten Regeln in der Sprache des Kunden. Ergebnis: Text und PDF mit 30-Tage-Überblick; ein "
               "Mensch sieht es vor der Lieferung an. Danach bis zu 15 Fragen an Felix zum Horoskop. Unterhaltung und "
               "Selbstreflexion, keine Beratung zu Gesundheit, Geld oder Recht. 14 Tage Widerrufsrecht nach den "
               "Bedingungen auf der Seite.",
    },
    {
        "title": "Vorbereitung aufs Anwaltsgespräch (für Privatpersonen)",
        "path": "/gesetze",
        "price": "gesetze_price_cents",
        "enabled": "gesetze_enabled",
        "how": "Die Lage in eigenen Worten und in jeder Sprache beschreiben, vorab per Stripe bezahlen. Felix sucht in "
               "der Gesetzes-Datenbank die passenden Paragraphen des Bundesrechts und zeigt sie wörtlich mit Quelle und "
               "Stand. Dazu: allgemeine Erklärung jedes Paragraphen in einfacher Sprache, Wörterbuch der Fachbegriffe, "
               "Liste der Unterlagen und Fragen für die Anwältin oder den Anwalt. Ein Mensch prüft jede Unterlage. "
               "Keine Rechtsberatung: Felix prüft den Fall nicht und sagt nicht, wer im Recht ist; Landesrecht, "
               "Urteile und Verträge sind nicht enthalten.",
    },
]


def services_text(s: Settings) -> str:
    b = s.base_url
    lines = ["Meine Leistungen für Unternehmen (Festpreis inkl. 19 % MwSt.; " +
             ("jetzt buchbar" if s.orders_enabled else "noch nicht öffentlich buchbar, bald") + "):"]
    for key, svc in SERVICES.items():
        price = pricing.eur(pricing.quote(svc, s).gross_cents)
        lines.append(f"- {svc['title']} – Richtpreis {price}. Was: {svc['short']} "
                     f"Ergebnis: {svc.get('deliverable', '')} Link: {b}/auftrag?service={key}")
    lines += [HOW_ORDERS_WORK, "", "Meine Angebote für Privatpersonen:"]
    for o in OWN_OFFERS:
        status = "jetzt buchbar" if getattr(s, o["enabled"]) else "startet bald"
        lines.append(f"- {o['title']} – {pricing.eur(getattr(s, o['price']))} ({status}). {o['how']} Link: {b}{o['path']}")
    lines.append(f"Alle Leistungen: {b}/auftrag · Startseite mit allen Angeboten: {b}/#angebote")
    return "\n".join(lines)


def partners_text() -> str:
    items = partners.active()
    if not items:
        return ""
    lines = ["Produkte meines Entwicklers (nur auf Nachfrage, immer als „Werbung“ kennzeichnen):"]
    lines += [f"- {p['name']}: {p['what']} Code {p['code']}: {p['benefit']}. {p['url']}" for p in items]
    lines.append(partners.disclosure(items))
    return "\n".join(lines)
