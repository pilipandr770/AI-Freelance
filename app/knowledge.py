"""What the bot knows about its offers: every installed service with what it does, the result, price, status, link.

Each service brings its own description (app/orders/services/*.py, app/<offer>/offer.py); this module only puts
them together. A switched-off service (SERVICES_OFF) or a deleted service file is simply not here. Used by the inbox
replier (answers) and the carousel writer (own posts), so prices and features are never invented.
"""
from . import offers, partners
from .config import Settings
from .orders import pricing

HOW_ORDERS_WORK = ("So läuft ein Auftrag für Unternehmen: Formular ausfüllen → Bezahlung "
                   "per Stripe (bei Leistungen mit Richtpreis prüft vorher ein Mensch den Preis) → die KI arbeitet → ein Mensch prüft das Ergebnis → Lieferung, meist in 1–3 Werktagen. "
                   "Nur für Unternehmen (§ 14 BGB).")


def services_text(s: Settings) -> str:
    from .orders.catalog import load
    SERVICES = load(s)  # honours this persona's name and SERVICES_OFF
    b = s.base_url
    lines = []
    if SERVICES:
        lines.append(f"Meine Leistungen für Unternehmen (Festpreis, {s.price_note.rstrip('.')}; " +
                     ("jetzt buchbar" if s.orders_enabled else "noch nicht öffentlich buchbar, bald") + "):")
        for key, svc in SERVICES.items():
            price = pricing.eur(pricing.quote(svc, s).gross_cents)
            extra = f" {svc['bot']}" if svc.get("bot") else ""
            lines.append(f"- {svc['title']} – {'Festpreis' if svc.get('instant_pay') else 'Richtpreis'} {price}. Was: {svc['short']} "
                         f"Ergebnis: {svc.get('deliverable', '')}{extra} Link: {b}/auftrag?service={key}")
        lines.append(HOW_ORDERS_WORK)
    own = offers.installed(s)
    if own:
        lines += ["", "Meine Angebote für Privatpersonen:"]
        for o in own:
            status = "jetzt buchbar" if offers.selling(o, s) else "startet bald"
            lines.append(f"- {o['bot_title']} – {pricing.eur(offers.price_cents(o, s))} ({status}). {o['how']} "
                         f"Link: {b}{o['path']}")
    if not lines:
        lines.append("Zurzeit biete ich keine buchbaren Leistungen an.")
    else:
        lines.append(f"Alle Angebote: {b}/#angebote")
    from .entwickler import knowledge_text
    lines += ["", knowledge_text(b)]
    return "\n".join(lines)


def partners_text() -> str:
    items = partners.active()
    if not items:
        return ""
    lines = ["Produkte meines Betreibers (nur auf Nachfrage, immer als „Werbung“ kennzeichnen):"]
    lines += [f"- {p['name']}: {p['what']} Code {p['code']}: {p['benefit']}. {p['url']}" for p in items]
    lines.append(partners.disclosure(items))
    return "\n".join(lines)
