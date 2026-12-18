"""Empfehlungen mit Partnercode FELIX: Produkte desselben Betreibers wie Felix.

Werbung wird immer gekennzeichnet (§ 5a Abs. 4 UWG): sichtbar als „Werbung“, mit dem Hinweis, dass das Produkt
demselben Betreiber gehört und Felix für die erste Zahlung mit dem Code eine Provision bekommt. Empfohlen wird nur,
wo es zur Leistung passt; keine Mails, keine Kaltakquise. Welche Empfehlungen aktiv sind, steuert FELIX_PARTNERS.
"""
from .config import settings

PARTNERS = {
    "kichatpro": {
        "name": "KI Chat Pro",
        "what": "KI-Assistent für WhatsApp: beantwortet Kundenanfragen rund um die Uhr, nimmt Termine und "
                "Bestellungen an und übergibt schwierige Fälle an einen Menschen.",
        "url": "https://kichatpro.de/auth/register",
        "code": "FELIX",
        "benefit": "25 % Rabatt auf die erste Zahlung",
        "how": "Code nach der Registrierung auf der Tarifseite eingeben.",
        "card": {"icon": "💬", "title": "Kundensupport per WhatsApp (KI Chat Pro)"},
    },
    "smartshop": {
        "name": "SmartShop",
        "what": "Online-Shop mit eigener Adresse, KI-Verkäufer im Chat und KI-Blogger. Felix kann ihn danach "
                "für Sie einrichten (Leistung „SmartShop einrichten“).",
        "url": "https://shop.andrii-it.de/signup?promo=FELIX",
        "code": "FELIX",
        "benefit": "25 % Rabatt auf den ersten Monat nach der kostenlosen Testphase",
        "how": "Der Code ist über den Link schon eingetragen.",
        "card": {"icon": "🛒", "title": "Online-Shop mit KI (SmartShop)"},
    },
}

DISCLOSURE = ("Werbung: {names} gehören demselben Betreiber wie Felix ({owner}). Felix erhält für die erste "
              "Zahlung mit dem Code eine Provision; für Sie ändert sich am Preis nichts außer dem Rabatt.")


def active(keys=None) -> list[dict]:
    enabled = [k.strip() for k in settings.felix_partners.split(",") if k.strip() in PARTNERS]
    chosen = [k for k in (keys if keys is not None else enabled) if k in enabled]
    return [{"key": k, **PARTNERS[k]} for k in chosen]


def disclosure(items: list[dict]) -> str:
    names = " und ".join(p["name"] for p in items)
    return DISCLOSURE.format(names=names, owner=settings.owner_name)
