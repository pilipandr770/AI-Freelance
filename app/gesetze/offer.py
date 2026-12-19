"""Lawyer preparation as an offer: what the start page, the bot and the payment webhook need to know.
Switch it off with SERVICES_OFF=gesetze (routes, card and the bot's knowledge disappear)."""
OFFER = {
    "key": "gesetze",
    "order": 20,
    "icon": "⚖️",
    "title": "Vorbereitung aufs Anwaltsgespräch",
    "card_text": "Sie beschreiben Ihre Lage, {name} findet die passenden Paragraphen im Bundesrecht (wörtlich, aktuell), "
                 "erklärt sie allgemein und schreibt Ihre Fragen an die Anwältin oder den Anwalt. Keine Rechtsberatung.",
    "bot_title": "Vorbereitung aufs Anwaltsgespräch (für Privatpersonen)",
    "how": "Die Lage in eigenen Worten und in jeder Sprache beschreiben, vorab per Stripe bezahlen. {name} sucht in "
           "der Gesetzes-Datenbank die passenden Paragraphen des Bundesrechts und zeigt sie wörtlich mit Quelle und "
           "Stand. Dazu: allgemeine Erklärung jedes Paragraphen in einfacher Sprache, Wörterbuch der Fachbegriffe, "
           "Liste der Unterlagen und Fragen für die Anwältin oder den Anwalt. Ein Mensch prüft jede Unterlage. "
           "Keine Rechtsberatung: {name} prüft den Fall nicht und sagt nicht, wer im Recht ist; Landesrecht, "
           "Urteile und Verträge sind nicht enthalten.",
    "path": "/gesetze",
    "price_setting": "gesetze_price_cents",
    "selling_setting": "gesetze_enabled",
    "stripe_meta": "gesetze_id",
    "admin_label": "Gesetze",
}
