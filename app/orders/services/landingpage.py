"""Website-Visitenkarte / Landingpage: card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'landingpage',
    'order': 60,
    'card': {   'icon': '🌐',
                'title': 'Website-Visitenkarte',
                'text': 'Moderne einseitige Website für Ihr Unternehmen, mit Impressum und Datenschutz, ohne '
                        'Cookies und Tracking.'},
    'partners': ['smartshop', 'kichatpro'],
    'title': 'Website-Visitenkarte / Landingpage',
    'short': 'Eine moderne, schnelle Website auf einer Seite für Ihr Unternehmen: Leistungen, Kontakt, Bilder, '
             'dazu Impressum und Datenschutzerklärung. Ohne Cookies, ohne Tracking, ohne Google Fonts.',
    'deliverable': 'Fertige Website als ZIP zum Hochladen bei Ihrem Hoster, mit Vorschau. Eine Änderungsrunde ist '
                   'im Preis enthalten. Lieferung in der Regel innerhalb von 3 Werktagen nach Zahlung.',
    'skill': 'frontend-design (Anthropic)',
    'est_input_tokens': 40000,
    'est_output_tokens': 40000,
    'est_web_searches': 0,
    'server_eur': 1.0,
    'review_minutes': 60,
    'revisions': 1,
    'uploads': True,
    'form': 'public/_landing_fields.html',
    'fields': [   'firma',
                  'inhaber',
                  'vertreten',
                  'anschrift',
                  'kontakt_telefon',
                  'kontakt_email',
                  'ustid',
                  'registergericht',
                  'registernummer',
                  'branche',
                  'leistungen',
                  'zielgruppe',
                  'oeffnungszeiten',
                  'stil',
                  'farben',
                  'texte',
                  'bestehende_website',
                  'hinweise'],
    'required': ['firma', 'inhaber', 'anschrift', 'kontakt_email', 'branche', 'leistungen'],
    'extra_consents': {   'rechte': 'Ich habe die Rechte an den hochgeladenen Bildern und Texten.',
                          'rechtstexte': 'Mir ist klar, dass ich Impressum und Datenschutzerklärung vor der '
                                         'Veröffentlichung selbst prüfen muss (keine Rechtsberatung).'}}


def run(inputs: dict, settings: Settings):
    from .. import landing
    return landing.run(inputs, settings)
