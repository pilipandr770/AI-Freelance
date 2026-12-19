"""What the persona knows about its offers: every service, how it works, price, status and link.

Used by the inbox replier (answers to messages and comments) and by the carousel writer (own posts), so that the
persona describes its services the same way everywhere and never invents prices or features. Each service brings
its own description: catalog entries (orders/catalog.py) and offer packages (app/<name>/offer.py). Adding or removing
a service adds or removes its description here. WHO speaks (story, goal, developer) comes from the persona folder.
"""
from . import offers, partners
from .config import Settings
from .orders import pricing
from .orders.catalog import SERVICES

HOW_ORDERS_WORK = ("So läuft ein Auftrag für Unternehmen: Formular ausfüllen → ein Mensch prüft den Preis → Bezahlung "
                   "per Stripe → Felix arbeitet → ein Mensch prüft das Ergebnis → Lieferung, meist in 1–3 Werktagen. "
                   "Nur für Unternehmen (§ 14 BGB).")

def services_text(s: Settings) -> str:
    b = s.base_url
    lines = ["Meine Leistungen für Unternehmen (Festpreis inkl. 19 % MwSt.; " +
             ("jetzt buchbar" if s.orders_enabled else "noch nicht öffentlich buchbar, bald") + "):"]
    for key, svc in SERVICES.items():
        price = pricing.eur(pricing.quote(svc, s).gross_cents)
        lines.append(f"- {svc['title']} – Richtpreis {price}. Was: {svc['short']} "
                     f"Ergebnis: {svc.get('deliverable', '')} Link: {b}/auftrag?service={key}")
    lines += [HOW_ORDERS_WORK, "", "Meine Angebote für Privatpersonen:"]
    for o in offers.active():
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
