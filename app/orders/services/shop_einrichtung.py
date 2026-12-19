"""SmartShop einrichten: card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'shop-einrichtung',
    'order': 80,
    'card': {   'icon': '🧩',
                'title': 'SmartShop einrichten',
                'text': '{name} füllt Ihren neuen SmartShop: Texte, Kategorien, Produkte, Startseite und SEO.'},
    'partners': ['kichatpro'],
    'title': 'SmartShop einrichten',
    'short': 'Sie haben einen Shop auf SmartShop eröffnet, aber er ist noch leer? {name} richtet ihn ein: Texte, '
             'Gestaltung, Kategorien, Produkte mit Beschreibungen, Startseite, SEO, den KI-Verkäufer im Shop, den '
             'KI-Blogger mit einem Redaktionsplan und bis zu 3 Blog-Entwürfe.',
    'deliverable': "Ein Mensch prüft den Plan von {name}, bevor etwas in Ihrem Shop geändert wird. Produkte werden "
                   'deaktiviert angelegt, Blogartikel als Entwurf: Sie schalten selbst frei. Bis zu 12 Kategorien '
                   'und 30 Produkte. Lieferung in der Regel innerhalb von 3 Werktagen nach Zahlung.',
    'skill': 'eigene Anleitung (SmartShop-Handbuch, API v1)',
    'est_input_tokens': 48000,
    'est_output_tokens': 18000,
    'est_web_searches': 0,
    'server_eur': 0.5,
    'review_minutes': 45,
    'uploads': True,
    'form': 'public/_shop_fields.html',
    'secret_field': 'api_token',
    'fields': ['shop_url', 'api_token', 'firma', 'branche', 'sortiment', 'zielgruppe', 'stil', 'texte', 'hinweise'],
    'required': ['shop_url', 'api_token', 'firma', 'branche', 'sortiment'],
    'extra_consents': {   'zugriff': 'Ich erlaube {name}, meinen Shop über den API-Token einzurichten, nachdem ein '
                                     'Mensch den Plan geprüft hat. Ich widerrufe den Token nach der Lieferung.',
                          'rechte': 'Ich habe die Rechte an den hochgeladenen Bildern und Texten.'}}


def run(inputs: dict, settings: Settings):
    from .. import shop_setup
    return shop_setup.run(inputs, settings, inputs.pop("_secret", ""))
