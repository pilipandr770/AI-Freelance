"""The horoscope as an offer: what the start page, the bot and the payment webhook need to know.
Switch it off with SERVICES_OFF=horoskop (routes, card and the bot's knowledge disappear)."""
OFFER = {
    "key": "horoskop",
    "order": 10,
    "icon": "✨",
    "title": "Horoskop",
    "card_text": "Persönliches Horoskop nach Lal Kitab oder Jyotish, als PDF mit Monatskalender. "
                 "In Ihrer Sprache. Unterhaltung, keine Beratung. Tarot und Numerologie: astro.andrii-it.de.",
    "bot_title": "Persönliches Horoskop (für Privatpersonen)",
    "how": "Geburtsdatum, -zeit und -ort eingeben, Methode wählen (Lal Kitab oder Jyotish), vorab per Stripe "
           "bezahlen. Der Astrolog-Dienst berechnet die echten Planetenpositionen, die KI deutet sie nach den "
           "überlieferten Regeln in der Sprache des Kunden. Ergebnis: Text und PDF mit 30-Tage-Überblick; ein "
           "Mensch sieht es vor der Lieferung an. Danach bis zu 15 Fragen an {name} zum Horoskop. Unterhaltung und "
           "Selbstreflexion, keine Beratung zu Gesundheit, Geld oder Recht. 14 Tage Widerrufsrecht nach den "
           "Bedingungen auf der Seite.",
    "path": "/horoskop",
    "price_setting": "horoskop_price_cents",
    "selling_setting": "horoskop_enabled",
    "stripe_meta": "horoskop_id",
    "admin_label": "Horoskope",
}
