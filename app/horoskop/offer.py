"""The horoscope offer: what the persona knows about it and its start page card."""
OFFER = {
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
    "card": ("✨", "Horoskop",
             "Persönliches Horoskop nach Lal Kitab oder Jyotish, als PDF mit Monatskalender. In Ihrer Sprache. "
             "Unterhaltung, keine Beratung."),
}
