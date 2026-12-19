"""KI-Testpanel: 200 Personas prüfen Ihr Angebot: card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'ki-testpanel',
    'instant_pay': True,  # same work every time: pay right after the form, no price check by the owner
    'order': 30,
    'card': {   'icon': '👥',
                'title': 'Marktforschung mit 200 KI-Personas',
                'text': 'Idee, Angebot oder Landingpage testen, bevor Sie entwickeln: 200 fiktive Kundinnen und '
                        'Kunden sagen, was sie verstehen, was sie stört, welche Funktionen zählen und was es '
                        'kosten darf.'},
    'title': 'KI-Testpanel: 200 Personas prüfen Ihr Angebot',
    'short': 'Bevor Sie etwas starten: 200 fiktive KI-Personas, von der Studentin bis zum Geschäftsführer, lesen '
             'Ihre Website oder Ihr Angebot und sagen, ob sie es verstehen, ihm vertrauen, es kaufen würden, was '
             'es kosten darf und welche geplanten Funktionen ihnen wirklich wichtig sind.',
    'deliverable': 'Bericht (Deutsch) mit Kennzahlen, Ranking Ihrer geplanten Funktionen, Preiskurve, Zielgruppen, '
                   'den häufigsten Bedenken und Empfehlungen. Synthetische Marktforschung: Hinweise und '
                   'Hypothesen, kein Ersatz für Gespräche mit echten Kund:innen. Lieferung in der Regel innerhalb '
                   'von 2 Werktagen nach Zahlung.',
    'skill': 'eigene Anleitung (Markt-Panel aus dem Club-Projekt)',
    'est_input_tokens': 220000,
    'est_output_tokens': 160000,
    'est_web_searches': 0,
    'server_eur': 1.0,
    'review_minutes': 30,
    'form': 'public/_panel_fields.html',
    'fields': ['url', 'produkt', 'angebot', 'funktionen', 'preis', 'zielgruppe_typ', 'region_typ', 'hinweise'],
    'required': ['produkt', 'angebot'],
    'choices': {'zielgruppe_typ': ['beide', 'privat', 'business'], 'region_typ': ['de', 'rhein-main']}}


def run(inputs: dict, settings: Settings):
    from .. import panel
    return panel.run(inputs, settings)
