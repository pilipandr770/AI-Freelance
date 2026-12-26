"""Songs on order as an offer. Switch off with SERVICES_OFF=songs.
Closed on the public site until SONGS_ENABLED=true (the owner can test)."""
OFFER = {
    "key": "songs",
    "order": 20,
    "icon": "🎵",
    "title": "Lied nach Wunsch",
    "card_text": "Ein persönliches Lied zum Geburtstag, zur Hochzeit oder mit Ihrem eigenen Text. "
                 "Den Text sehen Sie vorab kostenlos.",
    "bot_title": "Persönliches Lied (Geburtstag, Hochzeit, eigener Text)",
    "how": "Anlass wählen (Geburtstag, Hochzeit oder Jahrestag, eigener Text), ein paar persönliche Details eintragen, "
           "Sprache, Stil und Stimme wählen. {name} schreibt zuerst kostenlos den Liedtext, den Sie lesen, ändern oder "
           "neu schreiben lassen können. Erst wenn der Text passt, bezahlen Sie per Stripe; dann wird das Lied von einer "
           "KI gesungen und als MP3 geliefert. Ein Mensch hört es vor der Lieferung an. Lied und Text sind KI-erzeugt "
           "und für den privaten Gebrauch gedacht (Teilen im Freundeskreis oder in sozialen Netzwerken ist in Ordnung, "
           "eine Veröffentlichung auf Streamingplattformen nicht). Der Klang einer KI-Stimme ist nicht garantiert; "
           "bei technischem Fehler wird erstattet. Auf Wunsch gibt es ein Video dazu: der Kunde lädt 3 bis 8 eigene Fotos hoch "
           "(und bestätigt mit Namen, dass er die Rechte hat und alle Abgebildeten einverstanden sind), sie wechseln sich "
           "unter der Musik ab, mit Hinweis „KI-generiert“. Gesungen wird von {name} oder von einer "
           "Comic-Figur, die einer erwachsenen Person nach einem Foto ähnelt (dieses eine Foto geht nach der Zahlung an "
           "Google zum Zeichnen, mit Einwilligung); aus Fotos werden keine realistischen sprechenden Gesichter gemacht. "
           "Fotos werden nach der Lieferung gelöscht.",
    "path": "/lied",
    "price_setting": "songs_price_cents",
    "selling_setting": "songs_enabled",
    "stripe_meta": "song_id",
    "admin_label": "Lieder",
}
