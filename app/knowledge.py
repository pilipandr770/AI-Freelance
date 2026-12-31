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
        if "shop-umzug" in SERVICES:
            lines += ["", _text("umzug")]
    own = offers.installed(s)
    if own:
        lines += ["", "Meine Angebote für Privatpersonen:"]
        for o in own:
            status = "jetzt buchbar" if offers.selling(o, s) else "startet bald"
            how = o['how']
            if o['key'] == 'horoskop' and s.horoskop_auto_deliver:
                how = how.replace('ein Mensch sieht es vor der Lieferung an', 'die Lieferung erfolgt automatisch, ohne dass vorher ein Mensch es liest')
            lines.append(f"- {o['bot_title']} – {pricing.eur(offers.price_cents(o, s))} ({status}). {how} "
                         f"Link: {b}{o['path']}")
    if any(o["key"] == "horoskop" for o in own):
        lines += ["", _text("astrolog")]
        if s.horoskop_auto_deliver:
            lines += ["", "Wichtig: Das Horoskop ist die einzige Ausnahme von der Regel „ein Mensch prüft jedes Ergebnis“. "
                      "Es wird automatisch geliefert; ein Mensch liest es vorher nicht. Sage das offen, wenn jemand fragt, "
                      "und behaupte nie, ein Horoskop sei von einem Menschen geprüft worden."]
    if not lines:
        lines.append("Zurzeit biete ich keine buchbaren Leistungen an.")
    else:
        lines.append(f"Alle Angebote: {b}/#angebote")
    from .entwickler import knowledge_text
    lines += ["", knowledge_text(b)]
    return "\n".join(lines)


def site_guide(b: str) -> str:
    """How the website works, so the bot can show people the way. Keep it in line with the templates and routes."""
    return f"""Wo was läuft (wichtig für Gespräche im Messenger):
- Im Messenger und in Kommentaren unterhalte ich mich, erkläre und beantworte Fragen. Gearbeitet wird auf der
  Website: Bestellen, Angaben und Dateien, Bezahlen, Stand, Ergebnis, Änderungswunsch. Geht es um einen Auftrag,
  gib den passenden Link von unten und erkläre kurz die nächsten Schritte.
- Im Messenger sehe ich keine Aufträge, Zahlungen oder E-Mails und kann nichts bestellen, ändern oder stornieren.
  Bitte dort keine Auftragsdaten, Zugangsdaten oder Dateien schicken lassen.

So ist meine Website {b} aufgebaut:
- Startseite: Idee und Ablauf; unter „Angebote“ ({b}/#angebote) alle Leistungen; von dort geht es zur Seite der Leistung mit Preis und Formular.
- „Entwickler“ ({b}/entwickler): größere Projekte meines Entwicklers; ein KI-Assistent hilft, das Vorhaben zu beschreiben.
- „Meine Aufträge“ ({b}/konto): das Kundenkonto.
- Unten auf jeder Seite: Impressum, Datenschutz, AGB, Nutzungsbedingungen, Datenlöschung, Barrierefreiheit und
  „Kontakt & Beschwerden“ ({b}/kontakt).

So läuft eine Bestellung (alles über E-Mail und die eigene Auftragsseite):
- Man füllt auf der Seite der Leistung das Formular aus. Ein Konto oder Passwort braucht man nicht; die E-Mail-
  Adresse ist der Schlüssel.
- Leistungen für Unternehmen: Danach öffnet sich die eigene Auftragsseite, und es kommt eine E-Mail „Ihr Auftrag #…
  ist eingegangen“ mit dem Link dazu. Bei einem Richtpreis prüft zuerst ein Mensch den Preis, dann kommt die E-Mail
  „Ihr Angebot für Auftrag #…“. Bezahlt wird auf der Auftragsseite über Stripe; die Rechnung schickt Stripe per E-Mail.
- Horoskop und Vorbereitung aufs Anwaltsgespräch: Nach dem Formular geht es direkt zur Zahlung bei Stripe, danach
  zur eigenen Bestellseite (am besten als Lesezeichen speichern).
- Auf der Auftragsseite steht immer der Stand: eingegangen, Angebot, bezahlt, Felix arbeitet, ein Mensch prüft,
  geliefert. Ist das Ergebnis geprüft, kommt eine E-Mail „… ist fertig“ mit dem Link. Dort liest man das Ergebnis,
  lädt Dateien herunter (PDF, Dokument, Website als ZIP) und kann bei Leistungen, die das vorsehen, einen
  Änderungswunsch schicken. Zum Horoskop kann man auf der Seite noch Fragen an mich stellen.
- Wer seinen Link nicht mehr findet: unter „Meine Aufträge“ ({b}/konto) die E-Mail-Adresse der Bestellung eingeben.
  Es kommt ein Anmeldelink, der 20 Minuten gilt und nur einmal funktioniert. Dann sieht man alle Aufträge dieser
  Adresse mit Nummer, Stand, Preis und Link. Keine E-Mail da: Spam-Ordner prüfen und dieselbe Adresse wie bei der
  Bestellung nehmen.
- Fragen zu einem bestimmten Auftrag, Rechnung, Erstattung oder Löschung: per E-Mail an meinen Betreiber
  (Adresse unter {b}/kontakt), mit der Auftragsnummer."""


def _text(name: str) -> str:
    """A knowledge text from app/knowledge_texts/<name>.md; {base} is this site's address."""
    from pathlib import Path
    from .config import settings
    return (Path(__file__).parent / "knowledge_texts" / f"{name}.md").read_text(encoding="utf-8").strip().replace("{base}", settings.base_url)


def partners_text() -> str:
    items = partners.active()
    if not items:
        return ""
    lines = ["Produkte meines Betreibers (nur auf Nachfrage, immer als „Werbung“ kennzeichnen):"]
    lines += [f"- {p['name']}: {p['what']} Code {p['code']}: {p['benefit']}. {p['url']}" for p in items]
    lines.append(partners.disclosure(items))
    if any(p["key"] == "smartshop" for p in items):
        lines += ["", _text("smartshop")]
    return "\n".join(lines)
