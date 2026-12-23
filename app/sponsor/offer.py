"""Sponsored posts on Felix's accounts as an offer. Switch off with SERVICES_OFF=sponsor.
Closed on the public site until SPONSOR_ENABLED=true (the owner can test)."""
OFFER = {
    "key": "sponsor",
    "order": 40,
    "icon": "📣",
    "title": "Sponsoren-Post",
    "card_text": "Ihr Unternehmen oder Ihr Angebot als gekennzeichneter Werbe-Post auf den Kanälen von {name}. "
                 "Text selbst liefern oder von {name} schreiben lassen.",
    "bot_title": "Sponsoren-Post (Werbung auf den Kanälen von {name})",
    "how": "Unternehmen können einen bezahlten Post über ihr Angebot auf {name}s Kanälen (Facebook, Instagram, Threads, "
           "X, LinkedIn) buchen. Entweder Text und Bilder selbst liefern oder {name} schreibt den Text nach einem "
           "Briefing. Anzahl der Veröffentlichungen und Netzwerke wählen, vorab per Stripe bezahlen. Jeder Post "
           "wird als „Anzeige“ gekennzeichnet und von einem Menschen geprüft, bevor er veröffentlicht wird; "
           "abgelehnte Posts werden vollständig erstattet. Keine Garantie für Reichweite oder Verkäufe.",
    "path": "/werbung",
    "price_setting": "sponsor_price_own_cents",
    "selling_setting": "sponsor_enabled",
    "stripe_meta": "sponsor_id",
    "admin_label": "Sponsoren",
}
