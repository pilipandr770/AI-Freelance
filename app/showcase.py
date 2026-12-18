"""Klickbare Leistungskarten auf der Startseite. Neue Karte = neuer Eintrag in CARDS.

kind "own": Leistung von Felix auf dieser Seite (interner Link).
kind "partner": Produkt desselben Betreibers mit Partnercode; wird als „Werbung“ gekennzeichnet (§ 5a Abs. 4 UWG)
und erscheint nur, wenn der Partner in FELIX_PARTNERS aktiv ist.
"""
from . import partners
from .config import settings

CARDS = [
    {"key": "auftraege", "kind": "own", "title": "Dokumente, SEO, Sicherheit",
     "text": "Präsentationen, Word- und Excel-Dateien, SEO-Check, Website-Prüfung. Fester Preis vorab, jede Arbeit prüft ein Mensch.",
     "url": "/leistungen", "cta": "Leistungen ansehen"},
    {"key": "kichatpro", "kind": "partner", "title": "Kundensupport per KI",
     "text": "Ein KI-Assistent für WhatsApp beantwortet Kundenanfragen rund um die Uhr und übergibt schwierige Fälle an einen Menschen.",
     "cta": "KI Chat Pro ansehen"},
    {"key": "smartshop", "kind": "partner", "title": "Online-Shop",
     "text": "Shop mit eigener Adresse, KI-Verkäufer im Chat und KI-Blogger. Felix richtet ihn auf Wunsch für Sie ein.",
     "cta": "SmartShop ansehen"},
    {"key": "horoskop", "kind": "own", "title": "Horoskop",
     "text": "Persönliche Auswertung nach Lal Kitab und Jyotish aus Ihren Geburtsdaten, als PDF mit Rückfragen im Chat.",
     "url": "/horoskop", "cta": "Horoskop bestellen"},
]


def cards() -> list[dict]:
    active = {p["key"]: p for p in partners.active()}
    out = []
    for c in CARDS:
        if c["kind"] == "partner":
            p = active.get(c["key"])
            if not p:
                continue
            out.append({**c, "url": p["url"], "external": True, "ad": True,
                        "hint": f"Code {p['code']}: {p['benefit']}"})
        else:
            hint = None
            if c["key"] == "horoskop":
                hint = f"{settings.horoskop_price_cents / 100:.2f}".replace(".", ",") + " €" if settings.horoskop_enabled else "bald möglich"
            out.append({**c, "external": False, "ad": False, "hint": hint})
    return out


def has_ads(items: list[dict]) -> bool:
    return any(c["ad"] for c in items)
